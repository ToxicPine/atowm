#ifndef SWAY_PLACEMENT_H
#define SWAY_PLACEMENT_H

#include <stdbool.h>

struct wl_client;
struct wlr_surface;
struct sway_view;

// Borrowed only for the synchronous xdg-shell map callback.
struct sway_placement {
	struct sway_workspace *workspace;
	struct sway_container *sibling;
};

bool atowm_tiled(struct sway_container *con);
struct sway_container *atowm_target(void);
bool atowm_is_bound(const struct wl_client *client);
bool atowm_prepare(struct wlr_surface *surface, bool floating,
		struct sway_placement *placement);
void atowm_placed(struct sway_view *view);

#endif
