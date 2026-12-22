// A native client that records protocol events even between two IPC snapshots.
#define _GNU_SOURCE
#include <linux/input-event-codes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "xdg-shell.h"
#include "xdg-activation.h"

static uint32_t seat_version = 5;
static struct wl_compositor *compositor;
static struct wl_subcompositor *subcompositor;
static struct wl_shm *shm;
static struct wl_seat *seat;
static struct xdg_surface *popup_parent;
static struct xdg_wm_base *wm;
static struct wl_output *other;
static struct wl_buffer *buffer;
static struct xdg_activation_v1 *activation;
static char *activation_token;

static void token_done(void *data, struct xdg_activation_token_v1 *token, const char *name) {
	activation_token = strdup(name);
	xdg_activation_token_v1_destroy(token);
}

static void popup_configure(void *data, struct xdg_popup *popup,
		int32_t x, int32_t y, int32_t width, int32_t height) {
	puts("popup configured");
}

static void popup_done(void *data, struct xdg_popup *popup) {
	puts("popup dismissed");
	xdg_popup_destroy(popup);
}

static void request_popup(uint32_t serial) {
	struct wl_surface *surface = wl_compositor_create_surface(compositor);
	struct xdg_surface *xdg = xdg_wm_base_get_xdg_surface(wm, surface);
	struct xdg_positioner *positioner = xdg_wm_base_create_positioner(wm);
	xdg_positioner_set_size(positioner, 20, 20);
	xdg_positioner_set_anchor_rect(positioner, 0, 0, 10, 10);
	struct xdg_popup *popup = xdg_surface_get_popup(xdg, popup_parent, positioner);
	xdg_positioner_destroy(positioner);
	static const struct xdg_popup_listener listener = {
		.configure = popup_configure,
		.popup_done = popup_done,
	};
	xdg_popup_add_listener(popup, &listener, NULL);
	xdg_popup_grab(popup, seat, serial);
	wl_surface_commit(surface);
	popup_parent = NULL;
}

static int record(const void *data, void *object, uint32_t opcode,
		const struct wl_message *event, union wl_argument *args) {
	const char *type = wl_proxy_get_class(object);
	if (!strcmp(type, "wl_output") && !strcmp(event->name, "name")) {
		wl_proxy_set_user_data(object, strdup(args[0].s));
		if (!strcmp(args[0].s, "HEADLESS-1")) {
			other = object;
		}
	} else if (!strcmp(type, "wl_surface")) {
		if (!strcmp(event->name, "enter") || !strcmp(event->name, "leave")) {
			printf("surface %s %s\n", event->name,
				(char *)wl_proxy_get_user_data((struct wl_proxy *)args[0].o));
		}
	} else if (!strcmp(type, "wl_pointer")) {
		const char *name = event->name;
		if (!strcmp(name, "button")) {
			printf("wl_pointer button %u %u\n", args[2].u, args[3].u);
			if (popup_parent && args[2].u == BTN_RIGHT && args[3].u == WL_POINTER_BUTTON_STATE_PRESSED) {
				request_popup(args[0].u);
			}
		} else if (!strcmp(name, "motion")) {
			printf("wl_pointer motion %d %d\n", wl_fixed_to_int(args[1].f), wl_fixed_to_int(args[2].f));
		} else if (!strcmp(name, "axis")) {
			printf("wl_pointer axis %u %d\n", args[1].u, wl_fixed_to_int(args[2].f));
		} else if (!strcmp(name, "axis_discrete") || !strcmp(name, "axis_value120")) {
			printf("wl_pointer %s %u %d\n", name, args[0].u, args[1].i);
		} else {
			printf("wl_pointer %s\n", name);
		}
	} else if (!strcmp(type, "wl_keyboard") && !strcmp(event->name, "keymap")) {
		close(args[1].h);
	} else if (!strcmp(type, "wl_keyboard") && !strcmp(event->name, "key")) {
		puts("keyboard key");
	} else if (!strcmp(type, "wl_seat") && !strcmp(event->name, "capabilities")) {
		static uint32_t bound;
		uint32_t added = args[0].u & ~bound;
		bound = args[0].u;
		if (added & WL_SEAT_CAPABILITY_KEYBOARD) {
			wl_proxy_add_dispatcher((struct wl_proxy *)wl_seat_get_keyboard(object),
				record, NULL, NULL);
		}
		if (added & WL_SEAT_CAPABILITY_POINTER) {
			wl_proxy_add_dispatcher((struct wl_proxy *)wl_seat_get_pointer(object),
				record, NULL, NULL);
		}
	} else if (!strcmp(event->name, "enter") || !strcmp(event->name, "leave") ||
			!strcmp(event->name, "motion")) {
		printf("%s %s\n", type, event->name);
	}
	return 0;
}

