#include "tree.hpp"

#include <algorithm>
#include <cmath>
#include <functional>

namespace atowm {

namespace {

bool parallel(Layout layout, Direction direction) {
    const bool sideways = direction == Direction::Left || direction == Direction::Right;
    return sideways == (layout == Layout::Row || layout == Layout::Tabs);
}

bool backwards(Direction direction) {
    return direction == Direction::Left || direction == Direction::Up;
}

double extent(const Node& node, bool horizontal) {
    return horizontal ? node.box.w : node.box.h;
}

}    // namespace

bool grouped(Layout layout) {
    return layout == Layout::Tabs || layout == Layout::Stack;
}

std::optional<Direction> direction(std::string_view name) {
    if (name == "left") return Direction::Left;
    if (name == "right") return Direction::Right;
    if (name == "up") return Direction::Up;
    if (name == "down") return Direction::Down;
    return std::nullopt;
}

std::optional<Side> side(std::string_view name) {
    if (name == "left") return Side::Left;
    if (name == "right") return Side::Right;
    if (name == "above") return Side::Above;
    if (name == "below") return Side::Below;
    if (name == "tab") return Side::Tab;
    return std::nullopt;
}

size_t Node::index() const {
    const auto& siblings = parent->children;
    return std::ranges::find(siblings, this, &std::unique_ptr<Node>::get) - siblings.begin();
}

uint64_t Node::recent() const {
    uint64_t latest = stamp;
    for (const auto& child : children)
        latest = std::max(latest, child->recent());
    return latest;
}

Node* Node::active() const {
    const auto latest = std::ranges::max_element(children, {}, [](const auto& child) { return child->recent(); });
    return latest == children.end() ? nullptr : latest->get();
}

Node* Node::activeLeaf() {
    Node* node = this;
    while (node && !node->leaf())
        node = node->active();
    return node;
}

bool Node::contains(const Node* other) const {
    while (other && other != this)
        other = other->parent;
    return other == this;
}

Tree::Tree(Layout orientation) {
    m_root = create();
    m_root->layout = m_root->split = orientation;
}

std::unique_ptr<Node> Tree::create() {
    auto node = std::make_unique<Node>();
    node->id = ++m_ids;
    return node;
}

Node* Tree::find(uint64_t window) {
    for (Node* leaf : leaves())
        if (leaf->window == window)
            return leaf;
    return nullptr;
}

std::vector<Node*> Tree::leaves() {
    std::vector<Node*> found;
    const std::function<void(Node&)> walk = [&](Node& node) {
        if (node.leaf())
            found.push_back(&node);
        for (const auto& child : node.children)
            walk(*child);
    };
    walk(*m_root);
    return found;
}

Node* Tree::target() {
    return m_selected ? m_selected : m_root->activeLeaf();
}

std::unique_ptr<Node> Tree::detach(Node* node) {
    auto& siblings = node->parent->children;
    const auto at = siblings.begin() + node->index();
    auto owned = std::move(*at);
    siblings.erase(at);
    owned->parent = nullptr;
    return owned;
}

Node* Tree::attach(Node* parent, size_t index, std::unique_ptr<Node> node) {
    node->parent = parent;
    return parent->children.insert(parent->children.begin() + index, std::move(node))->get();
}

// Drop containers that no longer group anything. A tab group keeps its strip with one tab.
void Tree::tidy(Node* container) {
    while (container && container != m_root.get()) {
        Node* const parent = container->parent;
        const bool pointless = container->children.size() == 1 && !grouped(container->layout);
        if (!container->children.empty() && !pointless)
            return;
        const size_t index = container->index();
        const auto old = detach(container);
        if (m_selected == old.get())
            m_selected = nullptr;
        if (pointless) {
            auto child = detach(old->children.front().get());
            child->share = old->share;
            attach(parent, index, std::move(child));
        }
        container = parent;
    }
    // One split that fills the workspace is the workspace's own split.
    if (m_root->children.size() == 1 && !grouped(m_root->layout) && !m_root->children.front()->leaf()) {
        const auto old = detach(m_root->children.front().get());
        if (m_selected == old.get())
            m_selected = m_root.get();
        m_root->layout = old->layout;
        m_root->split = old->split;
        while (!old->children.empty())
            attach(m_root.get(), m_root->children.size(), detach(old->children.front().get()));
    }
    if (m_root->children.empty()) {
        m_selected = nullptr;
        m_root->layout = m_root->split;
    }
}

void Tree::insert(uint64_t window) {
    auto node = create();
    node->window = window;
    Node* const near = target();
    if (!near || near == m_root.get())
        attach(m_root.get(), m_root->children.size(), std::move(node));
    else
        attach(near->parent, near->index() + 1, std::move(node));
}

void Tree::insert(uint64_t window, Node* anchor, Side side) {
    auto node = create();
    node->window = window;
    const Layout layout = side == Side::Tab                       ? Layout::Tabs :
        side == Side::Left || side == Side::Right ? Layout::Row :
                                                    Layout::Column;
    if (anchor->parent->layout != layout)
        wrap(anchor, layout);
    const bool after = side != Side::Left && side != Side::Above;
    attach(anchor->parent, anchor->index() + after, std::move(node));
}

uint64_t Tree::remove(uint64_t window) {
    Node* const node = find(window);
    if (!node)
        return 0;
    Node* const parent = node->parent;
    if (m_selected == node)
        m_selected = nullptr;
    detach(node);
    Node* close = parent;
    while (close->children.empty() && close->parent)
        close = close->parent;
    Node* const next = close->activeLeaf();
    tidy(parent);
    return next ? next->window : 0;
}

void Tree::replace(uint64_t window, uint64_t other) {
    if (Node* const node = find(window))
        node->window = other;
}

void Tree::focus(uint64_t window) {
    Node* const node = find(window);
    if (!node)
        return;
    if (node != m_root->activeLeaf() || !m_selected || !m_selected->contains(node))
        m_selected = nullptr;
    node->stamp = ++m_clock;
}

bool Tree::selectParent() {
    Node* const node = target();
    if (!node || !node->parent)
        return false;
    m_selected = node->parent;
    return true;
}

bool Tree::selectChild() {
    if (!m_selected)
        return false;
    Node* const child = m_selected->active();
    m_selected = child && !child->leaf() ? child : nullptr;
    return true;
}

void Tree::wrap(Node* node, Layout layout) {
    Node* const parent = node->parent;
    if (!parent)
        return arrangeAs(node, layout);
    if (parent->children.size() == 1 && !grouped(parent->layout))
        return arrangeAs(parent, layout);
    auto container = create();
    container->layout = layout;
    container->split = grouped(layout) ? Layout::Row : layout;
    container->share = node->share;
    const size_t index = node->index();
    auto owned = detach(node);
    owned->share = 0;
    attach(container.get(), 0, std::move(owned));
    attach(parent, index, std::move(container));
}

void Tree::arrangeAs(Node* node, Layout layout) {
    if (node->leaf())
        node = node->parent;
    node->layout = layout;
    if (!grouped(layout))
        node->split = layout;
}

void Tree::toggleSplit(Node* node) {
    if (node->leaf())
        node = node->parent;
    if (grouped(node->layout))
        node->layout = node->split;
    else
        node->layout = node->split = node->layout == Layout::Row ? Layout::Column : Layout::Row;
}

Tree::Neighbour Tree::neighbour(Node* from, Direction direction) {
    Neighbour result;
    const bool back = backwards(direction);
    for (Node* node = from; node->parent; node = node->parent) {
        const auto& siblings = node->parent->children;
        if (!parallel(node->parent->layout, direction) || siblings.size() < 2)
            continue;
        const size_t index = node->index();
        if (back ? index > 0 : index + 1 < siblings.size()) {
            result.window = siblings[back ? index - 1 : index + 1]->activeLeaf();
            return result;
        }
        if (!result.wrapped)
            result.wrapped = (back ? siblings.back() : siblings.front())->activeLeaf();
    }
    return result;
}

void Tree::moveNextTo(Node* node, Node* destination, Direction direction) {
    const bool back = backwards(direction);
    while (!destination->leaf()) {
        if (parallel(destination->layout, direction)) {
            // Enter at the edge that it came from.
            auto owned = detach(node);
            owned->share = 0;
            attach(destination, back ? destination->children.size() : 0, std::move(owned));
            return;
        }
        destination = destination->active();
    }
    if (destination->parent == node->parent) {
        auto& siblings = node->parent->children;
        std::swap(siblings[node->index()], siblings[destination->index()]);
        return;
    }
    auto owned = detach(node);
    owned->share = 0;
    attach(destination->parent, destination->index() + back, std::move(owned));
}

// Split the whole workspace in the other direction, with this node on one side.
void Tree::turn(Node* node, Direction direction) {
    auto owned = detach(node);
    owned->share = 0;
    auto rest = create();
    rest->layout = m_root->layout;
    rest->split = m_root->split;
    while (!m_root->children.empty())
        attach(rest.get(), rest->children.size(), detach(m_root->children.front().get()));
    m_root->layout = m_root->split =
        direction == Direction::Left || direction == Direction::Right ? Layout::Row : Layout::Column;
    Node* const others = attach(m_root.get(), 0, std::move(rest));
    attach(m_root.get(), backwards(direction) ? 0 : 1, std::move(owned));
    tidy(others);
}

bool Tree::move(Node* node, Direction direction) {
    // Something alone in a container moves out of it.
    while (node->parent && node->parent != m_root.get() && node->parent->children.size() == 1)
        node = node->parent;
    if (!node->parent)
        return false;
    Node* const old = node->parent;
    const bool back = backwards(direction);
    for (Node* step = node; step->parent; step = step->parent) {
        Node* const parent = step->parent;
        if (!parallel(parent->layout, direction))
            continue;
        const size_t index = step->index();
        if (back ? index > 0 : index + 1 < parent->children.size()) {
            moveNextTo(node, parent->children[back ? index - 1 : index + 1].get(), direction);
            tidy(old);
            return true;
        }
        if (step != node) {
            // Leave the inner container at the edge.
            auto owned = detach(node);
            owned->share = 0;
            attach(parent, step->index() + !back, std::move(owned));
            tidy(old);
            return true;
        }
    }
    if (old->children.size() > 1 && !parallel(m_root->layout, direction)) {
        turn(node, direction);
        if (old != m_root.get())
            tidy(old);
        return true;
    }
    return false;
}

void Tree::swap(Node* a, Node* b) {
    std::swap(a->window, b->window);
    // Between two groups, each slot keeps its tab selection. In one group, the selection follows.
    if (a->parent == b->parent)
        std::swap(a->stamp, b->stamp);
}

void Tree::place(Node* node, Side side, Node* anchor) {
    const Layout layout = side == Side::Tab                       ? Layout::Tabs :
        side == Side::Left || side == Side::Right ? Layout::Row :
                                                    Layout::Column;
    const bool after = side != Side::Left && side != Side::Above;
    Node* const old = node->parent;
    const bool reorder = old == anchor->parent && old->layout == layout;
    if (reorder && node->index() == anchor->index() + (after ? 1 : -1))
        return;
    auto owned = detach(node);
    if (!reorder)
        owned->share = 0;
    if (anchor->parent->layout != layout)
        wrap(anchor, layout);
    if (!reorder && side == Side::Tab) {
        // Joining a strip must not select the incoming window.
        const uint64_t front = anchor->parent->recent();
        owned->stamp = std::min(owned->stamp, front ? front - 1 : 0);
    }
    attach(anchor->parent, anchor->index() + after, std::move(owned));
    if (old != anchor->parent)
        tidy(old);
}

Tree::Resize Tree::resize(Node* node, double percent, double minimum) {
    Node* const parent = node->parent;
    if (!parent || grouped(parent->layout) || parent->children.size() < 2)
        return Resize::NotInSplit;
    const bool horizontal = parent->layout == Layout::Row;
    double total = 0;
    double rest = 0;
    for (const auto& child : parent->children) {
        total += extent(*child, horizontal);
        rest += child.get() == node ? 0 : child->share;
    }
    if (rest <= 0)
        return Resize::TooSmall;
    const double share = percent / 100;
    const double scale = (1 - share) / rest;
    const auto next = [&](const Node& child) { return &child == node ? share : child.share * scale; };
    for (const auto& child : parent->children)
        if (next(*child) * total < minimum)
            return Resize::TooSmall;
    for (const auto& child : parent->children)
        child->share = next(*child);
    return Resize::Done;
}

void Tree::drag(Node* node, Direction edge, double pixels, double minimum) {
    const bool horizontal = edge == Direction::Left || edge == Direction::Right;
    const bool back = backwards(edge);
    for (; node->parent; node = node->parent) {
        Node* const parent = node->parent;
        const auto& siblings = parent->children;
        const size_t index = node->index();
        if (parent->layout != (horizontal ? Layout::Row : Layout::Column) ||
            (back ? index == 0 : index + 1 == siblings.size()))
            continue;
        Node* const first = siblings[back ? index - 1 : index].get();
        Node* const second = siblings[back ? index : index + 1].get();
        double total = 0;
        double shares = 0;
        for (const auto& child : siblings) {
            total += extent(*child, horizontal);
            shares += child->share;
        }
        const double low = minimum - extent(*first, horizontal);
        const double high = extent(*second, horizontal) - minimum;
        if (total <= 0 || low > high)
            return;
        const double change = std::clamp(pixels, low, high) / total * shares;
        first->share += change;
        second->share -= change;
        return;
    }
}

void Tree::grow(Node* node, bool horizontal, double fraction, double minimum) {
    for (; node->parent; node = node->parent) {
        Node* const parent = node->parent;
        if (parent->layout != (horizontal ? Layout::Row : Layout::Column) || parent->children.size() < 2)
            continue;
        const double pixels = extent(*parent, horizontal) * fraction;
        const size_t index = node->index();
        const bool before = index > 0;
        const bool after = index + 1 < parent->children.size();
        const double each = before && after ? pixels / 2 : pixels;
        // Both edges move by shares of the same arrangement.
        if (before)
            drag(node, horizontal ? Direction::Left : Direction::Up, -each, minimum);
        if (after)
            drag(node, horizontal ? Direction::Right : Direction::Down, each, minimum);
        return;
    }
}

void Tree::arrange(const Box& area, const Metrics& metrics) {
    arrange(*m_root, area, metrics, true);
}

void Tree::arrange(Node& node, const Box& box, const Metrics& metrics, bool visible) {
    node.box = node.content = box;
    node.visible = visible;
    const bool inGroup = node.parent && grouped(node.parent->layout);
    if (!inGroup)
        node.title = {};
    if (node.leaf()) {
        if (metrics.singleTitles && !inGroup) {
            const double bar = std::min(metrics.title, box.h);
            node.title = {box.x, box.y, box.w, bar};
            const double used = std::min(bar + metrics.titleGap, box.h);
            node.content = {box.x, box.y + used, box.w, box.h - used};
        }
        return;
    }
    const auto& children = node.children;
    if (children.empty())
        return;
    const double count = children.size();

    if (grouped(node.layout)) {
        const bool tabs = node.layout == Layout::Tabs;
        const double rows = tabs ? 1 : count;
        const double strip =
            std::min(rows * metrics.title + (rows - 1) * metrics.tabGap + metrics.titleGap, box.h);
        const Box rest = {box.x, box.y + strip, box.w, box.h - strip};
        const double width = tabs ? (box.w - (count - 1) * metrics.tabGap) / count : box.w;
        Node* const front = node.active();
        double offset = 0;
        for (const auto& child : children) {
            // Whole pixels, so neighbouring titles share an exact edge.
            const double start = std::round(offset);
            const double end = std::round(offset + (tabs ? width : metrics.title));
            child->title = tabs ? Box{box.x + start, box.y, end - start, metrics.title} :
                                  Box{box.x, box.y + start, box.w, end - start};
            offset += (tabs ? width : metrics.title) + metrics.tabGap;
            arrange(*child, rest, metrics, visible && child.get() == front);
        }
        return;
    }

    double known = 0;
    double sized = 0;
    for (const auto& child : children) {
        known += child->share;
        sized += child->share > 0;
    }
    double sum = 0;
    for (const auto& child : children) {
        if (child->share <= 0)
            child->share = sized > 0 ? known / sized : 1;
        sum += child->share;
    }
    const bool horizontal = node.layout == Layout::Row;
    const double length = std::max(0.0, (horizontal ? box.w : box.h) - (count - 1) * metrics.gap);
    double offset = 0;
    for (const auto& child : children) {
        child->share /= sum;
        const double start = std::round(offset);
        const double end = std::round(offset + child->share * length);
        arrange(*child,
            horizontal ? Box{box.x + start, box.y, end - start, box.h} : Box{box.x, box.y + start, box.w, end - start},
            metrics, visible);
        offset += child->share * length + metrics.gap;
    }
}

Tree::Shape Tree::shape(const Node& node) {
    Shape shape{node.window, node.layout, node.split, node.share, {}};
    for (const auto& child : node.children)
        shape.children.push_back(Tree::shape(*child));
    return shape;
}

std::unique_ptr<Node> Tree::build(const Shape& shape) {
    std::unique_ptr<Node> node;
    if (shape.window) {
        Node* const leaf = find(shape.window);
        if (!leaf)
            return nullptr;
        node = detach(leaf);
    } else {
        node = create();
        node->layout = shape.layout;
        node->split = shape.split;
        for (const auto& child : shape.children) {
            if (auto built = build(child))
                attach(node.get(), node->children.size(), std::move(built));
        }
        if (node->children.empty())
            return nullptr;
    }
    node->share = shape.share;
    return node;
}

void Tree::adopt(const Shape& shape) {
    auto built = build(shape);
    if (!built)
        return;
    Node* const node = built.get();
    node->share = 0;
    Node* const near = m_root->activeLeaf();
    if (near)
        attach(near->parent, near->index() + 1, std::move(built));
    else
        attach(m_root.get(), 0, std::move(built));
    tidy(node->parent);
    m_selected = nullptr;
}

}    // namespace atowm
