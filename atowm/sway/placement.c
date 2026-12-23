// The private display belongs to a launch, not to its first connection.
// A forking launcher keeps a broker lease until the final client disconnects.
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <wlr/types/wlr_xdg_shell.h>
#include "log.h"
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/input/seat.h"
#include "sway/output.h"
#include "sway/placement.h"
#include "sway/server.h"
#include "sway/tree/view.h"
#include "sway/tree/workspace.h"

bool atowm_tiled(struct sway_container *con) {
	if (!con || con->node.destroying || !con->view || !con->view->surface ||
			con->view->type != SWAY_VIEW_XDG_SHELL ||
			container_is_floating_or_child(con) ||
			container_is_sticky_or_child(con) ||
			container_is_scratchpad_hidden_or_child(con) ||
			container_is_fullscreen_or_child(con)) {
		return false;
	}
	struct sway_workspace *ws = con->pending.workspace;
	// The move and resize seat operations own their geometry until release.
	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		if (!seatop_allows_set_cursor(seat)) {
			return false;
		}
	}
	return ws && !ws->node.destroying && ws->output && ws->output->enabled &&
		!ws->fullscreen && !root->fullscreen_global && !server.session_lock.lock;
}

struct sway_container *atowm_target(void) {
	struct sway_container *con = config->handler_context.container;
	return config->handler_context.node_overridden && atowm_tiled(con) ? con : NULL;
}

enum launch_state {
	PENDING,
	PLACED,
	REJECTED,
};

struct launch {
	struct wl_list link; // pending_launches
	struct wl_list clients; // binding.link
	struct wl_listener display_destroy;
	enum launch_state state;
	size_t anchor, output;
	enum sway_container_layout layout;
	char *name;
	bool fork, wait_for_tiled;
	int channel, listener, lease;
	struct sockaddr_un address;
	struct wl_event_source *io, *timer, *incoming;
};

struct binding {
	struct wl_list link;
	struct wl_listener destroy;
	struct wl_client *client;
	struct launch *launch;
};

static struct wl_list pending_launches = { &pending_launches, &pending_launches };

static void reply(struct launch *launch, const char *message) {
	if (launch->channel < 0) {
		return;
	}
	wl_list_remove(&launch->link);
	if (launch->io) {
		wl_event_source_remove(launch->io);
		launch->io = NULL;
	}
	if (launch->timer) {
		wl_event_source_remove(launch->timer);
		launch->timer = NULL;
	}
	ssize_t n;
	do {
		n = send(launch->channel, message, strlen(message), MSG_NOSIGNAL);
	} while (n < 0 && errno == EINTR);
	if (n < 0 && errno != EPIPE) {
		sway_log_errno(SWAY_ERROR, "Failed to report window placement");
	}
	if (launch->state == PLACED && launch->fork) {
		launch->lease = launch->channel;
	} else {
		close(launch->channel);
	}
	launch->channel = -1;
}

static void destroy_launch(struct launch *launch) {
	if (launch->lease >= 0) {
		close(launch->lease);
	}
	if (launch->incoming) {
		wl_event_source_remove(launch->incoming);
	}
	if (launch->listener >= 0) {
		close(launch->listener);
		unlink(launch->address.sun_path);
	}
	wl_list_remove(&launch->display_destroy.link);
	free(launch->name);
	free(launch);
}

static void handle_client_destroy(struct wl_listener *listener, void *data) {
	struct binding *binding = wl_container_of(listener, binding, destroy);
	struct launch *launch = binding->launch;
	wl_list_remove(&binding->link);
	wl_list_remove(&binding->destroy.link);
	free(binding);
	// Before placement a probe may connect, round-trip and disconnect
	// before the application opens its real connection.
	if (launch->state == PLACED && wl_list_empty(&launch->clients)) {
		destroy_launch(launch);
	}
}

static struct launch *lookup(const struct wl_client *client) {
	struct wl_listener *listener = wl_client_get_destroy_listener(
		(struct wl_client *)client, handle_client_destroy);
	if (!listener) {
		return NULL;
	}
	struct binding *binding = wl_container_of(listener, binding, destroy);
	return binding->launch;
}

bool atowm_is_bound(const struct wl_client *client) {
	return lookup(client) != NULL;
}

static void abort_launch(struct launch *launch, const char *reason) {
	launch->state = REJECTED;
	while (!wl_list_empty(&launch->clients)) {
		struct binding *binding = wl_container_of(launch->clients.next, binding, link);
		wl_client_destroy(binding->client);
	}
	char message[256];
	snprintf(message, sizeof(message), "ERROR %s", reason);
	reply(launch, message);
	destroy_launch(launch);
}

static void handle_display_destroy(struct wl_listener *listener, void *data) {
	struct launch *launch = wl_container_of(listener, launch, display_destroy);
	abort_launch(launch, "Compositor shutting down");
}

