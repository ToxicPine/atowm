#include "style.hpp"

#include <functional>
#include <map>
#include <sstream>
#include <stdexcept>

namespace atowm {

static CHyprColor color(const std::string& value) {
    return CHyprColor(std::stoull(value, nullptr, 16));
}

void restyle(std::string_view text) {
    Style next;
    std::istringstream lines{std::string(text)};
    std::string line;

    const std::map<std::string, std::function<void(const std::string&)>, std::less<>> settings = {
        {"gap", [&](auto& v) { next.metrics.gap = std::stod(v); }},
        {"height", [&](auto& v) { next.metrics.title = std::stod(v); }},
        {"title-gap", [&](auto& v) { next.metrics.titleGap = std::stod(v); }},
        {"tab-gap", [&](auto& v) { next.metrics.tabGap = std::stod(v); }},
        {"single", [&](auto& v) { next.metrics.singleTitles = v == "true"; }},
        {"rounding", [&](auto& v) { next.rounding = std::stoi(v); }},
        {"padding", [&](auto& v) { next.padding = std::stoi(v); }},
        {"border", [&](auto& v) { next.border = std::stoi(v); }},
        {"font", [&](auto& v) { next.font = v; }},
        {"size", [&](auto& v) { next.size = std::stoi(v); }},
        {"weight", [&](auto& v) { next.weight = std::stoi(v); }},
        {"center", [&](auto& v) { next.center = v == "true"; }},
        {"shade", [&](auto& v) { next.shade = v == "true"; }},
        {"outline", [&](auto& v) { next.outline = color(v); }},
    };
    static const std::map<std::string, Tone, std::less<>> tones = {
        {"focused", Tone::Focused}, {"selected", Tone::Selected}, {"other", Tone::Other}, {"urgent", Tone::Urgent}};

    while (std::getline(lines, line)) {
        if (line.empty())
            continue;
        const auto space = line.find(' ');
        const auto name = line.substr(0, space);
        const auto value = space == std::string::npos ? std::string() : line.substr(space + 1);
        if (const auto tone = tones.find(name); tone != tones.end()) {
            std::istringstream words(value);
            std::string edge, frame, face, ink;
            words >> edge >> frame >> face >> ink;
            next.paints[static_cast<size_t>(tone->second)] = {color(edge), color(frame), color(face), color(ink)};
        } else if (const auto setting = settings.find(name); setting != settings.end())
            setting->second(value);
        else
            throw std::invalid_argument("Unknown title style " + name);
    }
    g_style = next;
}

}    // namespace atowm
