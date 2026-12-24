#include "titles.hpp"

#include <algorithm>
#include <cmath>
#include <linux/input-event-codes.h>
#include <pango/pangocairo.h>
#include <unordered_map>

#include <hyprland/src/config/shared/actions/ConfigActions.hpp>
#include <hyprland/src/layout/LayoutManager.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/managers/KeybindManager.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <hyprland/src/protocols/LayerShell.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/render/decorations/DecorationPositioner.hpp>
#include <hyprland/src/render/pass/BorderPassElement.hpp>
#include <hyprland/src/render/pass/RectPassElement.hpp>
#include <hyprland/src/render/pass/TexPassElement.hpp>

#include "tiles.hpp"

namespace atowm {

static std::unordered_map<uint64_t, Titles*> g_titles;

static CBox boxOf(const Box& box) {
    return {box.x, box.y, box.w, box.h};
}

Titles::Titles(PHLWINDOW window) : IHyprWindowDecoration(window), m_owner(window), m_id(idOf(window)) {
    g_titles[m_id] = this;
}

Titles::~Titles() {
    g_titles.erase(m_id);
}

void Titles::set(const PHLWINDOW& window, std::vector<Title> titles) {
    auto found = g_titles.find(idOf(window));
    if (found == g_titles.end()) {
        if (titles.empty())
            return;
        auto created = makeUnique<Titles>(window);
        HyprlandAPI::addWindowDecoration(g_plugin, window, std::move(created));
        found = g_titles.find(idOf(window));
        if (found == g_titles.end())
            return;
    }
    auto* self = found->second;
    if (window->isFullscreen())
        titles.clear();
    self->damageEntire();
    self->m_titles = std::move(titles);
    self->damageEntire();

    SBoxExtents extents;
    const auto at = window->m_realPosition->goal(), end = at + window->m_realSize->goal();
    for (const auto& title : self->m_titles) {
        const auto& box = title.box;
        extents.topLeft.x = std::max(extents.topLeft.x, at.x - box.x);
        extents.topLeft.y = std::max(extents.topLeft.y, at.y - box.y);
        extents.bottomRight.x = std::max(extents.bottomRight.x, box.x + box.w - end.x);
        extents.bottomRight.y = std::max(extents.bottomRight.y, box.y + box.h - end.y);
    }
    if (self->m_extents != extents) {
        self->m_extents = extents;
        g_pDecorationPositioner->repositionDeco(self);
    }
}

void Titles::damage(const PHLWINDOW& window) {
    if (const auto found = g_titles.find(idOf(window)); found != g_titles.end())
        found->second->damageEntire();
}

SDecorationPositioningInfo Titles::getPositioningInfo() {
    SDecorationPositioningInfo info;
    info.policy = DECORATION_POSITION_ABSOLUTE;
    info.edges = DECORATION_EDGE_TOP | DECORATION_EDGE_BOTTOM | DECORATION_EDGE_LEFT | DECORATION_EDGE_RIGHT;
    info.desiredExtents = m_extents;
    return info;
}

// Titles follow their window while it moves.
Vector2D Titles::offset() const {
    const auto window = m_owner.lock();
    auto offset = window->m_realPosition->value() - window->m_realPosition->goal() + window->m_floatingOffset;
    if (window->m_workspace && !window->m_pinned)
        offset += window->m_workspace->m_renderOffset->value();
    return offset;
}

void Titles::damageEntire() {
    if (!m_owner)
        return;
    const auto shift = offset();
    for (const auto& title : m_titles)
        g_pHyprRenderer->damageBox(boxOf(title.box).translate(shift).expand(2));
}

Tone Titles::tone(const Title& title) const {
    const auto window = windowOf(title.window);
    if (window && window->m_isUrgent)
        return Tone::Urgent;
    if (title.selected || (!title.group && window && window == Desktop::focusState()->window()))
        return Tone::Focused;
    return title.front ? Tone::Selected : Tone::Other;
}

// Hyprland's own `renderText` cuts long text off instead of shortening it.
static SP<Render::ITexture> write(const std::string& content, const CHyprColor& color, int width, int size) {
    auto* font = pango_font_description_new();
    pango_font_description_set_family(font, g_style.font.c_str());
    pango_font_description_set_absolute_size(font, size * PANGO_SCALE);
    pango_font_description_set_weight(font, static_cast<PangoWeight>(g_style.weight));
    const auto draw = [&](cairo_surface_t* surface) {
        auto* cairo = cairo_create(surface);
        auto* layout = pango_cairo_create_layout(cairo);
        pango_layout_set_font_description(layout, font);
        pango_layout_set_text(layout, content.c_str(), -1);
        pango_layout_set_single_paragraph_mode(layout, true);
        pango_layout_set_width(layout, width * PANGO_SCALE);
        pango_layout_set_ellipsize(layout, PANGO_ELLIPSIZE_END);
        cairo_set_source_rgba(cairo, color.r, color.g, color.b, color.a);
        pango_cairo_show_layout(cairo, layout);
        PangoRectangle extents;
        pango_layout_get_pixel_extents(layout, nullptr, &extents);
        g_object_unref(layout);
        cairo_destroy(cairo);
        cairo_surface_flush(surface);
        return extents;
    };
    auto* probe = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 1, 1);
    const auto extents = draw(probe);
    cairo_surface_destroy(probe);
    auto* surface = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, std::clamp(extents.x + extents.width, 1, width), std::max(extents.height, 1));
    draw(surface);
    pango_font_description_free(font);
    auto texture = g_pHyprRenderer->createTexture(surface);
    cairo_surface_destroy(surface);
    return texture;
}

