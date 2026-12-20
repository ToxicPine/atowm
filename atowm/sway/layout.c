// Workspace-local edits. Sway resolves the criteria and validates the other
// endpoint in the same dispatch, before any tree or focus-stack changes.
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/input/seat.h"
#include "sway/output.h"
#include "sway/placement.h"
#include "sway/server.h"
#include "sway/tree/arrange.h"
#include "sway/tree/view.h"
#include "sway/tree/workspace.h"

static unsigned long number(const char *str) {
	char *end;
	errno = 0;
	unsigned long n = strtoul(str, &end, 10);
	return errno || *end || *str == '-' ? 0 : n;
}

static bool matches(struct sway_container *con, void *data) {
	return con->node.id == *(unsigned long *)data;
}

static struct sway_container *other(struct sway_container *con, const char *arg) {
	unsigned long id = number(arg);
	if (!con || !id || id == con->node.id) {
		return NULL;
	}
	struct sway_container *result = workspace_find_container(
		con->pending.workspace, matches, &id);
	return atowm_tiled(result) ? result : NULL;
}

static bool focused(struct sway_workspace *ws) {
	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		if (seat_get_focused_workspace(seat) == ws) {
			return true;
		}
	}
	return false;
}

static struct wl_list *focus_link(struct sway_seat *seat, struct sway_node *node) {
	struct sway_seat_node *entry;
	wl_list_for_each(entry, &seat->focus_stack, link) {
		if (entry->node == node) {
			return &entry->link;
		}
	}
	return NULL;
}

struct cmd_results *cmd_atowm_swap(int argc, char **argv) {
	struct cmd_results *error = checkarg(argc, "atowm_swap", EXPECTED_EQUAL_TO, 1);
	if (error) {
		return error;
	}
	struct sway_container *a = atowm_target();
	struct sway_container *b = other(a, argv[0]);
	if (!b) {
		return cmd_results_new(CMD_FAILURE, "Expected two tiled windows in this workspace");
	}
	struct sway_workspace *ws = a->pending.workspace;
	if (a->pending.parent != b->pending.parent) {
		if (focused(ws)) {
			return cmd_results_new(CMD_FAILURE, "Cannot exchange groups in a focused workspace");
		}
		// Each incoming view inherits its slot's tab selection and recency.
		struct sway_seat *seat;
		wl_list_for_each(seat, &server.input->seats, link) {
			struct wl_list *x = focus_link(seat, &a->node);
			struct wl_list *y = focus_link(seat, &b->node);
			if (x && y) {
				struct wl_list marker;
				wl_list_insert(x, &marker);
				wl_list_remove(x);
				wl_list_insert(y, x);
				wl_list_remove(y);
				wl_list_insert(&marker, y);
				wl_list_remove(&marker);
			}
		}
	}
	container_swap_places(a, b);
	arrange_workspace(ws);
	return cmd_results_new(CMD_SUCCESS, NULL);
}

struct cmd_results *cmd_atowm_place(int argc, char **argv) {
	struct cmd_results *error = checkarg(argc, "atowm_place", EXPECTED_EQUAL_TO, 2);
	if (error) {
		return error;
	}
	enum sway_container_layout layout;
	bool after = true;
	if (!strcmp(argv[0], "tab")) {
		layout = L_TABBED;
	} else if (!strcmp(argv[0], "left") || !strcmp(argv[0], "right")) {
		layout = L_HORIZ;
		after = !strcmp(argv[0], "right");
	} else if (!strcmp(argv[0], "above") || !strcmp(argv[0], "below")) {
		layout = L_VERT;
		after = !strcmp(argv[0], "below");
	} else {
		return cmd_results_new(CMD_INVALID, "Invalid placement");
	}
	struct sway_container *con = atowm_target();
	struct sway_container *anchor = other(con, argv[1]);
	if (!anchor) {
		return cmd_results_new(CMD_FAILURE, "Expected two tiled windows in this workspace");
	}
	struct sway_workspace *ws = con->pending.workspace;
	if (focused(ws)) {
		return cmd_results_new(CMD_FAILURE, "Cannot regroup windows in a focused workspace");
	}
	struct sway_container *old = con->pending.parent;
	bool reorder = old == anchor->pending.parent && container_parent_layout(anchor) == layout;
	if (reorder && container_sibling_index(con) == container_sibling_index(anchor) + (after ? 1 : -1)) {
		return cmd_results_new(CMD_SUCCESS, NULL);
	}

