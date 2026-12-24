// The host window behind a nested output: its frame, size, scale and fullscreen state.
#pragma once
#include <functional>
#include <hyprutils/math/Vector2D.hpp>
#include <hyprutils/memory/SharedPtr.hpp>

struct wl_display;
struct wl_surface;
class CCWpFractionalScaleManagerV1;
class CCWpFractionalScaleV1;
class CCWpViewport;
class CCWpViewporter;
struct libdecor;
struct libdecor_configuration;
struct libdecor_frame;

namespace Aquamarine {

class CHostWindow {
  public:
    template <class T>
    using Shared = Hyprutils::Memory::CSharedPointer<T>;

    CHostWindow(wl_display* display, wl_surface* surface, Shared<CCWpViewporter> viewporter, Shared<CCWpFractionalScaleManagerV1> scales);
    ~CHostWindow();
    CHostWindow(const CHostWindow&) = delete;

    void toggleFullscreen();
    // `scale` counts 120ths, as the protocol does.
    void setScale(uint32_t scale);
    Hyprutils::Math::Vector2D size() const { return m_size; }
    Hyprutils::Math::Vector2D pixels() const;
    float scale() const { return m_scale / 120.F; }

    std::function<void()> onResize, onClose;

  private:
    void configure(libdecor_configuration* config);

    wl_surface* m_surface;
    Shared<CCWpViewport> m_viewport;
    Shared<CCWpFractionalScaleV1> m_fractional;
    libdecor* m_decor = nullptr;
    libdecor_frame* m_frame = nullptr;
    Hyprutils::Math::Vector2D m_size = {1120, 700}, m_restored = m_size;
    uint32_t m_scale = 120;
    bool m_configured = false, m_fullscreen = false;
};

}    // namespace Aquamarine
