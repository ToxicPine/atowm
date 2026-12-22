// Force is scoped to a Wayland connection. Check every mapped view in the
// same dispatch as the disconnect, including hidden scratchpad containers.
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

struct cmd_results *cmd_atowm_close(int argc, char **argv) {
	if (argc > 1 || (argc == 1 && strcmp(argv[0], "force"))) {
		return cmd_results_new(CMD_INVALID, "Expected atowm_close [force]");
	}
	struct sway_container *con = config->handler_context.container;
	if (server.session_lock.lock || !config->handler_context.node_overridden ||
			!con || !con->pending.workspace || !con->view || !con->view->surface ||
			con->view->type != SWAY_VIEW_XDG_SHELL || con->view->pid <= 0) {
		return cmd_results_new(CMD_FAILURE, "Need an unlocked session and a mapped Wayland window");
	}
	if (argc == 0) {
		con->view->atowm_close_requested = true;
		view_close(con->view);
		return cmd_results_new(CMD_SUCCESS, NULL);
	}
	if (root_find_container(shared, con)) {
		return cmd_results_new(CMD_FAILURE, "Application has windows outside this workspace");
	}
	wl_client_destroy(wl_resource_get_client(con->view->surface->resource));
	return cmd_results_new(CMD_SUCCESS, NULL);
}
