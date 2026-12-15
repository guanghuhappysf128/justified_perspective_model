#include "jpm/visibility.hpp"

#include <algorithm>
#include <stdexcept>

namespace {
std::vector<int> observe(const Task& task, const std::vector<int>& state, const std::string& agent) {
    const auto own = lookup_var(task, "called " + agent);
    const auto history = known_value_string(task, state, own);
    std::vector<int> result(state.size(), UNSEEN_VALUE);
    std::vector<std::string> learned_histories{history};
    for (std::size_t i = 0; i < state.size(); ++i) {
        const auto& variable = task.variables[i];
        if (variable.schema == "secret") continue;
        if (variable.schema != "called" || variable.arguments.size() != 1)
            throw std::runtime_error("unexpected Gossip variable: " + variable.name);
        const auto& target = variable.arguments.front();
        if (target == agent) {
            result[i] = state[i];
            continue;
        }
        const auto last_contact = history.rfind(target);
        if (last_contact == std::string::npos) {
            result[i] = ensure_value(variable, "0");
        } else if (state[i] >= 0) {
            auto prefix = known_value_string(task, state, static_cast<int>(i)).substr(0, last_contact + 1);
            result[i] = ensure_value(variable, prefix);
            learned_histories.push_back(std::move(prefix));
        } else {
            result[i] = state[i];
        }
    }
    for (std::size_t i = 0; i < state.size(); ++i) {
        const auto& variable = task.variables[i];
        if (variable.schema != "secret") continue;
        const auto& owner = variable.arguments.at(0);
        if (std::any_of(learned_histories.begin(), learned_histories.end(), [&](const auto& calls) {
            return calls.find(owner) != std::string::npos;
        })) result[i] = state[i];
    }
    return result;
}
const ObservationModelRegistration registration("gossip4", observe);
}