static int expire(void *data) {
	struct launch *launch = data;
	abort_launch(launch, launch->state == REJECTED ?
		"Placement cancelled, invalid anchor or unsupported first window" :
		"Timed out waiting for a native window");
	return 0;
}

static int cancelled(int fd, uint32_t mask, void *data) {
	abort_launch(data, "Launch cancelled");
	return 0;
}

static int receive_client(int fd, uint32_t mask, void *data) {
	struct launch *launch = data;
	int client_fd = accept4(fd, NULL, NULL, SOCK_CLOEXEC);
	if (client_fd < 0) {
		if (errno != EAGAIN && errno != EINTR) {
			sway_log_errno(SWAY_ERROR, "Failed to accept launch connection");
		}
		return 0;
	}
	struct binding *binding = calloc(1, sizeof(*binding));
	if (!binding || launch->state == REJECTED) {
		free(binding);
		close(client_fd);
		return 0;
	}
	binding->client = wl_client_create(server.wl_display, client_fd);
	if (!binding->client) {
		free(binding);
		close(client_fd);
		return 0;
	}
	binding->launch = launch;
	binding->destroy.notify = handle_client_destroy;
	wl_list_insert(&launch->clients, &binding->link);
	wl_client_add_destroy_listener(binding->client, &binding->destroy);
	return 0;
}

static bool address(struct sockaddr_un *addr, const char *name, const char *suffix) {
	const char *runtime = getenv("XDG_RUNTIME_DIR");
	if (!runtime || runtime[0] != '/') {
		return false;
	}
	addr->sun_family = AF_UNIX;
	int n = snprintf(addr->sun_path, sizeof(addr->sun_path), "%s/%s%s",
		runtime, name, suffix);
	return n > 0 && (size_t)n < sizeof(addr->sun_path);
}

static bool listen_for_app(struct launch *launch, const char *name) {
	struct sockaddr_un *addr = &launch->address;
	if (!address(addr, name, "")) {
		return false;
	}
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		return false;
	}
	if (bind(fd, (struct sockaddr *)addr, sizeof(*addr)) < 0) {
		close(fd);
		return false;
	}
	launch->listener = fd;
	if (listen(fd, SOMAXCONN) < 0) {
		return false;
	}
	launch->incoming = wl_event_loop_add_fd(server.wl_event_loop, fd,
		WL_EVENT_READABLE, receive_client, launch);
	return launch->incoming != NULL;
}

struct cmd_results *cmd_atowm_reserve(int argc, char **argv) {
	struct cmd_results *error = checkarg(argc, "atowm_reserve", EXPECTED_EQUAL_TO, 4);
	if (error) {
		return error;
	}
	if ((strcmp(argv[2], "direct") && strcmp(argv[2], "fork")) ||
			(strcmp(argv[3], "strict") && strcmp(argv[3], "wait"))) {
		return cmd_results_new(CMD_INVALID, "Invalid launch policy");
	}
	struct sway_container *con = atowm_target();
	if (!con) {
		return cmd_results_new(CMD_FAILURE, "Need a tiled anchor and an unlocked session");
	}
	if (strlen(argv[1]) != 38 || strncmp(argv[1], "atowm-", 6) ||
			strspn(argv[1] + 6, "0123456789abcdef") != 32) {
		return cmd_results_new(CMD_INVALID, "Invalid launch socket name");
	}
	enum sway_container_layout layout;
	if (strcmp(argv[0], "horizontal") == 0) {
		layout = L_HORIZ;
	} else if (strcmp(argv[0], "vertical") == 0) {
		layout = L_VERT;
	} else if (strcmp(argv[0], "tab") == 0) {
		layout = L_TABBED;
	} else {
		return cmd_results_new(CMD_INVALID, "Invalid placement");
	}
	struct launch *launch;
	wl_list_for_each(launch, &pending_launches, link) {
		if (launch->anchor == con->node.id) {
			return cmd_results_new(CMD_FAILURE, "Anchor already has a pending launch");
		}
	}
	struct sockaddr_un addr = {0};
	if (!address(&addr, argv[1], ".ctl")) {
		return cmd_results_new(CMD_FAILURE, "Invalid runtime directory");
	}
	int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (fd < 0 || connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		if (fd >= 0) {
			close(fd);
		}
		return cmd_results_new(CMD_FAILURE, "Cannot connect to placement broker");
	}
	launch = calloc(1, sizeof(*launch));
	if (!launch) {
		close(fd);
		return cmd_results_new(CMD_FAILURE, "Out of memory");
	}
	struct sway_workspace *ws = con->pending.workspace;
	wl_list_init(&launch->clients);
	wl_list_insert(&pending_launches, &launch->link);
	launch->display_destroy.notify = handle_display_destroy;
	wl_display_add_destroy_listener(server.wl_display, &launch->display_destroy);
	launch->channel = fd;
	launch->listener = -1;
	launch->lease = -1;
	launch->fork = !strcmp(argv[2], "fork");
	launch->wait_for_tiled = !strcmp(argv[3], "wait");
	launch->layout = layout;
	launch->anchor = con->node.id;
	launch->name = strdup(ws->name);
	launch->output = ws->output->node.id;
	launch->io = wl_event_loop_add_fd(server.wl_event_loop, fd,
		WL_EVENT_READABLE, cancelled, launch);
	launch->timer = wl_event_loop_add_timer(server.wl_event_loop, expire, launch);
	if (!launch->name || !launch->io || !launch->timer ||
			!listen_for_app(launch, argv[1]) ||
			wl_event_source_timer_update(launch->timer, 12000) < 0) {
		abort_launch(launch, "Cannot monitor placement");
		return cmd_results_new(CMD_FAILURE, "Cannot monitor placement");
	}
	return cmd_results_new(CMD_SUCCESS, NULL);
}

