// What shortcuts, the shell and `atowm` can do with windows.
#pragma once

#include "desktop.hpp"

namespace atowm {

// A shortcut, which acts on whatever has focus.
Reply shortcut(const Words& words);
// A request from the shell. It names a workspace and a window, so focus does not matter.
Reply request(const Words& words);

Words split(std::string_view text);

}    // namespace atowm
