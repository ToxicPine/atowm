#ifndef SWAY_CONTROLLER_H
#define SWAY_CONTROLLER_H

#include <stdbool.h>

struct sway_container;
struct sway_workspace;

// Whether moving con to ws would take a controller out of its workspace.
// A NULL workspace is the scratchpad.
bool atowm_held(struct sway_container *con, struct sway_workspace *ws);

// The same check for a move someone asked for. Also tells the shell why.
bool atowm_refuse_move(struct sway_container *con, struct sway_workspace *ws);

// Ask before wrapping a workspace's tiles to move them together. Wrapping
// changes the layout, even if the move is then refused.
bool atowm_refuse_moves(struct sway_workspace *ws);

#endif
