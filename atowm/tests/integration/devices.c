// Supply the headless test seat with the same input capabilities as a desktop.
#define _GNU_SOURCE
#include <linux/input-event-codes.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "virtual-keyboard.h"
#include "wlr-virtual-pointer.h"

static struct wl_seat *seat;
static struct zwp_virtual_keyboard_manager_v1 *keyboards;
static struct zwlr_virtual_pointer_manager_v1 *pointers;

static void global(void *data, struct wl_registry *reg, uint32_t name,
		const char *type, uint32_t version) {
	if (!strcmp(type, "wl_seat")) {
		seat = wl_registry_bind(reg, name, &wl_seat_interface, 1);
	} else if (!strcmp(type, "zwp_virtual_keyboard_manager_v1")) {
		keyboards = wl_registry_bind(reg, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
	} else if (!strcmp(type, "zwlr_virtual_pointer_manager_v1")) {
		pointers = wl_registry_bind(reg, name, &zwlr_virtual_pointer_manager_v1_interface, 1);
	}
}

int main(void) {
	struct wl_display *display = wl_display_connect(NULL);
	if (!display) return 1;
	struct wl_registry *reg = wl_display_get_registry(display);
	static const struct wl_registry_listener listener = { global };
	wl_registry_add_listener(reg, &listener, NULL);
	if (wl_display_roundtrip(display) < 0 || !seat || !keyboards || !pointers) return 1;
	struct zwlr_virtual_pointer_v1 *pointer =
		zwlr_virtual_pointer_manager_v1_create_virtual_pointer(pointers, seat);
	struct zwp_virtual_keyboard_v1 *kb =
		zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(keyboards, seat);
	struct xkb_context *context = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
	struct xkb_keymap *map = xkb_keymap_new_from_names(context, NULL, XKB_KEYMAP_COMPILE_NO_FLAGS);
	if (!map) return 1;
	char *text = xkb_keymap_get_as_string(map, XKB_KEYMAP_FORMAT_TEXT_V1);
	size_t size = strlen(text) + 1;
	int fd = memfd_create("keymap", MFD_CLOEXEC);
	if (fd < 0 || write(fd, text, size) != (ssize_t)size) return 1;
	zwp_virtual_keyboard_v1_keymap(kb, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, size);
	close(fd);
	free(text);
	xkb_keymap_unref(map);
	xkb_context_unref(context);
	if (wl_display_roundtrip(display) < 0) return 1;
	puts("ready");
	fflush(stdout);
	// Sway's cursor commands warp without a motion event, so they cannot drag.
	// Each line holds a relative motion and the state of the left button.
	setvbuf(stdin, NULL, _IONBF, 0);
	struct pollfd fds[] = {{wl_display_get_fd(display), POLLIN, 0}, {STDIN_FILENO, POLLIN, 0}};
	int held = 0;
	while (wl_display_flush(display) != -1 && poll(fds, 2, -1) > 0) {
		if (fds[0].revents && wl_display_dispatch(display) == -1) break;
		if (!fds[1].revents) continue;
		int dx, dy, down;
		if (scanf("%d %d %d", &dx, &dy, &down) != 3) {
			fds[1].fd = -1;
			continue;
		}
		if (down != held) {
			held = down;
			zwlr_virtual_pointer_v1_button(pointer, 0, BTN_LEFT, held);
		} else {
			zwlr_virtual_pointer_v1_motion(pointer, 0, wl_fixed_from_int(dx), wl_fixed_from_int(dy));
		}
		zwlr_virtual_pointer_v1_frame(pointer);
		if (wl_display_roundtrip(display) < 0) break;
		puts("done");
		fflush(stdout);
	}
	return 0;
}
