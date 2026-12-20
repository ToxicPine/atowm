// One host toplevel, one wlroots output. libdecor negotiates server decorations
// where available and draws the frame itself on hosts such as GNOME.
#include <libdecor.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <wlr/backend/multi.h>
#include <wlr/backend/wayland.h>
#include <wlr/interfaces/wlr_output.h>
#include "fractional-scale-v1-client-protocol.h"
#include "viewporter-client-protocol.h"
#include "log.h"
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
	struct wlr_output *output;
	struct wl_listener destroy;
	int width, height;
	uint32_t scale;
	bool configured, failed;
} window = {.width = 1120, .height = 700, .scale = 120};

static void resize(void) {
	if (!window.output) {
		return;
	}
	// wp_viewport uses logical units. wlroots truncates mode / scale, so
	// round pixels up to preserve every logical row and column at odd sizes.
	float scale = window.scale / 120.f;
	struct wlr_output_state state;
	wlr_output_state_init(&state);
	wlr_output_state_set_custom_mode(&state, ceilf(window.width * scale),
		ceilf(window.height * scale), 0);
	wlr_output_state_set_scale(&state, scale);
	wlr_output_send_request_state(window.output, &state);
	wlr_output_state_finish(&state);
}

// The Wayland backend normalizes host surface coordinates by buffer pixels.
// Undo that conversion before Sway maps the event into the output layout.
void window_coordinates(struct wlr_input_device *device, double *x, double *y) {
	if (window.output && wlr_input_device_is_wl(device)) {
		*x *= (double)window.output->width / window.width;
		*y *= (double)window.output->height / window.height;
	}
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
	bool changed = !window.configured;
	if (libdecor_configuration_get_content_size(config, frame, &width, &height)
			&& width > 0 && height > 0) {
		changed |= width != window.width || height != window.height;
		window.width = width;
		window.height = height;
	}
	struct libdecor_state *state = libdecor_state_new(window.width, window.height);
	libdecor_frame_commit(frame, state, config);
	libdecor_state_free(state);
	if (!changed) {
		// Acknowledge focus and decoration changes without relaying out Sway.
		wl_surface_commit(window.surface);
		return;
	}
	// Fit the last buffer immediately, even if a tiled app is slow to redraw.
	wp_viewport_set_destination(window.viewport, window.width, window.height);
	wl_surface_commit(window.surface);
	window.configured = true;
	resize();
}

static void close_window(struct libdecor_frame *frame, void *data) {
	sway_terminate(EXIT_SUCCESS);
}

static void commit(struct libdecor_frame *frame, void *data) {
	wl_surface_commit(window.surface);
}

static void error(struct libdecor *context, enum libdecor_error code, const char *message) {
	sway_log(SWAY_ERROR, "Host window: %s", message);
	window.failed = true;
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

static void destroy(struct wl_listener *listener, void *data) {
	wl_list_remove(&listener->link);
	window.output = NULL;
	libdecor_frame_unref(window.frame);
	libdecor_unref(window.decor);
	if (window.fractional) {
		wp_fractional_scale_v1_destroy(window.fractional);
		wp_fractional_scale_manager_v1_destroy(window.scales);
	}
	wp_viewport_destroy(window.viewport);
	wp_viewporter_destroy(window.viewporter);
	wl_surface_destroy(window.surface);
	wl_compositor_destroy(window.compositor);
}

static void open_window(struct wlr_backend *backend, void *data) {
	if (!wlr_backend_is_wl(backend)) {
		return;
	}
	struct wl_display *display = wlr_wl_backend_get_remote_display(backend);
	struct wl_registry *registry = wl_display_get_registry(display);
	wl_registry_add_listener(registry, &globals, NULL);
	wl_display_roundtrip(display);
	wl_registry_destroy(registry);
	if (!window.compositor || !window.viewporter) {
		sway_log(SWAY_ERROR, "The host must support wl_compositor and wp_viewporter");
		return;
	}
	window.surface = wl_compositor_create_surface(window.compositor);
	window.viewport = wp_viewporter_get_viewport(window.viewporter, window.surface);
	if (window.scales) {
		window.fractional = wp_fractional_scale_manager_v1_get_fractional_scale(
			window.scales, window.surface);
		wp_fractional_scale_v1_add_listener(window.fractional, &scale_listener, NULL);
	} else {
		wl_surface_add_listener(window.surface, &surface_listener, NULL);
	}
	window.decor = libdecor_new(display, &decor_events);
	if (!window.decor) {
		return;
	}
	window.frame = libdecor_decorate(window.decor, window.surface, &frame_events, NULL);
	if (!window.frame) {
		return;
	}
	libdecor_frame_set_title(window.frame, "atowm");
	libdecor_frame_set_app_id(window.frame, "atowm-nested");
	libdecor_frame_set_min_content_size(window.frame, 640, 400);
	libdecor_frame_map(window.frame);
	// xdg-shell forbids attaching the first buffer before initial configure.
	// Once mapped, wlroots dispatches this connection in Sway's event loop.
	while (!window.configured) {
		if (window.failed || wl_display_dispatch(display) < 0) {
			return;
		}
	}
	window.output = wlr_wl_output_create_from_surface(backend, window.surface);
	if (window.output) {
		window.destroy.notify = destroy;
		wl_signal_add(&window.output->events.destroy, &window.destroy);
		wlr_output_lock_software_cursors(window.output, true);
		resize();
	}
}

bool window_open(struct wlr_backend *backend) {
	wlr_multi_for_each_backend(backend, open_window, NULL);
	return window.output != NULL;
}
