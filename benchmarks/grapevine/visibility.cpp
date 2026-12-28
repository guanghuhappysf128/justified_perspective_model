#include "jpm/visibility.hpp"
#include <stdexcept>

namespace {
bool visible(const Task& task, const std::vector<int>& state,
             const std::string& agent, const Variable& var) {
    if (var.schema == "agent_loc" || var.schema == "own") return true;
    if (var.schema == "sharing" || var.schema == "shared_loc" || var.schema == "in_room")
        return false;
    const auto room = known_value_string(task, state, maybe_lookup_var(task, "agent_loc " + agent));
    const bool local = room == "1" || room == "2";
    if (var.schema == "channel") return local && var.arguments.at(1) == "r" + room;
    if (var.schema == "secret_value" || var.schema == "secret_lyging_value" || var.schema == "shared_value") {
        const auto& secret = var.arguments.at(0);
        if (var.schema != "shared_value" && state_value_is(task, state, "own " + agent + " " + secret, "1"))
            return true;
        return local && state_value_is(task, state, "channel " + secret + " r" + room, "1");
    }
    throw std::runtime_error("unknown Grapevine schema: " + var.schema);
}

const VisibilityModelRegistration registration("grapevine", visible);
const VisibilityModelRegistration converted("converted_grapevine", visible);
}  // namespace
