#include "commands.hpp"

#include <map>
#include <unordered_set>

#include <hyprland/src/config/shared/actions/ConfigActions.hpp>
#include <hyprland/src/helpers/MiscFunctions.hpp>
#include <hyprland/src/layout/space/Space.hpp>
#include <hyprland/src/render/OpenGL.hpp>

#include "awake.hpp"
#include "input.hpp"
#include "launch.hpp"
#include "tiles.hpp"

namespace atowm {

namespace {

namespace Actions = Config::Actions;

// Of a split, for each press of a resize shortcut.
constexpr double STEP = 0.03;

Reply done(const Actions::ActionResult& result) {
    return result ? Reply(OK) : fail(result.error().message);
}

Math::eDirection toHyprland(Direction direction) {
    switch (direction) {
        case Direction::Left: return Math::DIRECTION_LEFT;
        case Direction::Right: return Math::DIRECTION_RIGHT;
        case Direction::Up: return Math::DIRECTION_UP;
        default: return Math::DIRECTION_DOWN;
    }
}

PHLWORKSPACE currentWorkspace() {
    const auto monitor = Desktop::focusState()->monitor();
    return monitor ? monitor->m_activeWorkspace : nullptr;
}

PHLWINDOW activeWindow(Node* node) {
    auto* leaf = node ? node->activeLeaf() : nullptr;
    return leaf ? windowOf(leaf->window) : nullptr;
}

std::vector<uint64_t> windowsIn(Node* node) {
    std::vector<uint64_t> found;
    for (const auto* leaf : node->leaves())
        found.push_back(leaf->window);
    return found;
}

Reply focusTowards(Direction direction) {
    const auto window = Desktop::focusState()->window();
    const auto workspace = currentWorkspace();
    if (window && window->m_isFloating && !window->isFullscreen())
        return done(Actions::moveFocus(toHyprland(direction)));
    auto* tiles = Tiles::of(workspace);
    auto* from = tiles ? tiles->tree().target() : nullptr;
    const auto next = from && !workspace->m_hasFullscreenWindow ? tiles->tree().neighbour(from, direction) : Tree::Neighbour{};
    if (next.window) {
        bring(activeWindow(next.window), Desktop::FOCUS_REASON_KEYBIND);
        return OK;
    }
    if (const auto monitor = g_pCompositor->getMonitorInDirection(toHyprland(direction)))
        return done(Actions::focusMonitor(monitor));
    if (next.wrapped)
        bring(activeWindow(next.wrapped), Desktop::FOCUS_REASON_KEYBIND);
    return OK;
}

// Windows keep their splits and tabs when they move to another workspace together.
void moveTo(Tiles& tiles, Node* node, const PHLWORKSPACE& workspace) {
    const auto shape = Tree::shape(*node);
    const auto windows = windowsIn(node);
    for (const auto id : windows) {
        if (const auto window = windowOf(id))
            window->layoutTarget()->assignToSpace(workspace->m_space);
    }
    auto* there = Tiles::of(workspace);
    if (there && windows.size() > 1) {
        there->tree().adopt(shape);
        there->apply();
    }
    tiles.apply();
}

Reply moveTowards(const PHLWINDOW& window, Direction direction, bool selection) {
    if (!window)
        return OK;
    if (window->m_isFloating) {
        const std::map<Direction, Vector2D> steps = {{Direction::Left, {-10, 0}}, {Direction::Right, {10, 0}}, {Direction::Up, {0, -10}}, {Direction::Down, {0, 10}}};
        return done(Actions::move(steps.at(direction), true, window));
    }
    auto* tiles = Tiles::of(window);
    if (!tiles)
        return fail("This window has no place in the layout");
    auto& tree = tiles->tree();
    auto* node = selection && tree.selected() ? tree.selected() : tree.find(idOf(window));
    if (!window->isFullscreen() && node->parent && tree.move(node, direction)) {
        tiles->apply();
        return OK;
    }
    const auto from = window->m_monitor.lock();
    const auto monitor = from ? g_pCompositor->getMonitorInDirection(from, toHyprland(direction)) : nullptr;
    if (!monitor || !monitor->m_activeWorkspace || window->isFullscreen())
        return OK;
    const bool focused = window == Desktop::focusState()->window();
    moveTo(*tiles, node, monitor->m_activeWorkspace);
    if (focused)
        bring(window, Desktop::FOCUS_REASON_KEYBIND);
    return OK;
}

Reply arrange(const PHLWINDOW& window, const Words& words, bool selection) {
    auto* tiles = Tiles::of(window);
    if (!tiles)
        return fail("This window is not tiled");
    auto& tree = tiles->tree();
    auto* node = selection && tree.selected() ? tree.selected() : tree.find(idOf(window));
    // A layout applies to the container around the window, a split only to the window itself.
    auto* container = node->parent ? node->parent : node;
    if (words == Words{"split", "h"})
        tree.wrap(node, Layout::Row);
    else if (words == Words{"split", "v"})
        tree.wrap(node, Layout::Column);
    else if (words == Words{"layout", "tabbed"})
        tree.arrangeAs(container, Layout::Tabs);
    else if (words == Words{"layout", "stacking"})
        tree.arrangeAs(container, Layout::Stack);
    else if (words == Words{"layout", "toggle", "split"})
        tree.toggleSplit(container);
    else
        return fail("Unknown layout");
    tiles->apply();
    return OK;
}

Reply grow(const Words& words) {
    const auto window = Desktop::focusState()->window();
    if (words.size() != 3 || !window || window->isFullscreen())
        return OK;
    const bool horizontal = words[2] == "width";
    const auto amount = words[1] == "grow" ? STEP : -STEP;
    if (window->m_isFloating) {
        const auto size = window->m_monitor ? window->m_monitor->m_size : Vector2D{};
        return done(Actions::resize(horizontal ? Vector2D{size.x * amount, 0.0} : Vector2D{0.0, size.y * amount}, true, window));
    }
    if (auto* tiles = Tiles::of(window)) {
        tiles->tree().grow(tiles->tree().target(), horizontal, amount, SMALLEST);
        tiles->apply();
    }
    return OK;
}

Reply stepTab(int step) {
    auto* tiles = Tiles::of(currentWorkspace());
    for (auto* node = tiles ? tiles->tree().target() : nullptr; node && node->parent; node = node->parent) {
        const auto& tabs = node->parent->children;
        if (!grouped(node->parent->layout) || tabs.size() < 2)
            continue;
        const auto index = (node->index() + tabs.size() + step) % tabs.size();
        bring(activeWindow(tabs[index].get()), Desktop::FOCUS_REASON_KEYBIND);
        break;
    }
    return OK;
}

Reply closeSelection() {
    const auto window = Desktop::focusState()->window();
    auto* tiles = Tiles::of(window);
    const auto ids = tiles && tiles->tree().selected() ? windowsIn(tiles->tree().selected()) :
        window                                         ? std::vector{idOf(window)} :
                                                         std::vector<uint64_t>{};
    for (const auto id : ids) {
        if (const auto open = windowOf(id))
            open->sendClose();
    }
    return OK;
}

// Edits that must not disturb someone else. The texts reach agents through `atowm`.

Reply swapWith(const PHLWINDOW& window, const PHLWINDOW& other) {
    if (!tiled(window) || !tiled(other) || window == other || window->m_workspace != other->m_workspace)
        return fail("Expected two tiled windows in this workspace");
    auto* tiles = Tiles::of(window);
    auto& tree = tiles->tree();
    auto *a = tree.find(idOf(window)), *b = tree.find(idOf(other));
    if (a->parent != b->parent && window->m_workspace->isVisible())
        return fail("Cannot exchange groups in a focused workspace");
    tree.swap(a, b);
    tiles->apply();
    return OK;
}

Reply placeBeside(const PHLWINDOW& window, const std::string& where, const PHLWINDOW& anchor) {
    const auto to = side(where);
    if (!to)
        return fail("Invalid placement");
    if (!tiled(window) || !tiled(anchor) || window == anchor || window->m_workspace != anchor->m_workspace)
        return fail("Expected two tiled windows in this workspace");
    if (window->m_workspace->isVisible())
        return fail("Cannot regroup windows in a focused workspace");
    auto* tiles = Tiles::of(window);
    tiles->tree().place(tiles->tree().find(idOf(window)), *to, tiles->tree().find(idOf(anchor)));
    tiles->apply();
    return OK;
}

Reply resizeTo(const PHLWINDOW& window, const std::string& text) {
    const auto percent = number<int>(text);
    if (!percent || *percent < 1 || *percent > 99)
        return fail("Expected a percentage from 1 to 99");
    if (!tiled(window))
        return fail("Expected a window directly in a split");
    auto* tiles = Tiles::of(window);
    switch (tiles->tree().resize(tiles->tree().find(idOf(window)), *percent, SMALLEST)) {
        case Tree::Resize::NotInSplit: return fail("Expected a window directly in a split");
        case Tree::Resize::TooSmall: return fail("Split would be too small");
        case Tree::Resize::Done: break;
    }
    tiles->apply();
    return OK;
}

Reply closeWindow(const std::string& workspace, const Words& words) {
    const auto window = windowIn(workspace, words[0]);
    if (!window)
        return fail(window.error());
    if (locked() || !isWayland(*window))
        return fail("Need an unlocked session and a mapped Wayland window");
    if (words.size() == 3 && words[1] == "request") {
        markClosing(idOf(*window), words[2]);
        (*window)->sendClose();
        return OK;
    }
    if (words.size() != 2 || words[1] != "force")
        return fail("Expected request ID or force");
    // This disconnects the whole application, so check every window of it in the same turn.
    auto* client = clientOf(*window);
    const auto pid = (*window)->getPID();
    for (const auto& other : g_pCompositor->m_windows) {
        if (other->m_isMapped && other->m_workspace && wholeName(other->m_workspace->m_name) != workspace &&
            (clientOf(other) == client || other->getPID() == pid))
            return fail("Application has windows outside this workspace");
    }
    wl_client_destroy(client);
    return OK;
}

// Scripts read this from `atowm windows`, so its shape has to stay.
class Json {
  public:
    static std::string tree(const std::string& name) {
        const auto workspace = partNamed(name);
        auto* tiles = Tiles::of(workspace);
        Json json;
        std::string nodes, floating, recent;
        int id = 0;
        auto layout = Layout::Row;
        CBox area;
        if (workspace) {
            area = workspace->m_space->workArea();
            json.m_covered = workspace->m_hasFullscreenWindow;
            json.m_shown = workspace->isVisible();
        }
        if (tiles) {
            auto* root = tiles->tree().root();
            id = root->id;
            layout = root->layout;
            nodes = json.children(*root, {area.x, area.y, area.w, area.h});
            recent = order(*root);
        }
        for (const auto& window : g_pCompositor->m_windows) {
            if (window->m_isMapped && window->m_isFloating && window->m_workspace && window->m_workspace == workspace)
                floating += (floating.empty() ? "" : ",") + json.window(window, "floating_con", boxOf(window), {}, true);
        }
        return std::format(R"({{"id":{},"type":"workspace","name":"{}","layout":"{}","rect":{},"focused":false,"visible":{},"nodes":[{}],"floating_nodes":[{}],"focus":[{}]}})",
            id, escapeJSONStrings(name), name_of(layout), rect({area.x, area.y, area.w, area.h}), json.m_shown, nodes, floating, recent);
    }

