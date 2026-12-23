// Input is scoped to the workspace a window is in, but a controller keeps
// acting on its own. Hold it there, or another workspace's controller could
// type into it. Every path that changes a container's workspace asks first.
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "sway/commands.h"
#include "sway/controller.h"
#include "sway/ipc-server.h"
#include "sway/tree/container.h"
#include "sway/tree/view.h"
#include "sway/tree/workspace.h"

struct controller {
	struct wl_list link;
	pid_t pid;
	char *workspace;
};

static struct wl_list controllers = { &controllers, &controllers };

static void release_all(struct wl_list *list) {
	struct controller *controller, *next;
	wl_list_for_each_safe(controller, next, list, link) {
		wl_list_remove(&controller->link);
		free(controller->workspace);
		free(controller);
	}
}

static bool controls(struct sway_container *con, void *data) {
	struct sway_workspace *ws = con->pending.workspace;
	if (!con->view || !ws) {
		return false;
	}
	struct controller *controller;
	wl_list_for_each(controller, &controllers, link) {
		if (controller->pid == con->view->pid && !strcmp(controller->workspace, ws->name)) {
			return true;
		}
	}
	return false;
}

static struct sway_container *held(struct sway_container *con, struct sway_workspace *ws) {
	if (!con->pending.workspace || con->pending.workspace == ws) {
		return NULL;
	}
	return controls(con, NULL) ? con : container_find_child(con, controls, NULL);
}

bool atowm_held(struct sway_container *con, struct sway_workspace *ws) {
	return held(con, ws) != NULL;
}

bool atowm_refuse_move(struct sway_container *con, struct sway_workspace *ws) {
	struct sway_container *controller = held(con, ws);
	if (!controller) {
		return false;
	}
	// A drag asks again on every pointer motion.
	static time_t reported;
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	if (!reported || now.tv_sec > reported) {
		reported = now.tv_sec;
		ipc_event_window(controller, "atowm_held");
	}
	return true;
}

bool atowm_refuse_moves(struct sway_workspace *ws) {
	for (int i = 0; i < ws->tiling->length; ++i) {
		if (atowm_refuse_move(ws->tiling->items[i], NULL)) {
			return true;
		}
	}
	return false;
}

// Replaces the whole set, so the next request corrects one that was lost.
struct cmd_results *cmd_atowm_controllers(int argc, char **argv) {
	if (argc % 2) {
		return cmd_results_new(CMD_INVALID, "Expected atowm_controllers [WORKSPACE PID]...");
	}
	struct wl_list replacement;
	wl_list_init(&replacement);
	for (int i = 0; i < argc; i += 2) {
		char *end;
		errno = 0;
		long pid = strtol(argv[i + 1], &end, 10);
		if (errno || *end || pid <= 0 || pid != (pid_t)pid) {
			release_all(&replacement);
			return cmd_results_new(CMD_INVALID, "Invalid controller process");
		}
		struct controller *controller = calloc(1, sizeof(*controller));
		char *workspace = strdup(argv[i]);
		if (!controller || !workspace) {
			free(controller);
			free(workspace);
			release_all(&replacement);
			return cmd_results_new(CMD_FAILURE, "Out of memory");
		}
		controller->pid = pid;
		controller->workspace = workspace;
		wl_list_insert(&replacement, &controller->link);
	}
	release_all(&controllers);
	wl_list_insert_list(&controllers, &replacement);
	return cmd_results_new(CMD_SUCCESS, NULL);
}
