// A complete gesture goes to one unfocused Wayland connection in one IPC turn.
// Never change seat focus, feed a physical device, or grant a real input serial.
#include <linux/input-event-codes.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <wlr/types/wlr_compositor.h>
#include <wlr/types/wlr_seat.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/input/input-manager.h"
#include "sway/input/seat.h"
#include "sway/server.h"
#include "sway/tree/view.h"

static uint32_t serial(void) {
	return wl_display_next_serial(server.wl_display);
}

struct stroke {
	uint32_t key, mods;
};

static bool lookup(struct xkb_keymap *map, xkb_layout_index_t group,
		const char *name, struct stroke *out) {
	uint32_t mods = 0;
	while (true) {
		if (strncmp(name, "Ctrl+", 5) == 0) {
			mods |= WLR_MODIFIER_CTRL;
			name += 5;
		} else if (strncmp(name, "Shift+", 6) == 0) {
			mods |= WLR_MODIFIER_SHIFT;
			name += 6;
		} else if (strncmp(name, "Alt+", 4) == 0) {
			mods |= WLR_MODIFIER_ALT;
			name += 4;
		} else {
			break;
		}
	}
	xkb_keysym_t sym = xkb_keysym_from_name(name, XKB_KEYSYM_NO_FLAGS);
	if (sym == XKB_KEY_NoSymbol) {
		return false;
	}
	for (xkb_keycode_t code = xkb_keymap_min_keycode(map);
			code <= xkb_keymap_max_keycode(map); ++code) {
		xkb_level_index_t levels = xkb_keymap_num_levels_for_key(map, code, group);
		for (xkb_level_index_t level = 0; level < levels; ++level) {
			const xkb_keysym_t *syms;
			xkb_mod_mask_t mask;
			if (xkb_keymap_key_get_syms_by_level(map, code, group, level, &syms) == 1 &&
					*syms == sym && xkb_keymap_key_get_mods_for_level(map, code,
						group, level, &mask, 1) == 1) {
				*out = (struct stroke){code - 8, mods | mask};
				return true;
			}
		}
	}
	return false;
}

static struct cmd_results *keys(struct wlr_seat_client *client,
		struct wlr_surface *surface, uint32_t time, int argc, char **argv) {
	struct wlr_keyboard *kb = wlr_seat_get_keyboard(client->seat);
	struct stroke strokes[256];
	if (!kb || !kb->keymap || argc < 1 || argc > 256) {
		return cmd_results_new(CMD_FAILURE, "Need a keyboard and 1..256 keys");
	}
	uint32_t group = kb->modifiers.group;
	for (int i = 0; i < argc; ++i) {
		if (!lookup(kb->keymap, group, argv[i], &strokes[i])) {
			return cmd_results_new(CMD_FAILURE, "Key %d unavailable in current layout", i+1);
		}
	}

	bool sent = false;
	struct wl_resource *res;
	wl_resource_for_each(res, &client->keyboards) {
		if (wl_resource_get_user_data(res) != client) {
			continue;
		}
		struct wl_array empty = {0};
		wl_keyboard_send_enter(res, serial(), surface->resource, &empty);
		uint32_t mods = UINT32_MAX;
		for (int i = 0; i < argc; ++i) {
			if (mods != strokes[i].mods) {
				mods = strokes[i].mods;
				wl_keyboard_send_modifiers(res, serial(), mods, 0, 0, group);
			}
			wl_keyboard_send_key(res, serial(), time, strokes[i].key, WL_KEYBOARD_KEY_STATE_PRESSED);
			wl_keyboard_send_key(res, serial(), time, strokes[i].key, WL_KEYBOARD_KEY_STATE_RELEASED);
		}
		if (mods) {
			wl_keyboard_send_modifiers(res, serial(), 0, 0, 0, group);
		}
		wl_keyboard_send_leave(res, serial(), surface->resource);
		sent = true;
	}
	return sent ? cmd_results_new(CMD_SUCCESS, NULL) :
		cmd_results_new(CMD_FAILURE, "Window has no keyboard");
}

