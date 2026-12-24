// Keys, clicks, drags and scrolling for windows that nobody is using.
#pragma once

#include "desktop.hpp"

namespace atowm {

// `key K…`, `click X Y BUTTON COUNT`, `drag X Y X2 Y2 BUTTON` or `scroll X Y DIRECTION STEPS`.
Reply input(const PHLWINDOW& window, const Words& gesture);

}    // namespace atowm
