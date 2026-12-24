// Decides where a new window opens, before Hyprland maps it.
#pragma once

#include "desktop.hpp"
#include "tree.hpp"

namespace atowm {

struct Place {
    uint64_t anchor = 0;
    Side side = Side::Tab;
};

// A tiled window that nobody is dragging, in a workspace that can change.
bool tiled(const PHLWINDOW& window);

// `ANCHOR horizontal|vertical|tab SOCKET direct|fork strict|wait`: give the caller a private
// display. Its first tiled window opens beside the anchor, without focus.
Reply reserve(const std::string& workspace, const Words& words);

// `ID TOKEN WORKSPACE SIDE|- ANCHOR|-`: the first window of the process that has this token.
// `forget ID` ends that.
Reply expect(const Words& words);
void forget(const std::string& id);

// Mark a window that atowm asked to close. Its save dialog then stays with it.
void markClosing(uint64_t window, const std::string& request);
void clearClosing(const std::string& request);
std::string closing(uint64_t window);

void windowOpening(const PHLWINDOW& window);
void windowOpened(const PHLWINDOW& window);
void windowClosed(const PHLWINDOW& window);
std::optional<Place> placementOf(const PHLWINDOW& window);

void cancelLaunches();

}    // namespace atowm