static void frame(struct wl_resource *res) {
	if (wl_resource_get_version(res) >= WL_POINTER_FRAME_SINCE_VERSION) {
		wl_pointer_send_frame(res);
	}
}

static struct cmd_results *click(struct wlr_seat_client *client,
		struct wlr_surface *surface, uint32_t time, char **argv) {
	char *end;
	long x = strtol(argv[0], &end, 10);
	if (end == argv[0] || *end || x < 0 || x >= surface->current.width) {
		return cmd_results_new(CMD_FAILURE, "Invalid x coordinate");
	}
	long y = strtol(argv[1], &end, 10);
	if (end == argv[1] || *end || y < 0 || y >= surface->current.height) {
		return cmd_results_new(CMD_FAILURE, "Invalid y coordinate");
	}
	double sx, sy;
	surface = wlr_surface_surface_at(surface, x, y, &sx, &sy);
	if (!surface || wl_resource_get_client(surface->resource) != client->client) {
		return cmd_results_new(CMD_FAILURE, "Outside window input region");
	}
	bool sent = false;
	struct wl_resource *res;
	wl_resource_for_each(res, &client->pointers) {
		if (wlr_seat_client_from_pointer_resource(res) != client) {
			continue;
		}
		wl_pointer_send_enter(res, serial(), surface->resource,
			wl_fixed_from_double(sx), wl_fixed_from_double(sy));
		frame(res);
		wl_pointer_send_button(res, serial(), time, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
		frame(res);
		wl_pointer_send_button(res, serial(), time, BTN_LEFT, WL_POINTER_BUTTON_STATE_RELEASED);
		frame(res);
		wl_pointer_send_leave(res, serial(), surface->resource);
		frame(res);
		sent = true;
	}
	return sent ? cmd_results_new(CMD_SUCCESS, NULL) :
		cmd_results_new(CMD_FAILURE, "Window has no pointer");
}

struct cmd_results *cmd_atowm_input(int argc, char **argv) {
	struct sway_container *con = config->handler_context.container;
	if (server.session_lock.lock || !config->handler_context.node_overridden ||
			!con || !con->view || con->view->type != SWAY_VIEW_XDG_SHELL ||
			!con->view->surface || !con->pending.workspace) {
		return cmd_results_new(CMD_FAILURE, "Need an unlocked session and a mapped Wayland window");
	}
	struct wlr_surface *surface = con->view->surface;
	// One connection can own several windows. Protect all of them, on every seat.
	struct wl_client *owner = wl_resource_get_client(surface->resource);
	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		struct wlr_seat *wlr = seat->wlr_seat;
		struct wlr_seat_client *bound = wlr_seat_client_for_wl_client(wlr, owner);
		if (bound && (bound == wlr->keyboard_state.focused_client ||
				bound == wlr->pointer_state.focused_client)) {
			return cmd_results_new(CMD_FAILURE, "Client is in use");
		}
	}
	struct wlr_seat_client *client = wlr_seat_client_for_wl_client(
		config->handler_context.seat->wlr_seat, owner);
	if (!client) {
		return cmd_results_new(CMD_FAILURE, "Window has no seat");
	}
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	uint32_t time = now.tv_sec * 1000 + now.tv_nsec / 1000000;
	struct cmd_results *result;
	if (argc == 3 && strcmp(argv[0], "click") == 0) {
		result = click(client, surface, time, argv + 1);
	} else if (argc >= 2 && strcmp(argv[0], "key") == 0) {
		result = keys(client, surface, time, argc - 1, argv + 1);
	} else {
		return cmd_results_new(CMD_INVALID, "Expected key or click");
	}
	if (result->status == CMD_SUCCESS) {
		view_send_frame_done(con->view);
	}
	return result;
}
