// One host toplevel and one wlroots output. libdecor owns the native frame.
#include <errno.h>
#include <libdecor.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <wlr/backend/multi.h>
#include <wlr/backend/wayland.h>
#include <wlr/interfaces/wlr_output.h>
#include "fractional-scale-v1-client-protocol.h"
#include "viewporter-client-protocol.h"
#include "log.h"
#include "sway/commands.h"
#include "sway/server.h"
#include "sway/window.h"

static struct {
	struct wl_compositor *compositor;
	struct wp_viewporter *viewporter;
	struct wp_fractional_scale_manager_v1 *scales;
	struct wp_fractional_scale_v1 *fractional;
	struct wp_viewport *viewport;
	struct wl_surface *surface;
	struct libdecor *decor;
	struct libdecor_frame *frame;
	struct wlr_backend *backend;
	struct wlr_output *output;
	struct wl_listener destroy;
	int width, height;
	int restore_width, restore_height;
	enum libdecor_window_state flags;
	bool resize_pending;
	uint32_t scale;
} window = {.width = 1120, .height = 700, .scale = 120};

static void resize(void) {
	if (!window.output) {
		return;
	}
	window.resize_pending = false;
	// Round up in protocol units to preserve every logical row and column.
	int width = ((int64_t)window.width * window.scale + 119) / 120;
	int height = ((int64_t)window.height * window.scale + 119) / 120;
	struct wlr_output_state state;
	wlr_output_state_init(&state);
	wlr_output_state_set_custom_mode(&state, width, height, 0);
	wlr_output_state_set_scale(&state, window.scale / 120.f);
	wlr_output_send_request_state(window.output, &state);
	wlr_output_state_finish(&state);
}

bool window_apply_resize(struct wlr_output *output) {
	if (output != window.output || !window.resize_pending) {
		return false;
	}
	resize();
	// Skip the normal repaint only if the modeset committed a frame.
	return output->frame_pending;
}

static void apply_scale(uint32_t scale) {
	if (scale && window.scale != scale) {
		window.scale = scale;
		resize();
	}
}

static void preferred_scale(void *data, struct wp_fractional_scale_v1 *obj, uint32_t scale) {
	apply_scale(scale);
}

static void integer_scale(void *data, struct wl_surface *surface, int32_t scale) {
	apply_scale(scale * 120);
}

static void ignore_output(void *data, struct wl_surface *surface, struct wl_output *output) {
}

static void ignore_transform(void *data, struct wl_surface *surface, uint32_t transform) {
}

static const struct wl_surface_listener surface_listener = {
	.enter = ignore_output,
	.leave = ignore_output,
	.preferred_buffer_scale = integer_scale,
	.preferred_buffer_transform = ignore_transform,
};

static const struct wp_fractional_scale_v1_listener scale_listener = {
	.preferred_scale = preferred_scale,
};

static void configure(struct libdecor_frame *frame,
		struct libdecor_configuration *config, void *data) {
	int width, height;
	bool was_fullscreen = window.flags & LIBDECOR_WINDOW_STATE_FULLSCREEN;
	libdecor_configuration_get_window_state(config, &window.flags);
	bool fullscreen = window.flags & LIBDECOR_WINDOW_STATE_FULLSCREEN;
	if (!was_fullscreen && fullscreen) {
		window.restore_width = window.width;
		window.restore_height = window.height;
	}
	if (!libdecor_configuration_get_content_size(config, frame, &width, &height)
			|| width <= 0 || height <= 0) {
		// A 0x0 configure leaves the restored size up to the client.
		bool restore = was_fullscreen && !fullscreen;
		width = restore ? window.restore_width : window.width;
		height = restore ? window.restore_height : window.height;
	}
	bool changed = !window.output || width != window.width || height != window.height;
	window.width = width;
	window.height = height;
	struct libdecor_state *state = libdecor_state_new(window.width, window.height);
	libdecor_frame_commit(frame, state, config);
	libdecor_state_free(state);

	// Fit the last buffer immediately, even if a tiled app is slow to redraw.
	if (changed) {
		wp_viewport_set_destination(window.viewport, window.width, window.height);
	}
	if (!window.output) {
		// The first commit must include the actual buffer and its geometry together.
		window.output = wlr_wl_output_create_from_surface(window.backend, window.surface);
		if (!window.output) {
			// wlroots destroys the supplied surface on failure.
			window.surface = NULL;
			sway_log(SWAY_ERROR, "Failed to create the host window output");
			sway_terminate(EXIT_FAILURE);
			return;
		}
		wl_list_remove(&window.destroy.link);
		wl_signal_add(&window.output->events.destroy, &window.destroy);
		resize();
		return;
	}

	wl_surface_commit(window.surface);
	if (!changed && !window.resize_pending) {
		return;
	}

	// Coalesce live sizes into Sway's next repaint. The final configure can
	// repeat the last size, so apply any pending resize on release as well.
	if (window.flags & LIBDECOR_WINDOW_STATE_RESIZING) {
		window.resize_pending = true;
		wlr_output_schedule_frame(window.output);
	} else {
		resize();
	}
}

struct cmd_results *cmd_atowm_nested_fullscreen(int argc, char **argv) {
	struct cmd_results *error = checkarg(argc, "atowm_nested_fullscreen", EXPECTED_EQUAL_TO, 0);
	if (error) {
		return error;
	}
	if (!window.output) {
		return cmd_results_new(CMD_FAILURE, "The host window is unavailable");
	}
	// The host can grant, refuse or leave fullscreen independently.
	if (window.flags & LIBDECOR_WINDOW_STATE_FULLSCREEN) {
		libdecor_frame_unset_fullscreen(window.frame);
	} else {
		libdecor_frame_set_fullscreen(window.frame, NULL);
	}
	return cmd_results_new(CMD_SUCCESS, NULL);
}

