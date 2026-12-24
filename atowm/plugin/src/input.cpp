// A complete gesture goes to one unfocused client in one turn of the event loop.
// It never changes the seat's focus, and the client cannot keep its input serials.
#include "input.hpp"

#include <algorithm>
#include <cmath>
#include <linux/input-event-codes.h>
#include <map>

#include <hyprland/src/devices/IKeyboard.hpp>
#include <hyprland/src/helpers/time/Time.hpp>
#include <hyprland/src/protocols/core/Seat.hpp>

namespace atowm {

namespace {

struct Stroke {
    uint32_t key = 0, mods = 0;
};

std::optional<Stroke> lookup(xkb_keymap* map, xkb_layout_index_t group, std::string_view name) {
    uint32_t mods = 0;
    for (bool found = true; found;) {
        found = false;
        for (const auto& [prefix, mod] : {std::pair{"Ctrl+", HL_MODIFIER_CTRL}, {"Shift+", HL_MODIFIER_SHIFT}, {"Alt+", HL_MODIFIER_ALT}}) {
            if (name.starts_with(prefix)) {
                mods |= mod;
                name.remove_prefix(std::string_view(prefix).size());
                found = true;
            }
        }
    }
    const auto symbol = xkb_keysym_from_name(std::string(name).c_str(), XKB_KEYSYM_NO_FLAGS);
    if (symbol == XKB_KEY_NoSymbol)
        return std::nullopt;
    for (auto code = xkb_keymap_min_keycode(map); code <= xkb_keymap_max_keycode(map); ++code) {
        const auto levels = xkb_keymap_num_levels_for_key(map, code, group);
        for (xkb_level_index_t level = 0; level < levels; ++level) {
            const xkb_keysym_t* symbols = nullptr;
            xkb_mod_mask_t mask = 0;
            if (xkb_keymap_key_get_syms_by_level(map, code, group, level, &symbols) == 1 && *symbols == symbol &&
                xkb_keymap_key_get_mods_for_level(map, code, group, level, &mask, 1) == 1)
                return Stroke{code - 8, mods | mask};
        }
    }
    return std::nullopt;
}

// Give up the serials that a gesture made, so the client cannot use them to take focus or a grab.
class Serials {
  public:
    explicit Serials(SP<CWLSeatResource> seat) : m_seat(seat), m_first(wl_display_get_serial(g_pCompositor->m_wlDisplay)) {}
    ~Serials() {
        const auto last = wl_display_get_serial(g_pCompositor->m_wlDisplay);
        for (auto serial = m_first + 1; serial <= last; ++serial)
            g_pSeatManager->serialValid(m_seat, serial, true);
    }

