// atowm's window layout for Hyprland: nested splits, tabs and stacks.
#include <hyprland/src/layout/algorithm/TiledAlgorithm.hpp>
#include <hyprland/src/render/Renderer.hpp>

extern "C" {
#include <lauxlib.h>
#include <lua.h>
}

#include "awake.hpp"
#include "commands.hpp"
#include "launch.hpp"
#include "style.hpp"
#include "tiles.hpp"
#include "titles.hpp"

namespace atowm {

static std::vector<CHyprSignalListener> g_listeners;
static SP<SHyprCtlCommand> g_command;

static std::string answer(const Reply& reply) {
    return reply ? *reply : "error: " + reply.error();
}

// `hl.plugin.atowm.run("focus left")`, for shortcuts. Hyprland shows a failure to the person.
static int luaRun(lua_State* L) {
    const auto reply = shortcut(split(luaL_checkstring(L, 1)));
    lua_newtable(L);
    lua_pushboolean(L, reply.has_value());
    lua_setfield(L, -2, "ok");
    if (!reply) {
        lua_pushstring(L, reply.error().c_str());
        lua_setfield(L, -2, "error");
    }
    return 1;
}

static int luaStyle(lua_State* L) {
    std::string problem;
    try {
        restyle(luaL_checkstring(L, 1));
    } catch (const std::exception& error) { problem = error.what(); }
    if (!problem.empty())
        return luaL_error(L, "%s", problem.c_str());
    for (auto* tiles : Tiles::all())
        tiles->apply();
    return 0;
}

static void listen() {
    auto& events = Event::bus()->m_events;
    g_listeners.push_back(events.window.openEarly.listen([](PHLWINDOW window) { windowOpening(window); }));
    g_listeners.push_back(events.window.open.listen([](PHLWINDOW window) { windowOpened(window); }));
    g_listeners.push_back(events.window.close.listen([](PHLWINDOW window) { windowClosed(window); }));
    g_listeners.push_back(events.window.active.listen([](PHLWINDOW window, Desktop::eFocusReason) {
        static uint64_t last = 0;
        if (auto* before = Tiles::of(windowOf(last)))
            before->damage();
        last = window ? idOf(window) : 0;
        if (auto* tiles = Tiles::of(window))
            tiles->focused(last);
    }));
    const auto redraw = [](PHLWINDOW window) {
        if (auto* tiles = Tiles::of(window))
            tiles->damage();
    };
    g_listeners.push_back(events.window.title.listen(redraw));
    g_listeners.push_back(events.window.urgent.listen(redraw));
    auto& mouse = events.input.mouse;
    g_listeners.push_back(mouse.button.listen(
        [](IPointer::SButtonEvent event, Event::SCallbackInfo& info) { titleButton(event, info); }));
    g_listeners.push_back(mouse.move.listen([](Vector2D point, Event::SCallbackInfo&) { titleMotion(point); }));
    g_listeners.push_back(mouse.axis.listen(
        [](IPointer::SAxisEvent event, Event::SCallbackInfo& info) { titleWheel(event, info); }));
    g_listeners.push_back(events.render.stage.listen([](eRenderStage stage) {
        if (stage == RENDER_POST_WINDOWS)
            drawSelection(g_pHyprRenderer->m_renderData.pMonitor.lock());
    }));
}

}    // namespace atowm

APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    using namespace atowm;
    if (std::string(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("[atowm] built for another version of Hyprland");
    g_plugin = handle;
    listen();
    HyprlandAPI::addTiledAlgo(handle, "atowm", &typeid(Tiles), [] { return makeUnique<Tiles>(); });
    HyprlandAPI::addLuaFunction(handle, "atowm", "run", luaRun);
    HyprlandAPI::addLuaFunction(handle, "atowm", "style", luaStyle);
    g_command = HyprlandAPI::registerHyprCtlCommand(handle,
        SHyprCtlCommand{.name = "atowm", .exact = false, .fn = [](eHyprCtlOutputFormat, std::string text) {
            auto words = split(text);
            words.erase(words.begin());
            return answer(request(words));
        }});
    return {"atowm", "Splits, tabs and stacks for atowm", "atowm", ATOWM_VERSION};
}

APICALL EXPORT void PLUGIN_EXIT() {
    atowm::g_listeners.clear();
    atowm::cancelLaunches();
    atowm::restAll();
}
