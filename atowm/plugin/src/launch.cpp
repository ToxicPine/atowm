// A private display belongs to a launch, not to its first connection. A launcher that forks
// keeps the caller's channel open until its last client leaves.
#include "launch.hpp"

#include <algorithm>
#include <cstring>
#include <list>
#include <unordered_map>

#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <hyprland/src/helpers/MiscFunctions.hpp>
#include <hyprland/src/layout/LayoutManager.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/managers/EventManager.hpp>

#include "tiles.hpp"

namespace atowm {

namespace {

constexpr int DEADLINE = 12'000;    // Milliseconds.

enum class State : uint8_t { Pending, Placed, Rejected };

class Launch;
struct Binding {
    wl_listener destroyed{};    // First, so the listener's address is also the binding's.
    wl_client* client = nullptr;
    Launch* launch = nullptr;
};

void clientDestroyed(wl_listener* listener, void*);

std::optional<sockaddr_un> addressOf(const std::string& name) {
    const auto* runtime = getenv("XDG_RUNTIME_DIR");
    sockaddr_un address{.sun_family = AF_UNIX, .sun_path = {}};
    const auto path = std::string(runtime ? runtime : "") + "/" + name;
    if (!runtime || runtime[0] != '/' || path.size() >= sizeof(address.sun_path))
        return std::nullopt;
    std::memcpy(address.sun_path, path.c_str(), path.size() + 1);
    return address;
}

class Launch {
  public:
    State state = State::Pending;
    uint64_t anchor = 0;
    std::string workspace;
    MONITORID monitor = MONITOR_INVALID;
    Side side = Side::Tab;
    bool fork = false;
    bool waitForTiled = false;
    std::list<Binding> clients;

    explicit Launch(int channel) : m_channel(channel) {}
    Launch(const Launch&) = delete;
    Launch& operator=(const Launch&) = delete;

    ~Launch() {
        stopWatching();
        if (m_incoming)
            wl_event_source_remove(m_incoming);
        if (m_channel >= 0)
            close(m_channel);
        if (m_listener >= 0) {
            close(m_listener);
            unlink(m_address.sun_path);
        }
    }

    bool start(const std::string& name) {
        auto* loop = g_pCompositor->m_wlEventLoop;
        m_io = wl_event_loop_add_fd(loop, m_channel, WL_EVENT_READABLE,
            [](int, uint32_t, void* data) { static_cast<Launch*>(data)->abort("Launch cancelled"); return 0; }, this);
        m_timer = wl_event_loop_add_timer(loop, [](void* data) { static_cast<Launch*>(data)->expire(); return 0; }, this);
        const auto address = addressOf(name);
        if (!m_io || !m_timer || !address)
            return false;
        const int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (listener < 0)
            return false;
        if (bind(listener, reinterpret_cast<const sockaddr*>(&*address), sizeof(*address)) < 0) {
            close(listener);
            return false;
        }
        m_listener = listener;
        m_address = *address;
        if (listen(listener, SOMAXCONN) < 0)
            return false;
        m_incoming = wl_event_loop_add_fd(loop, listener, WL_EVENT_READABLE,
            [](int, uint32_t, void* data) { static_cast<Launch*>(data)->accept(); return 0; }, this);
        return m_incoming && wl_event_source_timer_update(m_timer, DEADLINE) == 0;
    }

    // The window that just mapped came from this launch.
    void placed(const PHLWINDOW& window) {
        pid_t pid = 0;
        wl_client_get_credentials(clientOf(window), &pid, nullptr, nullptr);
        state = State::Placed;
        report(std::format("OK {} {}", idOf(window), pid));
        if (!fork) {
            close(m_channel);
            m_channel = -1;
        }
    }

    // Clients cannot go away while one of them maps a window, so that waits for the next turn.
    void reject() {
        if (state != State::Pending)
            return;
        state = State::Rejected;
        wl_event_source_timer_update(m_timer, 1);
    }

    bool connected() const {
        char byte = 0;
        const auto read = recv(m_channel, &byte, 1, MSG_PEEK | MSG_DONTWAIT);
        return read < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR);
    }

    void abort(std::string_view reason);

  private:
    int m_channel = -1, m_listener = -1;
    sockaddr_un m_address{};
    wl_event_source *m_io = nullptr, *m_timer = nullptr, *m_incoming = nullptr;

    void stopWatching() {
        for (auto** source : {&m_io, &m_timer}) {
            if (*source)
                wl_event_source_remove(*source);
            *source = nullptr;
        }
    }