static void ping(void *data, struct xdg_wm_base *base, uint32_t serial) {
	xdg_wm_base_pong(base, serial);
}

static void global(void *data, struct wl_registry *reg, uint32_t name,
		const char *type, uint32_t version) {
	if (!strcmp(type, "zwlr_layer_shell_v1") || !strcmp(type, "ext_session_lock_manager_v1") ||
			!strcmp(type, "zwlr_virtual_pointer_manager_v1") ||
			!strcmp(type, "zwp_input_method_manager_v2") ||
			!strcmp(type, "wp_transient_seat_manager_v1") ||
			!strcmp(type, "zwp_keyboard_shortcuts_inhibit_manager_v1") ||
			!strcmp(type, "zwp_virtual_keyboard_manager_v1")) {
		printf("privileged %s\n", type);
	}
	if (!strcmp(type, "wl_compositor")) {
		compositor = wl_registry_bind(reg, name, &wl_compositor_interface, 4);
	} else if (!strcmp(type, "wl_subcompositor")) {
		subcompositor = wl_registry_bind(reg, name, &wl_subcompositor_interface, 1);
	} else if (!strcmp(type, "wl_shm")) {
		shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
	} else if (!strcmp(type, "wl_seat")) {
		seat = wl_registry_bind(reg, name, &wl_seat_interface, version < seat_version ? version : seat_version);
		wl_proxy_add_dispatcher((struct wl_proxy *)seat, record, NULL, NULL);
	} else if (!strcmp(type, "wl_output")) {
		wl_proxy_add_dispatcher(wl_registry_bind(reg, name, &wl_output_interface, 4), record, NULL, NULL);
	} else if (!strcmp(type, "xdg_activation_v1")) {
		activation = wl_registry_bind(reg, name, &xdg_activation_v1_interface, 1);
	} else if (!strcmp(type, "xdg_wm_base")) {
		wm = wl_registry_bind(reg, name, &xdg_wm_base_interface, 1);
		static const struct xdg_wm_base_listener listener = { ping };
		xdg_wm_base_add_listener(wm, &listener, NULL);
	}
}

static void configure(void *data, struct xdg_surface *xdg, uint32_t serial) {
	struct wl_surface *surface = data;
	xdg_surface_ack_configure(xdg, serial);
	wl_surface_attach(surface, buffer, 0, 0);
	wl_surface_damage(surface, 0, 0, 160, 120);
	wl_surface_commit(surface);
	if (activation_token) {
		// Queue activation immediately after the initial buffer commit.
		xdg_activation_v1_activate(activation, activation_token, surface);
		free(activation_token);
		activation_token = NULL;
		puts("requested activation");
	}
}

static void state(void *data, struct xdg_toplevel *top, int32_t w, int32_t h, struct wl_array *states) {
	printf("configure %d %d\n", w, h);
	uint32_t *s;
	wl_array_for_each(s, states) {
		if (*s == XDG_TOPLEVEL_STATE_ACTIVATED) puts("activated");
		if (*s == XDG_TOPLEVEL_STATE_FULLSCREEN) puts("fullscreen");
	}
}

static struct xdg_toplevel *open_window(struct xdg_toplevel *parent, const char *mode);

static void quit(void *data, struct xdg_toplevel *top) {
	if (data) {
		puts("close requested");
		xdg_toplevel_set_title(open_window(top, "floating"), "Save changes?");
		return;
	}
	exit(0);
}

