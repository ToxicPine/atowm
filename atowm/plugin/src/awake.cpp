#include "awake.hpp"

#include <chrono>
#include <vector>

#include <hyprland/src/helpers/time/Time.hpp>
#include <hyprland/src/protocols/core/Compositor.hpp>

namespace atowm {

namespace {

using namespace std::chrono_literals;

constexpr auto SPELL = 500ms;
constexpr int FRAME = 1000 / 15;

struct Waking {
    PHLWINDOWREF window;
    Time::steady_tp until;
};

std::vector<Waking> g_waking;
wl_event_source* g_timer = nullptr;

bool hidden(const PHLWINDOW& window) {
    return window->isHidden() || !window->m_workspace || !window->m_workspace->isVisible();
}

void drawFrame(const PHLWINDOW& window) {
    window->wlSurface()->resource()->breadthfirst(
        [](SP<CWLSurfaceResource> surface, const Vector2D&, void*) { surface->frame(Time::steadyNow()); }, nullptr);
}

void tick() {
    const auto now = Time::steadyNow();
    std::erase_if(g_waking, [&](const Waking& waking) {
        const auto window = waking.window.lock();
        if (!window || !window->m_isMapped || !window->wlSurface() || !window->wlSurface()->resource())
            return true;
        if (hidden(window) && now < waking.until) {
            // Hyprland suspends it again when any workspace changes.
            window->setSuspended(false);
            drawFrame(window);
            return false;
        }
        window->setSuspended(hidden(window));
        return true;
    });
    wl_event_source_timer_update(g_timer, g_waking.empty() ? 0 : FRAME);
}

}    // namespace

bool wake(const PHLWINDOW& window) {
    if (!hidden(window))
        return false;
    const auto until = Time::steadyNow() + SPELL;
    const auto found = std::ranges::find(g_waking, window, [](const Waking& waking) { return waking.window.lock(); });
    if (found != g_waking.end()) {
        found->until = until;
        return true;
    }
    if (!g_timer)
        g_timer = wl_event_loop_add_timer(g_pCompositor->m_wlEventLoop, [](void*) { tick(); return 0; }, nullptr);
    if (!g_timer)
        return false;
    g_waking.push_back({window, until});
    tick();
    return true;
}

void restAll() {
    for (auto& waking : g_waking)
        waking.until = {};
    if (g_timer) {
        tick();
        wl_event_source_remove(g_timer);
        g_timer = nullptr;
    }
}

}    // namespace atowm
