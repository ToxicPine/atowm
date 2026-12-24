// How titles look. The theme sends this once it is loaded, and again whenever it changes.
#pragma once

#include <array>
#include <string>
#include <string_view>

#include <hyprland/src/helpers/Color.hpp>

#include "tree.hpp"

namespace atowm {

enum class Tone : uint8_t { Focused, Selected, Other, Urgent };

struct Paint {
    CHyprColor edge, frame, face, text;
};

struct Style {
    Metrics metrics{.gap = 8, .title = 28, .titleGap = 4, .tabGap = 4};
    int rounding = 9;
    int padding = 9;
    int border = 0;
    int size = 11;
    int weight = 500;
    bool center = true;
    bool shade = false;
    std::string font = "sans-serif";
    std::array<Paint, 4> paints;
    CHyprColor outline;

    const Paint& paint(Tone tone) const { return paints[static_cast<size_t>(tone)]; }
};

inline Style g_style;

// One `name value` on each line. Unknown names are an error, so a theme cannot drift silently.
void restyle(std::string_view text);

}    // namespace atowm
