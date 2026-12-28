#pragma once

#include <charconv>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string_view>

using ActionCost = std::uint64_t;

inline ActionCost parse_action_cost(std::string_view text) {
    ActionCost value = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size())
        throw std::invalid_argument("Action cost must be a non-negative integer in the uint64 range");
    return value;
}

inline ActionCost checked_add_cost(ActionCost total, ActionCost step) {
    if (step > std::numeric_limits<ActionCost>::max() - total)
        throw std::overflow_error("Action cost sum exceeds the uint64 range");
    return total + step;
}

// The heuristic can overestimate even when the complete plan cost fits.
// Saturate only the queue priority. Actual cost accumulation stays checked.
inline ActionCost estimated_cost(ActionCost g, ActionCost h) {
    constexpr auto limit = std::numeric_limits<ActionCost>::max();
    return h > limit - g ? limit : g + h;
}