	container_detach(con);
	if (!reorder) {
		con->pending.width = con->pending.height = 0;
		con->width_fraction = con->height_fraction = 0;
	}
	if (container_parent_layout(anchor) != layout) {
		container_split(anchor, layout);
	}
	if (!reorder && layout == L_TABBED) {
		// Joining a tab strip must not select the incoming window.
		struct sway_seat *seat;
		wl_list_for_each(seat, &server.input->seats, link) {
			struct sway_node *active = seat_get_active_tiling_child(seat,
				node_get_parent(&anchor->node));
			struct wl_list *src = focus_link(seat, &con->node);
			struct wl_list *dst = focus_link(seat, active);
			if (src && dst) {
				wl_list_remove(src);
				wl_list_insert(dst, src);
			}
		}
	}
	container_add_sibling(anchor, con, after);
	// Detach empty wrappers before destruction so the seat destroy listener
	// doesn't refocus a sibling. Singleton groups retain their tab position.
	while (old && old->pending.children->length == 0) {
		struct sway_container *parent = old->pending.parent;
		container_detach(old);
		container_begin_destroy(old);
		old = parent;
	}
	arrange_workspace(ws);
	return cmd_results_new(CMD_SUCCESS, NULL);
}

struct cmd_results *cmd_atowm_resize(int argc, char **argv) {
	struct cmd_results *error = checkarg(argc, "atowm_resize", EXPECTED_EQUAL_TO, 1);
	if (error) {
		return error;
	}
	unsigned long percent = number(argv[0]);
	if (!percent || percent >= 100) {
		return cmd_results_new(CMD_INVALID, "Expected a percentage from 1 to 99");
	}
	struct sway_container *con = atowm_target();
	if (!con || container_get_siblings(con)->length < 2 ||
			(container_parent_layout(con) != L_HORIZ && container_parent_layout(con) != L_VERT)) {
		return cmd_results_new(CMD_FAILURE, "Expected a window directly in a split");
	}
	bool horizontal = container_parent_layout(con) == L_HORIZ;
	list_t *siblings = container_get_siblings(con);
	double total = horizontal ? con->child_total_width : con->child_total_height;
	double share = percent / 100.0;
	double rest = 0;
	for (int i = 0; i < siblings->length; ++i) {
		struct sway_container *child = siblings->items[i];
		if (child != con) {
			rest += horizontal ? child->width_fraction : child->height_fraction;
		}
	}
	if (!(rest > 0)) {
		return cmd_results_new(CMD_FAILURE, "Split has no usable size");
	}
	double scale = (1 - share) / rest;
	// Validate every resulting share before changing any of them.
	for (int i = 0; i < siblings->length; ++i) {
		struct sway_container *child = siblings->items[i];
		double previous = horizontal ? child->width_fraction : child->height_fraction;
		double next = child == con ? share : previous * scale;
		if (!(next * total >= (horizontal ? MIN_SANE_W : MIN_SANE_H))) {
			return cmd_results_new(CMD_FAILURE, "Split would be too small");
		}
	}
	for (int i = 0; i < siblings->length; ++i) {
		struct sway_container *child = siblings->items[i];
		double *fraction = horizontal ? &child->width_fraction : &child->height_fraction;
		*fraction = child == con ? share : *fraction * scale;
	}
	arrange_workspace(con->pending.workspace);
	return cmd_results_new(CMD_SUCCESS, NULL);
}