  private:
    SP<CWLSeatResource> m_seat;
    uint32_t m_first;
};

Reply keys(const SP<CWLSeatResource>& seat, const SP<CWLSurfaceResource>& surface, uint32_t time, const Words& names) {
    const auto keyboard = g_pSeatManager->m_keyboard.lock();
    if (!keyboard || !keyboard->m_xkbKeymap || names.empty() || names.size() > 256)
        return fail("Need a keyboard and 1..256 keys");
    const auto group = keyboard->getActiveLayoutIndex().value_or(0);
    std::vector<Stroke> strokes;
    for (size_t i = 0; i < names.size(); ++i) {
        const auto stroke = lookup(keyboard->m_xkbKeymap, group, names[i]);
        if (!stroke)
            return fail(std::format("Key {} unavailable in current layout", i + 1));
        strokes.push_back(*stroke);
    }
    bool sent = false;
    for (const auto& weak : seat->m_keyboards) {
        const auto target = weak.lock();
        if (!target)
            continue;
        wl_array none{};
        target->sendEnter(surface, &none);
        std::optional<uint32_t> mods;
        for (const auto& stroke : strokes) {
            if (mods != stroke.mods) {
                mods = stroke.mods;
                target->sendMods(stroke.mods, 0, 0, group);
            }
            target->sendKey(time, stroke.key, WL_KEYBOARD_KEY_STATE_PRESSED);
            target->sendKey(time, stroke.key, WL_KEYBOARD_KEY_STATE_RELEASED);
        }
        if (mods.value_or(0))
            target->sendMods(0, 0, 0, group);
        target->sendLeave();
        sent = true;
    }
    return sent ? Reply(OK) : fail("Window has no keyboard");
}

std::optional<int> coordinate(const std::string& text, double limit) {
    const auto value = number<int>(text);
    return value && *value >= 0 && *value < limit ? value : std::nullopt;
}

Reply pointer(const SP<CWLSeatResource>& seat, const SP<CWLSurfaceResource>& root, uint32_t time, const Words& words) {
    static const std::map<std::string, uint32_t> buttons = {{"left", BTN_LEFT}, {"right", BTN_RIGHT}, {"middle", BTN_MIDDLE}};
    const bool drag = words[0] == "drag", scroll = words[0] == "scroll";
    if (words.size() != (drag ? 6 : 5))
        return fail("Invalid pointer gesture arguments");
    const auto size = root->m_current.size;
    const auto x = coordinate(words[1], size.x), y = coordinate(words[2], size.y);
    if (!x || !y)
        return fail("Point outside window");

    uint32_t button = BTN_LEFT;
    int count = 1, steps = 0;
    Vector2D start(*x, *y), end = start;
    auto axis = WL_POINTER_AXIS_VERTICAL_SCROLL;
    if (scroll) {
        const auto& direction = words[3];
        const auto wanted = coordinate(words[4], 101);
        if (!wanted || *wanted == 0)
            return fail("Expected 1..100 wheel steps");
        if (direction == "left" || direction == "right")
            axis = WL_POINTER_AXIS_HORIZONTAL_SCROLL;
        else if (direction != "up" && direction != "down")
            return fail("Invalid scroll direction");
        steps = direction == "up" || direction == "left" ? -*wanted : *wanted;
    } else {
        const auto found = buttons.find(words[drag ? 5 : 3]);
        if (found == buttons.end())
            return fail("Invalid button");
        button = found->second;
        if (drag) {
            const auto toX = coordinate(words[3], size.x), toY = coordinate(words[4], size.y);
            if (!toX || !toY || (*toX == *x && *toY == *y))
                return fail("Invalid drag endpoint");
            end = Vector2D(*toX, *toY);
        } else {
            const auto clicks = coordinate(words[4], 3);
            if (!clicks || *clicks == 0)
                return fail("Expected one or two clicks");
            count = *clicks;
        }
    }

    // Resolve the whole gesture before the first event, so it cannot stop half way.
    const auto length = std::max(std::abs(end.x - start.x), std::abs(end.y - start.y));
    const int motions = std::min(32, static_cast<int>(length));
    SP<CWLSurfaceResource> surface;
    std::vector<Vector2D> path;
    for (int i = 0; i <= motions; ++i) {
        const auto point = motions ? start + (end - start) * (static_cast<double>(i) / motions) : start;
        const auto [hit, local] = root->at(point, true);
        if (!hit || hit->client() != root->client() || (surface && surface != hit))
            return fail("Gesture must stay on one input surface");
        surface = hit;
        path.push_back(local);
    }

    bool sent = false;
    for (const auto& weak : seat->m_pointers) {
        const auto target = weak.lock();
        if (!target)
            continue;
        target->sendEnter(surface, path[0]);
        target->sendFrame();
        if (scroll) {
            target->sendAxisSource(WL_POINTER_AXIS_SOURCE_WHEEL);
            if (target->version() >= WL_POINTER_AXIS_VALUE120_SINCE_VERSION)
                target->sendAxisValue120(axis, steps * 120);
            else
                target->sendAxisDiscrete(axis, steps);
            target->sendAxis(time, axis, steps * 15);
            target->sendFrame();
        }
        for (int n = 0; !scroll && n < count; ++n) {
            target->sendButton(time, button, WL_POINTER_BUTTON_STATE_PRESSED);
            target->sendFrame();
            for (int i = 1; i <= motions; ++i) {
                target->sendMotion(time, path[i]);
                target->sendFrame();
            }
            target->sendButton(time, button, WL_POINTER_BUTTON_STATE_RELEASED);
            target->sendFrame();
        }
        target->sendLeave();
        target->sendFrame();
        sent = true;
    }
    return sent ? Reply(OK) : fail("Window has no pointer");
}

bool owns(const WP<CWLSeatResource>& focused, wl_client* client) {
    return focused && focused->client() == client;
}

}    // namespace

Reply input(const PHLWINDOW& window, const Words& gesture) {
    if (locked() || !isWayland(window))
        return fail("Need an unlocked session and a mapped Wayland window");
    // One connection can own several windows. Protect all of them.
    auto* client = clientOf(window);
    const auto& state = g_pSeatManager->m_state;
    if (owns(state.keyboardFocusResource, client) || owns(state.pointerFocusResource, client))
        return fail("Client is in use");
    const auto seat = g_pSeatManager->seatResourceForClient(client);
    if (!seat)
        return fail("Window has no seat");

    const auto surface = window->wlSurface()->resource();
    const auto now = Time::steadyNow();
    const uint32_t time = Time::millis(now);
    const Serials serials(seat);
    Reply result = fail("Expected key, click, drag or scroll");
    if (gesture.size() >= 2 && gesture[0] == "key")
        result = keys(seat, surface, time, Words(gesture.begin() + 1, gesture.end()));
    else if (!gesture.empty() && (gesture[0] == "click" || gesture[0] == "drag" || gesture[0] == "scroll"))
        result = pointer(seat, surface, time, gesture);
    // A hidden window gets no frames otherwise, and would not draw what the gesture changed.
    if (result)
        surface->frame(now);
    return result;
}

}    // namespace atowm
