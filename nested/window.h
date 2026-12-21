#ifndef ATOWM_WINDOW_H
#define ATOWM_WINDOW_H

#include <stdbool.h>
struct wlr_backend;
struct wlr_output;

bool window_open(struct wlr_backend *backend);
bool window_apply_resize(struct wlr_output *output);
bool window_ready(void);
bool window_has_pointer_focus(void);

#endif