static void close_window(struct libdecor_frame *frame, void *data) {
	sway_terminate(EXIT_SUCCESS);
}

static void commit(struct libdecor_frame *frame, void *data) {
	wl_surface_commit(window.surface);
}

static void error(struct libdecor *context, enum libdecor_error code, const char *message) {
	sway_log(SWAY_ERROR, "Host window: %s", message);
	sway_terminate(EXIT_FAILURE);
}

static struct libdecor_interface decor_events = {.error = error};
static struct libdecor_frame_interface frame_events = {
	.configure = configure,
	.close = close_window,
	.commit = commit,
};

static void global(void *data, struct wl_registry *registry,
		uint32_t name, const char *interface, uint32_t version) {
	if (strcmp(interface, wl_compositor_interface.name) == 0 && version >= 4) {
		window.compositor = wl_registry_bind(registry, name, &wl_compositor_interface, version >= 6 ? 6 : 4);
	} else if (strcmp(interface, wp_viewporter_interface.name) == 0) {
		window.viewporter = wl_registry_bind(registry, name, &wp_viewporter_interface, 1);
	} else if (strcmp(interface, wp_fractional_scale_manager_v1_interface.name) == 0) {
		window.scales = wl_registry_bind(registry, name,
			&wp_fractional_scale_manager_v1_interface, 1);
	}
}

static void removed(void *data, struct wl_registry *registry, uint32_t name) {
}

static const struct wl_registry_listener globals = {.global = global, .global_remove = removed};

// Until the first configure the backend owns the connection. Once the
// output exists its destroy event runs before wlroots disconnects.
static void destroy(struct wl_listener *listener, void *data) {
	wl_list_remove(&listener->link);
	window.output = NULL;
	if (window.frame) {
		libdecor_frame_unref(window.frame);
	}
	if (window.decor) {
		libdecor_unref(window.decor);
	}
	if (window.fractional) {
		wp_fractional_scale_v1_destroy(window.fractional);
	}
	if (window.scales) {
		wp_fractional_scale_manager_v1_destroy(window.scales);
	}
	if (window.viewport) {
		wp_viewport_destroy(window.viewport);
	}
	if (window.viewporter) {
		wp_viewporter_destroy(window.viewporter);
	}
	if (window.surface) {
		wl_surface_destroy(window.surface);
	}
	if (window.compositor) {
		wl_compositor_destroy(window.compositor);
	}
	// If the host disappeared, there is no desktop left to operate.
	sway_terminate(EXIT_FAILURE);
}

static void find_backend(struct wlr_backend *backend, void *data) {
	if (wlr_backend_is_wl(backend)) {
		window.backend = backend;
	}
}

bool window_has_pointer_focus(void) {
	return window.output && wlr_wl_output_has_pointer_focus(window.output);
}

bool window_ready(void) {
	return window.output != NULL;
}

bool window_open(struct wlr_backend *backend) {
	wlr_multi_for_each_backend(backend, find_backend, NULL);
	if (!window.backend) {
		sway_log(SWAY_ERROR, "Nested Sway requires the Wayland backend");
		return false;
	}
	window.destroy.notify = destroy;
	wl_signal_add(&window.backend->events.destroy, &window.destroy);

	struct wl_display *display = wlr_wl_backend_get_remote_display(window.backend);
	// Include libdecor's globals in the roundtrip before requesting fullscreen.
	window.decor = libdecor_new(display, &decor_events);
	if (!window.decor) {
		return false;
	}
	struct wl_registry *registry = wl_display_get_registry(display);
	if (!registry) {
		return false;
	}
	wl_registry_add_listener(registry, &globals, NULL);
	int result = wl_display_roundtrip(display);
	wl_registry_destroy(registry);
	if (result < 0) {
		sway_log(SWAY_ERROR, "Lost the host display during startup");
		return false;
	}
	if (!window.compositor || !window.viewporter) {
		sway_log(SWAY_ERROR, "The host must support wl_compositor v4 and wp_viewporter");
		return false;
	}
	window.surface = wl_compositor_create_surface(window.compositor);
	if (!window.surface) {
		return false;
	}
	window.viewport = wp_viewporter_get_viewport(window.viewporter, window.surface);
	if (!window.viewport) {
		return false;
	}
	if (window.scales) {
		window.fractional = wp_fractional_scale_manager_v1_get_fractional_scale(
			window.scales, window.surface);
		if (!window.fractional) {
			return false;
		}
		wp_fractional_scale_v1_add_listener(window.fractional, &scale_listener, NULL);
	} else {
		wl_surface_add_listener(window.surface, &surface_listener, NULL);
	}
	window.frame = libdecor_decorate(window.decor, window.surface, &frame_events, NULL);
	if (!window.frame) {
		return false;
	}
	libdecor_frame_set_title(window.frame, "atowm");
	libdecor_frame_set_app_id(window.frame, "atowm-nested");
	libdecor_frame_set_min_content_size(window.frame, 640, 400);
	if (getenv("ATOWM_NESTED_FULLSCREEN")) {
		unsetenv("ATOWM_NESTED_FULLSCREEN");
		libdecor_frame_set_fullscreen(window.frame, NULL);
	}
	libdecor_frame_map(window.frame);
	if (wl_display_flush(display) < 0 && errno != EAGAIN) {
		sway_log_errno(SWAY_ERROR, "Lost the host display during startup");
		return false;
	}
	return true;
}