SP<Render::ITexture> Titles::text(const std::string& content, const CHyprColor& color, int width, int size) {
    const auto hex = color.getAsHex();
    const auto found = std::ranges::find_if(m_texts, [&](const auto& text) {
        return text.color == hex && text.width == width && text.size == size && text.content == content;
    });
    if (found != m_texts.end())
        return found->texture;
    // Old titles and widths, such as those of a finished resize.
    if (m_texts.size() > 4 * m_titles.size() + 4)
        m_texts.clear();
    auto texture = write(content, color, width, size);
    m_texts.push_back({content, hex, width, size, texture});
    return texture;
}

static void fill(const CBox& box, CHyprColor color, int rounding, float alpha) {
    if (box.w <= 0 || box.h <= 0 || color.a == 0)
        return;
    color.a *= alpha;
    CRectPassElement::SRectData data;
    data.box = box;
    data.color = color;
    data.round = rounding;
    g_pHyprRenderer->m_renderPass.add(makeUnique<CRectPassElement>(data));
}

static CHyprColor mix(const CHyprColor& a, const CHyprColor& b, double amount) {
    const auto part = [&](double from, double to) { return static_cast<float>(from + (to - from) * amount); };
    return CHyprColor(part(a.r, b.r), part(a.g, b.g), part(a.b, b.b), static_cast<float>(a.a));
}

void Titles::paint(const Title& title, const PHLMONITOR& monitor, const Vector2D& shift, float alpha) {
    const auto scale = monitor->m_scale;
    const auto& paint = g_style.paint(tone(title));
    // Titles that touch share one frame, in the colours of the tab in front.
    const auto index = static_cast<size_t>(&title - m_titles.data());
    const auto* before = index && g_style.metrics.tabGap == 0 ? &m_titles[index - 1] : nullptr;
    const bool beside = before && before->box.y == title.box.y, below = before && !beside;
    const auto front = std::ranges::find_if(m_titles, [](const auto& other) { return other.front; });
    const auto& around = g_style.paint(tone(front == m_titles.end() ? title : *front));
    auto box = boxOf(title.box).translate(shift - monitor->m_position).scale(scale).round();
    const int line = g_style.border ? std::max(1L, std::lround(g_style.border * scale)) : 0;
    const int rounding = std::lround(g_style.rounding * scale);

    if (line) {
        fill(box, around.frame, rounding, alpha);
        if (!below)
            fill({box.x, box.y, box.w, double(line)}, around.edge, 0, alpha);
    }
    const int left = beside ? 0 : line, top = below ? 0 : line;
    const CBox face{box.x + left, box.y + top, box.w - left - line, box.h - top - line};
    if (g_style.shade) {
        // A raised title: light from above, shadow below.
        const double band = std::lround(5 * scale) - top;
        fill({face.x, face.y, face.w, band}, mix(paint.face, paint.edge, 0.18), 0, alpha);
        fill({face.x, face.y + band, face.w, face.h - 2 * band}, paint.face, 0, alpha);
        fill({face.x, face.y + face.h - band, face.w, band}, mix(paint.face, CHyprColor(0xFF000000), 0.15), 0, alpha);
    } else
        fill(face, paint.face, std::max(0, rounding - line), alpha);

    const auto window = windowOf(title.window);
    const int width = box.w - 2 * std::lround(g_style.padding * scale);
    if (!window || width < 8)
        return;
    const auto& name = window->m_title.empty() ? window->m_class : window->m_title;
    const auto texture = text(name, paint.text, width, std::lround(g_style.size * scale));
    if (!texture)
        return;
    const auto size = texture->m_size;
    CTexPassElement::SRenderData data;
    data.tex = texture;
    data.a = alpha;
    data.box = CBox{box.x + (g_style.center ? (box.w - size.x) / 2 : g_style.padding * scale),
        box.y + (box.h - size.y) / 2, size.x, size.y}.round();
    g_pHyprRenderer->m_renderPass.add(makeUnique<CTexPassElement>(std::move(data)));
}

void Titles::draw(PHLMONITOR monitor, float const& alpha) {
    if (!m_owner)
        return;
    const auto shift = offset();
    for (const auto& title : m_titles)
        paint(title, monitor, shift, alpha);
}

const Title* Titles::at(const Vector2D& point) const {
    const auto local = point - offset();
    const auto found =
        std::ranges::find_if(m_titles, [&](const auto& title) { return title.box.contains(local.x, local.y); });
    return found == m_titles.end() ? nullptr : &*found;
}

