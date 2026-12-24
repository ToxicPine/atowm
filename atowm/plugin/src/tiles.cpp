#include "tiles.hpp"

#include <algorithm>

#include <hyprland/src/layout/algorithm/Algorithm.hpp>
#include <hyprland/src/layout/space/Space.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <hyprland/src/render/Renderer.hpp>

#include "launch.hpp"
#include "style.hpp"
#include "titles.hpp"

namespace atowm {

static std::vector<Tiles*> g_all;

Tiles::Tiles() : m_tree(Layout::Row) {
    g_all.push_back(this);
}

Tiles::~Tiles() {
    std::erase(g_all, this);
}

const std::vector<Tiles*>& Tiles::all() {
    return g_all;
}

Tiles* Tiles::of(const PHLWORKSPACE& workspace) {
    const auto found = std::ranges::find_if(g_all, [&](auto* tiles) { return tiles->workspace() == workspace; });
    return workspace && found != g_all.end() ? *found : nullptr;
}

Tiles* Tiles::of(const PHLWINDOW& window) {
    auto* tiles = window && !window->m_isFloating ? of(window->m_workspace) : nullptr;
    return tiles && tiles->m_tree.find(idOf(window)) ? tiles : nullptr;
}

PHLWORKSPACE Tiles::workspace() const {
    const auto space = m_parent ? m_parent->space() : nullptr;
    return space ? space->workspace() : nullptr;
}

void Tiles::insert(const Target& target) {
    const auto window = target->window();
    const auto id = idOf(window);
    m_targets[id] = target;
    if (m_tree.empty()) {
        // A tall display starts with rows.
        const auto area = m_parent->space()->workArea();
        m_tree.arrangeAs(m_tree.root(), area.h > area.w ? Layout::Column : Layout::Row);
    }
    const auto place = placementOf(window);
    auto* anchor = place ? m_tree.find(place->anchor) : nullptr;
    if (anchor)
        m_tree.insert(id, anchor, place->side);
    else
        m_tree.insert(id);
    const auto shown = workspace();
    if (shown && shown->isVisible() && !window->m_noInitialFocus)
        m_tree.focus(id);
}

void Tiles::newTarget(Target target) {
    if (!target->window())
        return;
    insert(target);
    apply();
}

void Tiles::movedTarget(Target target, std::optional<Vector2D>) {
    if (!target->window())
        return;
    if (g_layoutManager->dragController()->wasDraggingWindow() && !m_tree.empty())
        drop(target, g_pInputManager->getMouseCoordsInternal());
    else
        insert(target);
    apply();
}

// The title of a window makes a tab. Its nearest edge makes a split.
void Tiles::drop(const Target& target, const Vector2D& point) {
    const auto id = idOf(target->window());
    m_targets[id] = target;
    Node* under = nullptr;
    auto side = Side::Tab;
    for (auto* leaf : m_tree.root()->leaves()) {
        // A group's strip belongs to several titles. Each one leads to its own window.
        for (auto* node = leaf; node->parent; node = node->parent) {
            // The titles inside a tab behind keep the place that they had in front.
            if (node->parent->visible && node->title.contains(point.x, point.y))
                under = leaf;
        }
        if (under)
            break;
    }
    if (!under) {
        double nearest = INFINITY;
        for (auto* leaf : m_tree.root()->leaves()) {
            const auto& box = leaf->content;
            if (!leaf->visible)
                continue;
            const auto dx = std::max({box.x - point.x, 0.0, point.x - box.x - box.w});
            const auto dy = std::max({box.y - point.y, 0.0, point.y - box.y - box.h});
            if (std::hypot(dx, dy) < nearest) {
                nearest = std::hypot(dx, dy);
                under = leaf;
            }
        }
        if (under) {
            const auto& box = under->content;
            const auto x = (point.x - box.x) / box.w - 0.5;
            const auto y = (point.y - box.y) / box.h - 0.5;
            side = std::abs(x) > std::abs(y) ? (x < 0 ? Side::Left : Side::Right) :
                                               (y < 0 ? Side::Above : Side::Below);
        }
    }
    if (under)
        m_tree.insert(id, under, side);
    else
        m_tree.insert(id);
    m_tree.focus(id);
}

void Tiles::removeTarget(Target target) {
    const auto entry = std::ranges::find_if(m_targets, [&](const auto& item) { return item.second == target; });
    if (entry == m_targets.end())
        return;
    const auto id = entry->first;
    m_targets.erase(entry);
    m_next = m_tree.remove(id);
    if (const auto window = target->window()) {
        Titles::set(window, {});
        // It leaves this layout, so nothing else would show it again.
        if (window->isHidden())
            window->setHidden(false);
    }
    apply();
}

Tiles::Target Tiles::getNextCandidate(Target old) {
    auto next = m_next;
    if (const auto window = old->window()) {
        for (auto* node = m_tree.find(idOf(window)); node && node->parent; node = node->parent) {
            Node* recent = nullptr;
            for (const auto& child : node->parent->children) {
                if (child.get() != node && (!recent || child->recent() > recent->recent()))
                    recent = child.get();
            }
            if (recent) {
                next = recent->activeLeaf()->window;
                break;
            }
        }
    }
    const auto found = m_targets.find(next);
    return found == m_targets.end() ? nullptr : found->second.lock();
}

void Tiles::resizeTarget(const Vector2D& delta, Target target, ::Layout::eRectCorner corner) {
    auto* node = target->window() ? m_tree.find(idOf(target->window())) : nullptr;
    if (!node)
        return;
    const bool left = corner & (::Layout::CORNER_TOPLEFT | ::Layout::CORNER_BOTTOMLEFT);
    const bool top = corner & (::Layout::CORNER_TOPLEFT | ::Layout::CORNER_TOPRIGHT);
    if (delta.x != 0)
        m_tree.drag(node, left ? Direction::Left : Direction::Right, delta.x, SMALLEST);
    if (delta.y != 0)
        m_tree.drag(node, top ? Direction::Up : Direction::Down, delta.y, SMALLEST);
    apply();
}

void Tiles::recalculate(::Layout::eRecalculateReason) {
    apply();
}

void Tiles::swapTargets(Target a, Target b) {
    const auto first = idOf(a->window()), second = idOf(b->window());
    auto *left = m_tree.find(first), *right = m_tree.find(second);
    if (left && right)
        m_tree.swap(left, right);
    else if (left) {
        m_tree.replace(first, second);
        m_targets.erase(first);
        m_targets[second] = b;
        Titles::set(a->window(), {});
    } else if (right) {
        m_tree.replace(second, first);
        m_targets.erase(second);
        m_targets[first] = a;
        Titles::set(b->window(), {});
    }
    apply();
}

void Tiles::moveTargetInDirection(Target target, Math::eDirection direction, bool) {
    auto* node = target->window() ? m_tree.find(idOf(target->window())) : nullptr;
    const auto way = atowm::direction(Math::toString(direction));
    if (node && way && m_tree.move(node, *way))
        apply();
}

void Tiles::apply() {
    const auto space = m_parent ? m_parent->space() : nullptr;
    if (m_applying || !space || !space->workspace())
        return;
    m_applying = true;
    const auto area = space->workArea();
    m_tree.arrange({area.x, area.y, area.w, area.h}, g_style.metrics);

    std::vector<PHLWINDOW> behind;
    const auto focused = Desktop::focusState()->window();
    for (auto* leaf : m_tree.root()->leaves()) {
        const auto target = m_targets[leaf->window].lock();
        const auto window = target ? target->window() : nullptr;
        if (!window)
            continue;
        if (leaf->visible && window->isHidden())
            window->setHidden(false);
        const auto& box = leaf->content;
        const CBox place{box.x, box.y, std::max(box.w, 1.0), std::max(box.h, 1.0)};
        target->setPositionGlobal(::Layout::STargetBox{.logicalBox = place, .visualBox = place});
        if (!leaf->visible && !window->isHidden())
            behind.push_back(window);
    }
    decorate();
    for (const auto& window : behind) {
        // Hiding a window drops its focus, so give that to the tab in front first.
        if (window == focused) {
            for (auto* node = m_tree.find(idOf(window)); node; node = node->parent) {
                if (node->visible && !node->leaf()) {
                    if (const auto front = windowOf(node->activeLeaf()->window))
                        Desktop::focusState()->fullWindowFocus(front, Desktop::FOCUS_REASON_DESKTOP_STATE_CHANGE);
                    break;
                }
            }
        }
        window->setHidden(true);
    }
    m_applying = false;
    damage();
}

// Each strip of titles belongs to the window in front, because Hyprland draws it with a window.
void Tiles::decorate() {
    std::unordered_map<uint64_t, std::vector<Title>> strips;
    const auto visit = [&](auto& self, Node* node) -> void {
        if (!node->visible)
            return;
        for (const auto& child : node->children) {
            if (child->title.w > 0) {
                auto* owner = grouped(node->layout) ? node->activeLeaf() : child->activeLeaf();
                auto* active = child->activeLeaf();
                Title title{.box = child->title, .window = active->window, .group = !child->leaf()};
                title.front = node->active() == child.get();
                title.selected = m_tree.selected() && m_tree.selected()->contains(child.get());
                strips[owner->window].push_back(title);
            }
            self(self, child.get());
        }
    };
    visit(visit, m_tree.root());
    for (const auto& [id, _] : m_targets) {
        const auto window = windowOf(id);
        if (!window)
            continue;
        const auto strip = strips.find(id);
        Titles::set(window, strip == strips.end() ? std::vector<Title>{} : std::move(strip->second));
    }
}

void Tiles::focused(uint64_t id) {
    auto* leaf = m_tree.find(id);
    if (!leaf)
        return;
    const auto* selection = m_tree.selected();
    m_tree.focus(id);
    if (!leaf->visible)
        apply();
    else if (selection != m_tree.selected())
        selectionChanged();
    else {
        decorate();
        damage();
    }
}

void Tiles::selectionChanged() {
    decorate();
    if (const auto shown = workspace(); shown && shown->m_monitor)
        g_pHyprRenderer->damageMonitor(shown->m_monitor.lock());
}

void Tiles::damage() {
    const auto shown = workspace();
    if (!shown || !shown->isVisible())
        return;
    for (const auto& [id, _] : m_targets) {
        if (const auto window = windowOf(id); window && !window->isHidden())
            Titles::damage(window);
    }
}

void bring(const PHLWINDOW& window, Desktop::eFocusReason reason) {
    if (auto* tiles = Tiles::of(window)) {
        tiles->tree().focus(idOf(window));
        tiles->apply();
    }
    Desktop::focusState()->fullWindowFocus(window, reason);
}

}    // namespace atowm