    void report(const std::string& message) {
        stopWatching();
        while (send(m_channel, message.data(), message.size(), MSG_NOSIGNAL) < 0 && errno == EINTR) {}
    }

    void expire() {
        abort(state == State::Rejected ? "Placement cancelled, invalid anchor or unsupported first window" :
                                         "Timed out waiting for a native window");
    }

    void accept() {
        const int fd = accept4(m_listener, nullptr, nullptr, SOCK_CLOEXEC);
        if (fd < 0)
            return;
        auto* client = state == State::Rejected ? nullptr : wl_client_create(g_pCompositor->m_wlDisplay, fd);
        if (!client) {
            close(fd);
            return;
        }
        auto& binding = clients.emplace_back(Binding{.client = client, .launch = this});
        binding.destroyed.notify = clientDestroyed;
        wl_client_add_destroy_listener(client, &binding.destroyed);
    }
};

std::list<std::unique_ptr<Launch>> g_launches;

struct Expected {
    std::string id, token, workspace;
    std::optional<Place> place;
};
std::vector<Expected> g_expected;
std::unordered_map<uint64_t, Place> g_places;
std::unordered_map<uint64_t, std::string> g_closing;

void finish(Launch* launch) {
    std::erase_if(g_launches, [&](const auto& other) { return other.get() == launch; });
}

void clientDestroyed(wl_listener* listener, void*) {
    auto* binding = reinterpret_cast<Binding*>(listener);
    auto* launch = binding->launch;
    wl_list_remove(&listener->link);
    launch->clients.remove_if([&](const auto& other) { return &other == binding; });
    // Before its window opens, an application may connect only to look around.
    if (launch->state == State::Placed && launch->clients.empty())
        finish(launch);
}

void Launch::abort(std::string_view reason) {
    state = State::Rejected;
    while (!clients.empty())
        wl_client_destroy(clients.front().client);
    report("ERROR " + std::string(reason));
    finish(this);
}

Launch* launchOf(wl_client* client) {
    auto* listener = client ? wl_client_get_destroy_listener(client, clientDestroyed) : nullptr;
    return listener ? reinterpret_cast<Binding*>(listener)->launch : nullptr;
}

PHLWORKSPACE workspaceNamed(const std::string& name) {
    if (const auto found = g_pCompositor->getWorkspaceByName(name))
        return found;
    const auto monitor = Desktop::focusState()->monitor();
    const auto fresh = getWorkspaceIDNameFromString("name:" + name);
    if (!monitor || fresh.id == WORKSPACE_INVALID)
        return nullptr;
    return g_pCompositor->createNewWorkspace(fresh.id, monitor->m_id, fresh.name, false);
}

void send(const PHLWINDOW& window, const PHLWORKSPACE& workspace, bool focus) {
    window->m_workspace = workspace;
    window->m_monitor = workspace->m_monitor;
    if (!focus)
        window->m_noInitialFocus = true;
}

void openForLaunch(const PHLWINDOW& window, Launch& launch) {
    const auto workspace = g_pCompositor->getWorkspaceByName(launch.workspace);
    if (!workspace || !workspace->m_monitor) {
        window->m_noInitialFocus = true;
        return launch.reject();
    }
    send(window, workspace, false);
    if (launch.state == State::Placed)
        return;
    if (launch.state == State::Rejected || !launch.connected() || workspace->monitorID() != launch.monitor ||
        !tiled(windowOf(launch.anchor)) || (window->m_isFloating && !launch.waitForTiled))
        return launch.reject();
    // A dialog during startup may open here, but it is not the window that the caller waits for.
    if (!window->m_isFloating)
        g_places[idOf(window)] = {launch.anchor, launch.side};
}

}    // namespace

bool tiled(const PHLWINDOW& window) {
    if (!window || locked() || !Tiles::of(window) || window->isFullscreen() || window->m_pinned || window->m_isX11)
        return false;
    const auto monitor = window->m_monitor.lock();
    // A drag owns the layout until the button goes up.
    return monitor && monitor->m_enabled && !window->m_workspace->m_hasFullscreenWindow &&
        !g_layoutManager->dragController()->target();
}