const Titles* Titles::under(const Vector2D& point) {
    for (const auto& [_, titles] : g_titles) {
        const auto window = titles->m_owner.lock();
        if (window && window->m_workspace && window->m_workspace->isVisible() && !window->isHidden() && titles->at(point))
            return titles;
    }
    return nullptr;
}

// Hyprland looks for a tiled window in its place in the layout, and a title is outside of that.
static const Titles* titlesUnder(const Vector2D& point) {
    // An open menu decides about the next click.
    if (locked() || g_pSeatManager->m_seatGrab || g_layoutManager->dragController()->target())
        return nullptr;
    const auto* found = Titles::under(point);
    if (!found)
        return nullptr;
    // A window or menu in front.
    if (g_pCompositor->vectorToWindowUnified(point, Desktop::View::ALLOW_FLOATING))
        return nullptr;
    const auto monitor = g_pCompositor->getMonitorFromVector(point);
    Vector2D at;
    PHLLS layer;
    if (!monitor || g_pCompositor->vectorToLayerPopupSurface(point, monitor, &at, &layer))
        return nullptr;
    for (const auto level : {ZWLR_LAYER_SHELL_V1_LAYER_TOP, ZWLR_LAYER_SHELL_V1_LAYER_OVERLAY}) {
        if (g_pCompositor->vectorToLayerSurface(point, &monitor->m_layerSurfaceLayers[level], &at, &layer))
            return nullptr;
    }
    return found;
}

// The title that the left button is on.
static struct {
    uint64_t window = 0;
    Vector2D from;
    bool moving = false;
} g_held;

// The distance in pixels that turns a click into a drag, as in Sway.
constexpr double DRAG = 9;
// One step of a wheel is 15.
constexpr double NOTCH = 14;

void titleButton(const IPointer::SButtonEvent& event, Event::SCallbackInfo& info) {
    const auto point = g_pInputManager->getMouseCoordsInternal();
    if (event.state != WL_POINTER_BUTTON_STATE_PRESSED) {
        if (event.button != BTN_LEFT || !g_held.window)
            return;
        info.cancelled = true;
        if (std::exchange(g_held, {}).moving)
            CKeybindManager::changeMouseBindMode(MBIND_INVALID);
        return;
    }
    if (event.button != BTN_LEFT && event.button != BTN_MIDDLE)
        return;
    const auto* titles = titlesUnder(point);
    const auto* title = titles ? titles->at(point) : nullptr;
    const auto window = title ? windowOf(title->window) : nullptr;
    if (!window)
        return;
    info.cancelled = true;
    if (event.button == BTN_MIDDLE) {
        if (!title->group)
            window->sendClose();
        return;
    }
    // The title of a group only shows the group.
    g_held = {.window = title->group ? 0 : title->window, .from = point};
    bring(window, Desktop::FOCUS_REASON_CLICK);
}

void titleMotion(const Vector2D& point) {
    if (!g_held.window || g_held.moving || point.distance(g_held.from) < DRAG)
        return;
    const auto window = windowOf(g_held.window);
    if (!window || window->isFullscreen() || locked()) {
        g_held = {};
        return;
    }
    g_held.moving = true;
    // The layout finds the title or edge that it is dropped on.
    g_layoutManager->beginDragTarget(window->layoutTarget(), MBIND_MOVE);
}

void titleWheel(const IPointer::SAxisEvent& event, Event::SCallbackInfo& info) {
    const auto* titles = event.delta != 0 ? titlesUnder(g_pInputManager->getMouseCoordsInternal()) : nullptr;
    if (!titles)
        return;
    info.cancelled = true;
    // A touchpad sends many small steps for what a wheel does in one.
    static double turned = 0;
    if (std::signbit(turned) != std::signbit(event.delta))
        turned = 0;
    turned += event.delta;
    if (std::abs(turned) < NOTCH)
        return;
    turned = 0;
    if (const auto next = windowOf(titles->beside(event.delta > 0 ? 1 : -1)))
        bring(next, Desktop::FOCUS_REASON_CLICK);
}

uint64_t Titles::beside(int step) const {
    const auto current = std::ranges::find_if(m_titles, [](const auto& title) { return title.front; });
    const auto index = current - m_titles.begin() + step;
    return index >= 0 && index < std::ssize(m_titles) ? m_titles[index].window : 0;
}

void drawSelection(const PHLMONITOR& monitor) {
    auto* tiles = monitor ? Tiles::of(monitor->m_activeWorkspace) : nullptr;
    const auto* node = tiles ? tiles->tree().selected() : nullptr;
    if (!node || monitor->m_activeWorkspace->m_hasFullscreenWindow)
        return;
    const auto line = std::max(1L, std::lround(2 * monitor->m_scale));
    CBorderPassElement::SBorderData data;
    data.box = boxOf(node->box).translate(monitor->m_activeWorkspace->m_renderOffset->value() - monitor->m_position)
                   .scale(monitor->m_scale).round();
    data.grad1 = Config::CGradientValueData(g_style.outline);
    data.borderSize = line;
    data.round = std::lround(g_style.rounding * monitor->m_scale);
    g_pHyprRenderer->m_renderPass.add(makeUnique<CBorderPassElement>(data));
}

}    // namespace atowm