  private:
    bool m_covered = false, m_shown = false;

    static const char* name_of(Layout layout) {
        switch (layout) {
            case Layout::Row: return "splith";
            case Layout::Column: return "splitv";
            case Layout::Tabs: return "tabbed";
            default: return "stacked";
        }
    }

    static std::string rect(const Box& box) {
        return std::format(R"({{"x":{},"y":{},"width":{},"height":{}}})", std::lround(box.x), std::lround(box.y), std::lround(box.w), std::lround(box.h));
    }

    static Box boxOf(const PHLWINDOW& window) {
        const auto at = window->m_realPosition->goal(), size = window->m_realSize->goal();
        return {at.x, at.y, size.x, size.y};
    }

    static uint64_t idOfNode(const Node& node) { return node.leaf() ? node.window : node.id; }

    static std::string order(const Node& node) {
        std::vector<const Node*> children;
        for (const auto& child : node.children)
            children.push_back(child.get());
        std::ranges::stable_sort(children, [](auto* a, auto* b) { return a->recent() > b->recent(); });
        std::string text;
        for (const auto* child : children)
            text += (text.empty() ? "" : ",") + std::to_string(idOfNode(*child));
        return text;
    }

    // Relative to the parent, without the part that shows the window.
    static Box title(const Node& node, const Box& parent) {
        return node.title.w > 0 ? Box{node.title.x - parent.x, node.title.y - parent.y, node.title.w, node.title.h} : Box{};
    }

