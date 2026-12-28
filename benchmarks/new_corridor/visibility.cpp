#include "jpm/visibility.hpp"

#include <cmath>
#include <stdexcept>
#include <string>

namespace {

bool visible(
    const Task &task,
    const std::vector<int> &state,
    const std::string &agent,
    const Variable &var) {
    if (var.schema == "agent_loc") {
        if (var.arguments.size() != 1) {
            throw std::runtime_error("agent_loc visibility expects exactly one argument");
        }
        return same_value_string(task, state, "agent_loc " + agent, var.name);
    }
    if (var.schema == "movable" || var.schema == "secret_loc" || var.schema == "sensed") {
        return true;
    }
    if (var.schema == "secret_truth_value" || var.schema == "secret_lying_value") {
        if (var.arguments.size() != 1) {
            throw std::runtime_error(var.schema + " visibility expects exactly one argument");
        }
        return state_value_is(task, state, "movable " + agent, "1") &&
               state_value_is(task, state, "sensed " + var.arguments[0], "1");
    }
    if (var.schema == "shared_loc" || var.schema == "shared_value") {
        // A distant announcement and a quiet channel produce the same observation.
        const auto source = known_value_string(task, state, maybe_lookup_var(task, "shared_loc " + var.arguments.at(0)));
        const auto listener = known_value_string(task, state, maybe_lookup_var(task, "agent_loc " + agent));
        if (source.empty() || listener.empty()) return false;
        const auto location = std::stoll(source);
        return location > 0 && std::abs(location - std::stoll(listener)) <= 1;
    }
    throw std::runtime_error("new_corridor visibility does not know schema: " + var.schema);
}

const VisibilityModelRegistration registration("new_corridor", visible);

}  // namespace