static bool match_anchor(struct sway_container *con, void *data) {
	struct launch *launch = data;
	return con->node.id == launch->anchor;
}

static bool match_workspace(struct sway_workspace *ws, void *data) {
	struct launch *launch = data;
	return strcmp(ws->name, launch->name) == 0;
}

struct owner {
	struct launch *launch;
	struct wl_client *client; // NULL matches the whole launch
};

static bool match_owner(struct sway_container *con, void *data) {
	struct owner *owner = data;
	if (!con->view || !con->view->surface || !con->pending.workspace) {
		return false;
	}
	struct wl_client *client = wl_resource_get_client(con->view->surface->resource);
	return owner->client ? client == owner->client : lookup(client) == owner->launch;
}

// Later windows open where the application is now. It can leave the workspace
// it was launched in, and that workspace can close.
static struct sway_workspace *current_workspace(struct launch *launch,
		struct wlr_surface *surface, struct sway_workspace *home) {
	struct wlr_xdg_toplevel *toplevel = wlr_xdg_toplevel_try_from_wlr_surface(surface);
	while (toplevel && (toplevel = toplevel->parent)) {
		struct sway_view *parent = view_from_wlr_xdg_surface(toplevel->base);
		if (parent && parent->surface && parent->container &&
				parent->container->pending.workspace) {
			return parent->container->pending.workspace;
		}
	}
	// Ask the same client first. A terminal's children have their own, so
	// their first window looks for the terminal instead.
	struct wl_client *clients[] = { wl_resource_get_client(surface->resource), NULL };
	for (size_t i = 0; i < sizeof(clients) / sizeof(*clients); ++i) {
		struct owner owner = { launch, clients[i] };
		if (home && workspace_find_container(home, match_owner, &owner)) {
			return home;
		}
		struct sway_container *con = root_find_container(match_owner, &owner);
		if (con) {
			return con->pending.workspace;
		}
	}
	return home;
}

static bool broker_connected(int fd) {
	char byte;
	ssize_t n;
	do {
		n = recv(fd, &byte, 1, MSG_PEEK);
	} while (n < 0 && errno == EINTR);
	return n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK);
}

bool atowm_prepare(struct wlr_surface *surface, bool floating,
		struct sway_placement *placement) {
	struct launch *launch = lookup(wl_resource_get_client(surface->resource));
	if (!launch) {
		return true;
	}
	struct sway_workspace *ws = root_find_workspace(match_workspace, launch);
	if (launch->state == PLACED) {
		ws = current_workspace(launch, surface, ws);
	}
	if (!ws || ws->node.destroying || !ws->output || !ws->output->enabled) {
		goto reject;
	}
	placement->workspace = ws;
	if (launch->state == PLACED) {
		return true;
	}
	struct sway_container *anchor = workspace_find_container(ws, match_anchor, launch);
	if (launch->state == REJECTED || !broker_connected(launch->channel) ||
			ws->output->node.id != launch->output || !atowm_tiled(anchor) ||
			(floating && !launch->wait_for_tiled)) {
		goto reject;
	}
	if (floating) {
		// A startup dialog may map here, but cannot consume the anchor,
		// extend the deadline or acknowledge the launch.
		return true;
	}
	if (launch->layout != L_TABBED || container_parent_layout(anchor) != L_TABBED) {
		container_split(anchor, launch->layout);
	}
	placement->sibling = anchor;
	return true;

reject:
	// Never destroy clients from their own map signal. Reject any more
	// maps in this dispatch and let the event loop tear down the launch.
	if (launch->state == PENDING) {
		launch->state = REJECTED;
		wl_event_source_timer_update(launch->timer, 1);
	}
	return false;
}

void atowm_placed(struct sway_view *view) {
	struct launch *launch = lookup(wl_resource_get_client(view->surface->resource));
	if (launch && launch->state == PENDING) {
		pid_t pid;
		wl_client_get_credentials(wl_resource_get_client(view->surface->resource),
			&pid, NULL, NULL);
		char id[64];
		snprintf(id, sizeof(id), "OK %zu %ld", view->container->node.id, (long)pid);
		launch->state = PLACED;
		reply(launch, id);
	}
}