    std::string children(const Node& node, const Box& box) {
        std::string text;
        for (const auto& child : node.children) {
            // A window that is closing can be gone before its place is.
            if (!child->leaf() || windowOf(child->window))
                text += (text.empty() ? "" : ",") + this->node(*child, box);
        }
        return text;
    }

    std::string node(const Node& node, const Box& parent) {
        if (node.leaf()) {
            const auto open = windowOf(node.window);
            return window(open, "con", boxOf(open), title(node, parent), node.visible);
        }
        return std::format(R"({{"id":{},"type":"con","name":null,"layout":"{}","percent":{},"rect":{},"deco_rect":{},"focused":false,"visible":{},"nodes":[{}],"floating_nodes":[],"focus":[{}]}})",
            node.id, name_of(node.layout), node.share, rect(node.content), rect(title(node, parent)), node.visible && m_shown && !m_covered, children(node, node.content), order(node));
    }

    std::string window(const PHLWINDOW& window, const char* type, const Box& box, const Box& deco, bool front) {
        const auto id = idOf(window);
        const auto request = closing(id);
        const bool shown = m_shown && front && !window->isHidden() && (!m_covered || window->isFullscreen() || window->m_isFloating);
        return std::format(R"({{"id":{},"type":"{}","name":"{}","app_id":"{}","pid":{},"layout":"none","rect":{},"window_rect":{},"deco_rect":{},"focused":{},"urgent":{},"visible":{},"fullscreen_mode":{},"foreign_toplevel_identifier":"{:x}","atowm_close_id":{},"nodes":[],"floating_nodes":[],"focus":[]}})",
            id, type, escapeJSONStrings(window->m_title), escapeJSONStrings(window->m_class), window->getPID(), rect(box),
            rect({0, 0, box.w, box.h}), rect(deco), window == Desktop::focusState()->window(), window->m_isUrgent, shown,
            window->isFullscreen() ? 1 : 0, id, request.empty() ? "null" : request);
    }
};

PHLWORKSPACE makeOn(const PHLMONITOR& monitor, const std::string& name) {
    if (const auto found = g_pCompositor->getWorkspaceByName(name)) {
        g_pCompositor->moveWorkspaceToMonitor(found, monitor, true);
        return found;
    }
    const auto fresh = getWorkspaceIDNameFromString("name:" + name);
    return fresh.id == WORKSPACE_INVALID ? nullptr : g_pCompositor->createNewWorkspace(fresh.id, monitor->m_id, fresh.name, false);
}

// Show one workspace on every monitor, in a single frame and without touching the pointer. The first
// monitor has the workspace itself. Windows from a monitor that has gone return to it.
Reply spread(const std::string& name, const std::string& first) {
    if (name.contains('@'))
        return fail("Expected a whole workspace");
    std::map<std::string, PHLMONITOR> parts;
    for (const auto& monitor : g_pCompositor->m_monitors) {
        if (monitor->m_enabled && !monitor->isMirror())
            parts[monitor->m_name == first ? name : name + "@" + monitor->m_name] = monitor;
    }
    if (!parts.contains(name))
        return fail("Unknown monitor " + first);
    const auto focused = Desktop::focusState()->monitor();
    std::map<std::string, PHLWORKSPACE> workspaces;
    for (const auto& [part, monitor] : parts) {
        if (!(workspaces[part] = makeOn(monitor, part)))
            return fail("Cannot create a workspace");
    }
    for (const auto& [part, monitor] : parts)
        monitor->changeWorkspace(workspaces[part], false, true, monitor != focused);

    const auto whole = workspaces[name];
    std::vector<PHLWORKSPACE> stranded;
    for (const auto& other : g_pCompositor->getWorkspacesCopy()) {
        if (other->m_name != name && wholeName(other->m_name) == name && !parts.contains(other->m_name))
            stranded.push_back(other);
    }
    for (const auto& other : stranded) {
        if (auto* tiles = Tiles::of(other); tiles && !tiles->tree().empty())
            moveTo(*tiles, tiles->tree().root(), whole);
        for (const auto& window : std::vector(g_pCompositor->m_windows)) {
            if (window->m_isMapped && window->m_workspace == other)
                g_pCompositor->moveWindowToWorkspaceSafe(window, whole);
        }
    }
    return OK;
}

Reply onWindow(const std::string& workspace, const Words& words) {
    const auto window = windowIn(workspace, words[0]);
    if (!window)
        return fail(window.error());
    const Words action(words.begin() + 1, words.end());
    if (action == Words{"focus"}) {
        bring(*window, Desktop::FOCUS_REASON_DISPATCH_FOCUSWINDOW);
        return OK;
    }
    if (action == Words{"kill"}) {
        (*window)->sendClose();
        return OK;
    }
    if (action == Words{"wake"})
        return wake(*window) ? "waking" : OK;
    if (action == Words{"front"}) {
        // Bring a tab forward without focus, unless somebody could be using the tab in front.
        if ((*window)->m_workspace->isVisible())
            return fail("This workspace is on screen");
        if (auto* tiles = Tiles::of(*window))
            tiles->focused(idOf(*window));
        return OK;
    }
    if (action == Words{"fullscreen", "toggle"})
        return done(Actions::fullscreenWindow(FSMODE_FULLSCREEN, *window));
    if (action == Words{"floating", "toggle"})
        return done(Actions::floatWindow(Actions::TOGGLE_ACTION_TOGGLE, *window));
    if (action.size() == 2 && action[0] == "move") {
        const auto to = direction(action[1]);
        return to ? moveTowards(*window, *to, false) : fail("Unknown direction");
    }
    return arrange(*window, action, false);
}

Reply edit(const std::string& workspace, const Words& words) {
    const auto window = windowIn(workspace, words[0]);
    if (!window)
        return fail(window.error());
    if (words.size() == 3 && words[1] == "resize")
        return resizeTo(*window, words[2]);
    const bool swap = words.size() == 3 && words[1] == "swap";
    if (!swap && !(words.size() == 4 && words[1] == "place"))
        return fail("Expected swap, place or resize");
    const auto other = windowIn(workspace, words.back());
    if (!other)
        return fail(other.error());
    return swap ? swapWith(*window, *other) : placeBeside(*window, words[2], *other);
}

}    // namespace

Words split(std::string_view text) {
    Words words;
    while (!text.empty()) {
        const auto start = text.find_first_not_of(' ');
        if (start == std::string_view::npos)
            break;
        text.remove_prefix(start);
        const auto end = std::min(text.find(' '), text.size());
        words.emplace_back(text.substr(0, end));
        text.remove_prefix(end);
    }
    return words;
}

// Only the nested session's Aquamarine has a host window to change.
static Reply hostFullscreen(auto* output) {
    if constexpr (requires { output->toggleFullscreen(); }) {
        output->toggleFullscreen();
        return OK;
    } else
        return fail("There is no host window");
}

Reply shortcut(const Words& words) {
    if (words.empty())
        return fail("Expected a command");
    const auto window = Desktop::focusState()->window();
    const auto to = words.size() == 2 ? direction(words[1]) : std::nullopt;
    if (words[0] == "focus" && to)
        return focusTowards(*to);
    if (words[0] == "move" && to)
        return moveTowards(window, *to, true);
    if (words == Words{"focus", "parent"} || words == Words{"focus", "child"}) {
        if (auto* tiles = Tiles::of(currentWorkspace())) {
            const bool changed = words[1] == "parent" ? tiles->tree().selectParent() : tiles->tree().selectChild();
            if (changed)
                tiles->selectionChanged();
        }
        return OK;
    }
    if (words[0] == "resize")
        return grow(words);
    if (words == Words{"tab", "next"})
        return stepTab(1);
    if (words == Words{"tab", "previous"})
        return stepTab(-1);
    if (words == Words{"kill"})
        return closeSelection();
    if (words == Words{"host", "fullscreen"})
        return hostFullscreen(Desktop::focusState()->monitor()->m_output.get());
    if (words[0] == "layout" || words[0] == "split")
        return window && !window->m_isFloating ? arrange(window, words, true) : Reply(OK);
    return fail("Unknown command " + words[0]);
}

// Hyprland's own check looks at kernel drivers, and Mesa falls back to the CPU without one.
static std::string renderer() {
    Render::GL::g_pHyprOpenGL->makeEGLCurrent();
    const auto* text = reinterpret_cast<const char*>(glGetString(GL_RENDERER));
    const std::string_view name = text ? text : "";
    return name.contains("llvmpipe") || name.contains("softpipe") ? "software" : "hardware";
}

Reply request(const Words& words) {
    const auto rest = [&](size_t from) { return Words(words.begin() + from, words.end()); };
    const auto name = words.empty() ? "" : words[0];
    if (name == "tree" && words.size() == 2)
        return Json::tree(words[1]);
    if (name == "spread" && words.size() == 3)
        return spread(words[1], words[2]);
    if (name == "renderer" && words.size() == 1)
        return renderer();
    if (name == "expect")
        return expect(rest(1));
    if (name == "forget" && words.size() == 2) {
        forget(words[1]);
        return OK;
    }
    if (name == "close-clear" && words.size() == 2) {
        clearClosing(words[1]);
        return OK;
    }
    if (words.size() < 4)
        return fail("Expected a command, a workspace and a window");
    if (name == "window")
        return onWindow(words[1], rest(2));
    if (name == "edit")
        return edit(words[1], rest(2));
    if (name == "close")
        return closeWindow(words[1], rest(2));
    if (name == "reserve")
        return reserve(words[1], rest(2));
    if (name == "input") {
        const auto window = windowIn(words[1], words[2]);
        return window ? input(*window, rest(3)) : fail(window.error());
    }
    return fail("Unknown command " + name);
}

}    // namespace atowm
