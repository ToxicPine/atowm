// The parts of Hyprland that every file here needs, and how atowm names windows and workspaces.
#pragma once

#include <charconv>
#include <expected>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/desktop/state/FocusState.hpp>
#include <hyprland/src/desktop/view/Window.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/helpers/Monitor.hpp>
#include <hyprland/src/managers/SeatManager.hpp>
#include <hyprland/src/managers/SessionLockManager.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/protocols/core/Compositor.hpp>

namespace atowm {

inline HANDLE g_plugin = nullptr;

using Words = std::vector<std::string>;
// The reply, or a message for the person or program that asked.
using Reply = std::expected<std::string, std::string>;

inline std::unexpected<std::string> fail(std::string message) {
    return std::unexpected(std::move(message));
}

inline const std::string OK = "ok";

// Stable for the life of a window and never reused, unlike its address.
inline uint64_t idOf(const PHLWINDOW& window) {
    return window->m_stableID;
}

inline PHLWINDOW windowOf(uint64_t id) {
    for (const auto& window : g_pCompositor->m_windows) {
        if (window->m_isMapped && !window->m_fadingOut && window->m_stableID == id)
            return window;
    }
    return nullptr;
}

template <typename T>
std::optional<T> number(std::string_view text) {
    T value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size())
        return std::nullopt;
    return value;
}

// A window that must still be in the workspace that the caller owns.
// A workspace that extends over several monitors has a part on each. All but the first are called
// `WORKSPACE@MONITOR`. Callers only know the first name, which stands for all of them.
inline std::string_view wholeName(std::string_view part) {
    return part.substr(0, part.find('@'));
}

// The part that has the user's attention, or else the first one.
inline PHLWORKSPACE partNamed(const std::string& name) {
    const auto monitor = Desktop::focusState()->monitor();
    if (monitor && monitor->m_activeWorkspace && wholeName(monitor->m_activeWorkspace->m_name) == name)
        return monitor->m_activeWorkspace;
    return g_pCompositor->getWorkspaceByName(name);
}

inline std::expected<PHLWINDOW, std::string> windowIn(const std::string& workspace, const std::string& id) {
    const auto value = number<uint64_t>(id);
    const auto window = value ? windowOf(*value) : nullptr;
    if (!window || !window->m_workspace || wholeName(window->m_workspace->m_name) != workspace)
        return fail("This window is not in the workspace");
    return window;
}

inline bool locked() {
    return g_pSessionLockManager->isSessionLocked();
}

inline wl_client* clientOf(const PHLWINDOW& window) {
    const auto surface = window->wlSurface() ? window->wlSurface()->resource() : nullptr;
    return surface ? surface->client() : nullptr;
}

inline bool isWayland(const PHLWINDOW& window) {
    return window && !window->m_isX11 && window->m_workspace && clientOf(window);
}

}    // namespace atowm