static struct xdg_toplevel *open_window(struct xdg_toplevel *parent, const char *mode) {
	struct wl_surface *surface = wl_compositor_create_surface(compositor);
	wl_proxy_add_dispatcher((struct wl_proxy *)surface, record, NULL, NULL);
	struct xdg_surface *xdg = xdg_wm_base_get_xdg_surface(wm, surface);
	static const struct xdg_surface_listener surface_listener = { configure };
	xdg_surface_add_listener(xdg, &surface_listener, surface);
	struct xdg_toplevel *top = xdg_surface_get_toplevel(xdg);
	if (!strcmp(mode, "modern") || !strcmp(mode, "popup")) popup_parent = xdg;
	static const struct xdg_toplevel_listener listener = { state, quit };
	xdg_toplevel_add_listener(top, &listener, !strcmp(mode, "save") ? top : NULL);
	xdg_toplevel_set_title(top, "Placement probe");
	if (parent) xdg_toplevel_set_parent(top, parent);
	if (!strcmp(mode, "modern")) {
		// Both drag endpoints hit the parent, but intermediate motions hit this strip.
		struct wl_surface *child = wl_compositor_create_surface(compositor);
		struct wl_subsurface *sub = wl_subcompositor_get_subsurface(subcompositor, child, surface);
		wl_subsurface_set_position(sub, 64, 0);
		struct wl_region *region = wl_compositor_create_region(compositor);
		wl_region_add(region, 0, 0, 16, 120);
		wl_surface_set_input_region(child, region);
		wl_region_destroy(region);
		wl_surface_attach(child, buffer, 0, 0);
		wl_surface_commit(child);
	}
	if (!strcmp(mode, "fullscreen")) xdg_toplevel_set_fullscreen(top, other);
	if (!strcmp(mode, "floating")) {
		xdg_toplevel_set_min_size(top, 160, 120);
		xdg_toplevel_set_max_size(top, 160, 120);
	}
	wl_surface_commit(surface);
	return top;
}

int main(int argc, char **argv) {
	if (!freopen(argv[1], "w", stdout)) return 1;
	setbuf(stdout, NULL);
	if (argc > 2 && !strcmp(argv[2], "modern")) seat_version = 8;
	// Exercise a helper connection that stays open while the real window maps.
	struct wl_display *helper = NULL;
	if (argc > 2 && !strcmp(argv[2], "parallel")) {
		helper = wl_display_connect(NULL);
		if (!helper || wl_display_roundtrip(helper) < 0) return 1;
	}
	struct wl_display *display = wl_display_connect(NULL);
	if (!display) return 1;
	struct wl_registry *reg = wl_display_get_registry(display);
	static const struct wl_registry_listener listener = { global };
	wl_registry_add_listener(reg, &listener, NULL);
	wl_display_roundtrip(display);
	wl_display_roundtrip(display);
	if (!other) return 1;
	const char *mode = argc > 2 ? argv[2] : "";
	if (!strcmp(mode, "connect")) return 0;
	int fd = memfd_create("probe", MFD_CLOEXEC);
	if (fd < 0 || ftruncate(fd, 160 * 120 * 4)) return 1;
	struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, 160 * 120 * 4);
	buffer = wl_shm_pool_create_buffer(pool, 0, 160, 120, 160 * 4, WL_SHM_FORMAT_XRGB8888);
	close(fd);
	if (!strcmp(mode, "floating") || !strcmp(mode, "fullscreen")) {
		if (!activation) return 1;
		struct xdg_activation_token_v1 *token = xdg_activation_v1_get_activation_token(activation);
		static const struct xdg_activation_token_v1_listener activation_listener = { token_done };
		xdg_activation_token_v1_add_listener(token, &activation_listener, NULL);
		xdg_activation_token_v1_commit(token);
		if (wl_display_roundtrip(display) < 0 || !activation_token) return 1;
	}
	if (!strcmp(mode, "startup")) {
		open_window(NULL, "floating");
		if (wl_display_roundtrip(display) < 0 || wl_display_roundtrip(display) < 0) return 1;
	}
	struct xdg_toplevel *first = open_window(NULL, mode);
	if (!strcmp(mode, "fullscreen")) {
		wl_display_roundtrip(display);
		wl_display_roundtrip(display);
		xdg_toplevel_set_fullscreen(first, other);
		open_window(NULL, "");
		open_window(first, "");
	}
	while (wl_display_dispatch(display) != -1) {}
	return 1;
}
