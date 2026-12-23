#include "HostWindow.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fractional-scale-v1.hpp>
#include <libdecor.h>
#include <utility>
#include <viewporter.hpp>
#include <wayland.hpp>

using namespace Aquamarine;
using Hyprutils::Math::Vector2D;

static libdecor_interface CONTEXT = {
    .error = [](libdecor*, libdecor_error, const char* message) { std::fprintf(stderr, "Host window: %s\n", message); },
};

CHostWindow::CHostWindow(wl_display* display, wl_surface* surface, Shared<CCWpViewporter> viewporter, Shared<CCWpFractionalScaleManagerV1> scales) : m_surface(surface) {
    static libdecor_frame_interface events = {
        .configure = [](libdecor_frame*, libdecor_configuration* config, void* self) { static_cast<CHostWindow*>(self)->configure(config); },
        .close =
            [](libdecor_frame*, void* self) {
                // This can destroy the window.
                if (const auto close = static_cast<CHostWindow*>(self)->onClose)
                    close();
            },
        .commit = [](libdecor_frame*, void* self) { wl_surface_commit(static_cast<CHostWindow*>(self)->m_surface); },
    };

    m_viewport = Hyprutils::Memory::makeShared<CCWpViewport>(viewporter->sendGetViewport(reinterpret_cast<wl_proxy*>(surface)));
    if (scales) {
        m_fractional = Hyprutils::Memory::makeShared<CCWpFractionalScaleV1>(scales->sendGetFractionalScale(reinterpret_cast<wl_proxy*>(surface)));
        m_fractional->setPreferredScale([this](CCWpFractionalScaleV1*, uint32_t scale) { setScale(scale); });
    }

    m_decor = libdecor_new(display, &CONTEXT);
    m_frame = libdecor_decorate(m_decor, surface, &events, this);
    libdecor_frame_set_title(m_frame, "atowm");
    libdecor_frame_set_app_id(m_frame, "atowm-nested-hyprland");
    libdecor_frame_set_min_content_size(m_frame, 640, 400);
    if (getenv("ATOWM_NESTED_FULLSCREEN")) {
        unsetenv("ATOWM_NESTED_FULLSCREEN");
        libdecor_frame_set_fullscreen(m_frame, nullptr);
    }
    libdecor_frame_map(m_frame);
}

CHostWindow::~CHostWindow() {
    libdecor_frame_unref(m_frame);
    libdecor_unref(m_decor);
    if (m_fractional)
        m_fractional->sendDestroy();
    m_viewport->sendDestroy();
}

void CHostWindow::configure(libdecor_configuration* config) {
    auto state = LIBDECOR_WINDOW_STATE_NONE;
    libdecor_configuration_get_window_state(config, &state);
    const bool was = std::exchange(m_fullscreen, state & LIBDECOR_WINDOW_STATE_FULLSCREEN);
    if (!was && m_fullscreen)
        m_restored = m_size;

    int width = 0, height = 0;
    const bool given = libdecor_configuration_get_content_size(config, m_frame, &width, &height) && width > 0 && height > 0;
    // An empty configure leaves the restored size up to the window.
    const auto size = given ? Vector2D(width, height) : was && !m_fullscreen ? m_restored : m_size;
    const bool changed = !std::exchange(m_configured, true) || size != m_size;
    m_size = size;

    auto* content = libdecor_state_new(m_size.x, m_size.y);
    libdecor_frame_commit(m_frame, content, config);
    libdecor_state_free(content);
    // Fit the last picture right away. A new one can take a few frames.
    m_viewport->sendSetDestination(m_size.x, m_size.y);
    wl_surface_commit(m_surface);
    if (changed && onResize)
        onResize();
}

Vector2D CHostWindow::pixels() const {
    // Round up, so that no row or column goes missing.
    return {std::ceil(m_size.x * m_scale / 120), std::ceil(m_size.y * m_scale / 120)};
}

void CHostWindow::setScale(uint32_t scale) {
    if (!scale || scale == m_scale)
        return;
    m_scale = scale;
    if (m_configured && onResize)
        onResize();
}

void CHostWindow::toggleFullscreen() {
    // The host decides, and reports the outcome in the next configure.
    if (m_fullscreen)
        libdecor_frame_unset_fullscreen(m_frame);
    else
        libdecor_frame_set_fullscreen(m_frame, nullptr);
}
