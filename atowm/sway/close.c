// Force is scoped to a Wayland connection. Check every mapped view in the
// same dispatch as the disconnect, including hidden scratchpad containers.
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <wlr/types/wlr_compositor.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/server.h"
#include "sway/tree/root.h"
#include "sway/tree/view.h"

static bool shared(struct sway_container *other, void *data) {
	struct sway_container *target = data;
	if (!other->view || other->pending.workspace == target->pending.workspace) {
		return false;
	}
	// One application may use different connections for different windows.
	return other->view->pid == target->view->pid ||
		(other->view->surface && wl_resource_get_client(other->view->surface->resource) ==
			wl_resource_get_client(target->view->surface->resource));
}

// A window may have moved or joined another close since the request.
static void clear_request(struct sway_container *con, void *data) {
	if (con->view && con->view->atowm_close_id == *(int64_t *)data) {
		con->view->atowm_close_id = 0;
	}
}

struct cmd_results *cmd_atowm_close(int argc, char **argv) {
	int64_t id = 0;
	if (argc == 2 && (!strcmp(argv[0], "request") || !strcmp(argv[0], "clear"))) {
		char *end;
		errno = 0;
		id = strtoll(argv[1], &end, 10);
		if (errno || *end || id <= 0) {
			return cmd_results_new(CMD_INVALID, "Invalid close ID");
		}
		if (!strcmp(argv[0], "clear")) {
			root_for_each_container(clear_request, &id);
			return cmd_results_new(CMD_SUCCESS, NULL);
		}
	} else if (argc != 1 || strcmp(argv[0], "force")) {
		return cmd_results_new(CMD_INVALID, "Expected atowm_close request ID|clear ID|force");
	}
	struct sway_container *con = config->handler_context.container;
	if (server.session_lock.lock || !config->handler_context.node_overridden ||
			!con || !con->pending.workspace || !con->view || !con->view->surface ||
			con->view->type != SWAY_VIEW_XDG_SHELL || con->view->pid <= 0) {
		return cmd_results_new(CMD_FAILURE, "Need an unlocked session and a mapped Wayland window");
	}
	if (id) {
		con->view->atowm_close_id = id;
		view_close(con->view);
		return cmd_results_new(CMD_SUCCESS, NULL);
	}
	if (root_find_container(shared, con)) {
		return cmd_results_new(CMD_FAILURE, "Application has windows outside this workspace");
	}
	wl_client_destroy(wl_resource_get_client(con->view->surface->resource));
	return cmd_results_new(CMD_SUCCESS, NULL);
}
