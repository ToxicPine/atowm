// Window titles: the tabs of a group, the rows of a stack and the title of a single window.
#pragma once

#include <hyprland/src/render/Texture.hpp>
#include <hyprland/src/render/decorations/IHyprWindowDecoration.hpp>

#include "desktop.hpp"
#include "style.hpp"
#include "tree.hpp"

namespace atowm {

struct Title {
    Box box;
    uint64_t window = 0;    // For a container, the window that had focus last.
    bool group = false;
    bool front = false;    // Of its siblings, the one that had focus last.
    bool selected = false;    // Inside a container that `focus parent` selected.
};

class Titles : public IHyprWindowDecoration {
  public:
    explicit Titles(PHLWINDOW window);
    ~Titles() override;

    static void set(const PHLWINDOW& window, std::vector<Title> titles);
    static void damage(const PHLWINDOW& window);

    SDecorationPositioningInfo getPositioningInfo() override;
    void onPositioningReply(const SDecorationPositioningReply&) override {}
    void draw(PHLMONITOR monitor, float const& alpha) override;
    eDecorationType getDecorationType() override { return DECORATION_CUSTOM; }
    void updateWindow(PHLWINDOW) override {}
    void damageEntire() override;
    eDecorationLayer getDecorationLayer() override { return DECORATION_LAYER_UNDER; }
    // Not solid, so the window's own border and shadow stay around the window.
    uint64_t getDecorationFlags() override { return DECORATION_NON_SOLID; }
    std::string getDisplayName() override { return "atowm titles"; }

    // Those on screen at a point.
    static const Titles* under(const Vector2D& point);
    const Title* at(const Vector2D& point) const;
    // The window behind the next title, or 0 at an end.
    uint64_t beside(int step) const;

  private:
    struct Text {
        std::string content;
        uint32_t color = 0;
        int width = 0, size = 0;
        SP<Render::ITexture> texture;
    };

    PHLWINDOWREF m_owner;
    uint64_t m_id;
    std::vector<Title> m_titles;
    SBoxExtents m_extents;
    std::vector<Text> m_texts;

    Vector2D offset() const;
    Tone tone(const Title& title) const;
    SP<Render::ITexture> text(const std::string& content, const CHyprColor& color, int width, int size);
    void paint(const Title& title, const PHLMONITOR& monitor, const Vector2D& shift, float alpha);
};

// A click shows a window, a middle click closes it, a drag moves it, and scrolling walks through a strip.
void titleButton(const IPointer::SButtonEvent& event, Event::SCallbackInfo& info);
void titleMotion(const Vector2D& point);
void titleWheel(const IPointer::SAxisEvent& event, Event::SCallbackInfo& info);

// The outline around a container that `focus parent` selected.
void drawSelection(const PHLMONITOR& monitor);

}    // namespace atowm
