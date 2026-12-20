#ifndef ATOWM_WINDOW_H
#define ATOWM_WINDOW_H

#include <stdbool.h>
struct wlr_backend;
struct wlr_input_device;

bool window_open(struct wlr_backend *backend);
void window_coordinates(struct wlr_input_device *device, double *x, double *y);

#endif
