// Windows that nobody sees stop drawing. These keep some of them drawing for a capture.
#pragma once

#include "desktop.hpp"

namespace atowm {

// Let a hidden window draw for a moment. False if it is on screen and draws anyway.
bool wake(const PHLWINDOW& window);

// Stop at once, before the plugin goes away.
void restAll();

}    // namespace atowm