Reply reserve(const std::string& workspace, const Words& words) {
    static const std::unordered_map<std::string, Side> modes = {
        {"horizontal", Side::Right}, {"vertical", Side::Below}, {"tab", Side::Tab}};
    if (words.size() != 5 || (words[3] != "direct" && words[3] != "fork") || (words[4] != "strict" && words[4] != "wait"))
        return fail("Invalid launch policy");
    const auto mode = modes.find(words[1]);
    if (mode == modes.end())
        return fail("Invalid placement");
    const auto& name = words[2];
    if (name.size() != 38 || !name.starts_with("atowm-") || name.find_first_not_of("0123456789abcdef", 6) != std::string::npos)
        return fail("Invalid launch socket name");
    const auto anchor = windowIn(workspace, words[0]);
    if (!anchor)
        return fail(anchor.error());
    if (!tiled(*anchor))
        return fail("Need a tiled anchor and an unlocked session");
    const auto id = idOf(*anchor);
    if (std::ranges::any_of(g_launches, [&](const auto& other) { return other->state == State::Pending && other->anchor == id; }))
        return fail("Anchor already has a pending launch");

    // Connect before the acknowledgement, so nothing starts without a working channel.
    const auto address = addressOf(name + ".ctl");
    if (!address)
        return fail("Invalid runtime directory");
    const int channel = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (channel < 0 || connect(channel, reinterpret_cast<const sockaddr*>(&*address), sizeof(*address)) < 0) {
        if (channel >= 0)
            close(channel);
        return fail("Cannot connect to placement broker");
    }
    auto launch = std::make_unique<Launch>(channel);
    launch->anchor = id;
    launch->workspace = workspace;
    launch->monitor = (*anchor)->m_workspace->monitorID();
    launch->side = mode->second;
    launch->fork = words[3] == "fork";
    launch->waitForTiled = words[4] == "wait";
    if (!launch->start(name))
        return fail("Cannot monitor placement");
    g_launches.push_back(std::move(launch));
    return OK;
}

Reply expect(const Words& words) {
    if (words.size() != 5)
        return fail("Expected ID TOKEN WORKSPACE SIDE ANCHOR");
    Expected next{.id = words[0], .token = words[1], .workspace = words[2], .place = std::nullopt};
    if (const auto to = side(words[3])) {
        const auto anchor = number<uint64_t>(words[4]);
        if (!anchor)
            return fail("Invalid anchor");
        next.place = Place{*anchor, *to};
    }
    g_expected.push_back(std::move(next));
    return OK;
}

void forget(const std::string& id) {
    std::erase_if(g_expected, [&](const auto& other) { return other.id == id; });
}

void markClosing(uint64_t window, const std::string& request) {
    g_closing[window] = request;
}

void clearClosing(const std::string& request) {
    std::erase_if(g_closing, [&](const auto& item) { return item.second == request; });
}

std::string closing(uint64_t window) {
    const auto found = g_closing.find(window);
    return found == g_closing.end() ? "" : found->second;
}

void windowOpening(const PHLWINDOW& window) {
    if (auto* launch = isWayland(window) ? launchOf(clientOf(window)) : nullptr)
        return openForLaunch(window, *launch);
    const auto parent = window->parent();
    if (parent && parent != window && parent->m_workspace && !closing(idOf(parent)).empty())
        return send(window, parent->m_workspace, parent->m_workspace->isVisible());
    if (g_expected.empty())
        return;
    const auto environment = window->getEnv();
    const auto token = environment.find("ATOWM_TOKEN");
    if (token == environment.end())
        return;
    const auto found = std::ranges::find_if(g_expected, [&](const auto& other) { return other.token == token->second; });
    if (found == g_expected.end())
        return;
    if (const auto workspace = workspaceNamed(found->workspace)) {
        send(window, workspace, workspace->isVisible());
        if (found->place && !window->m_isFloating)
            g_places[idOf(window)] = *found->place;
    }
    g_pEventManager->postEvent(SHyprIPCEvent{.event = "custom", .data = std::format("atowm-opened {} {}", found->id, idOf(window))});
    g_expected.erase(found);
}

void windowOpened(const PHLWINDOW& window) {
    g_places.erase(idOf(window));
    auto* launch = isWayland(window) ? launchOf(clientOf(window)) : nullptr;
    if (launch && launch->state == State::Pending && !window->m_isFloating)
        launch->placed(window);
}

void windowClosed(const PHLWINDOW& window) {
    g_places.erase(idOf(window));
    g_closing.erase(idOf(window));
}

std::optional<Place> placementOf(const PHLWINDOW& window) {
    const auto found = g_places.find(idOf(window));
    return found == g_places.end() ? std::nullopt : std::optional(found->second);
}

void cancelLaunches() {
    while (!g_launches.empty())
        g_launches.front()->abort("Compositor shutting down");
}

}    // namespace atowm
