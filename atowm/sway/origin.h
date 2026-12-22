#ifndef ATOWM_ORIGIN_H
#define ATOWM_ORIGIN_H
#include <json.h>
#include <stdbool.h>

struct sway_container;

// Choose a width for the tag before the title is laid out. 0 while the window
// is at home, or when there is no room.
int atowm_origin_fit(struct sway_container *con);
// Put it at the end of the title's face, inside the frame.
void atowm_origin_place(struct sway_container *con, int x, int top, int bottom);
void atowm_origin_paint(struct sway_container *con, bool focused);
// Text keeps the font it was created with. The next fit draws the tag again.
void atowm_origin_erase(struct sway_container *con);
void atowm_origin_destroy(struct sway_container *con);
// NULL while the window is at home.
json_object *atowm_origin_describe(struct sway_container *con);

#endif
