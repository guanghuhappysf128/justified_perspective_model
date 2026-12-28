#include "jpm/visibility.hpp"

#include <stdexcept>

namespace {
bool visible(const Task& task, const std::vector<int>& state, const std::string& agent, const Variable& var) {
    // In this domain peeking is grounded only for magicians and shuffling only for audience members.
    const bool magician = maybe_lookup_var(task, "peeking " + agent) >= 0;
    if (!magician && maybe_lookup_var(task, "shuffling " + agent) < 0)
        throw std::runtime_error("Magic observer has no role for " + agent);
    const auto& schema = var.schema;
    if (schema == "peeked" || schema == "peeking") return magician;
    if (schema == "shuffled" || schema == "shuffling" || schema == "surprised" || schema == "revealed")
        return true;
    const auto& card = var.arguments.at(0);
    const auto flag = [&](const std::string& key) { return state_value_is(task, state, key, "1"); };
    if (schema == "initial_number") return !magician && flag("revealed " + card);
    if (schema == "audience_chosen_number")
        return !magician && (flag("shuffled " + card) || flag("shuffling " + agent));
    if (schema == "number") {
        if (magician) return flag("peeked " + agent) || flag("peeking " + agent) || flag("revealed " + card);
        return !flag("shuffled " + card) && (flag("shuffling " + agent) || flag("revealed " + card));
    }
    throw std::runtime_error("unknown Magic variable: " + schema);
}

const VisibilityModelRegistration registration("heterogeneous_magic", visible);
}
