#include "jpm/visibility.hpp"
#include "jpm/json.hpp"

#include <fstream>
#include <iterator>
#include <stdexcept>
#include <unordered_map>

namespace {

std::unordered_map<std::string, VisibilityEvaluator> &visibility_registry() {
    static std::unordered_map<std::string, VisibilityEvaluator> registry;
    return registry;
}

std::unordered_map<std::string, StateObserver>& observation_registry() {
    static std::unordered_map<std::string, StateObserver> registry;
    return registry;
}

}  // namespace

VisibilityModelRegistration::VisibilityModelRegistration(
    const std::string &model,
    VisibilityEvaluator evaluator) {
    visibility_registry()[model] = evaluator;
}

ObservationModelRegistration::ObservationModelRegistration(const std::string& model, StateObserver observer) {
    observation_registry().emplace(model, observer);
}

std::vector<int> observe_state(const Task& task, const std::vector<int>& state, const std::string& agent) {
    auto custom = observation_registry().find(task.visibility_model);
    if (custom != observation_registry().end()) return custom->second(task, state, agent);
    if (task.visibility_model == ALL_VISIBLE_MODEL) return state;
    auto evaluator = visibility_registry().find(task.visibility_model);
    if (evaluator == visibility_registry().end()) throw std::runtime_error("unknown visibility model: " + task.visibility_model);
    auto out = state;
    for (std::size_t i = 0; i < state.size(); ++i) {
        if (!evaluator->second(task, state, agent, task.variables[i])) out[i] = UNSEEN_VALUE;
    }
    return out;
}

std::string known_value_string(const Task &task, const std::vector<int> &state, int var_id) {
    if (var_id < 0 || var_id >= static_cast<int>(task.variables.size())) {
        return "";
    }
    int value = state[var_id];
    if (value < 0) {
        return "";
    }
    return task.variables[var_id].values[value];
}

bool state_value_is(
    const Task &task,
    const std::vector<int> &state,
    const std::string &name,
    const std::string &expected) {
    int var_id = maybe_lookup_var(task, name);
    return var_id >= 0 && known_value_string(task, state, var_id) == expected;
}

bool same_value_string(
    const Task &task,
    const std::vector<int> &state,
    const std::string &left,
    const std::string &right) {
    int left_id = maybe_lookup_var(task, left);
    int right_id = maybe_lookup_var(task, right);
    return left_id >= 0 && right_id >= 0 &&
           known_value_string(task, state, left_id) == known_value_string(task, state, right_id);
}

std::string detect_visibility_model_name(const Task &task) {
    (void)task;
    return ALL_VISIBLE_MODEL;
}

bool has_visibility_model(const std::string &name) {
    return name == ALL_VISIBLE_MODEL || visibility_registry().count(name) != 0 || observation_registry().count(name) != 0;
}

bool has_boolean_visibility_model(const std::string& name) {
    return !observation_registry().count(name) &&
           (name == ALL_VISIBLE_MODEL || visibility_registry().count(name));
}

bool uses_revised_jp(const Task& task) {
    if (task.jp_model == JPModel::Legacy) return false;
    if (has_boolean_visibility_model(task.visibility_model)) return true;
    if (task.jp_model == JPModel::Revised)
        throw std::invalid_argument("Revised JP needs literal observations. Use --jp-model legacy.");
    return false;
}

std::string read_visibility_model(const std::filesystem::path& domain) {
    const auto config = domain.parent_path() / "visibility.json";
    std::ifstream stream(config);
    if (!stream) throw std::runtime_error("FPDDL: missing native observer description " + config.string());
    std::string text{std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
    const auto description = json::Parser(std::move(text)).parse();
    const auto name = json::at(description.as_object(), "visibility_model").as_string();
    if (!has_visibility_model(name)) throw std::runtime_error("FPDDL: no compiled visibility model '" + name + "'");
    return name;
}

bool is_visible(
    const Task &task,
    const std::vector<int> &state,
    const std::string &agent,
    int var_id) {
    const Variable &var = task.variables[var_id];
    if (task.visibility_model == ALL_VISIBLE_MODEL) {
        return true;
    }
    auto it = visibility_registry().find(task.visibility_model);
    if (it != visibility_registry().end()) {
        return it->second(task, state, agent, var);
    }
    if (auto custom = observation_registry().find(task.visibility_model); custom != observation_registry().end())
        return custom->second(task, state, agent).at(var_id) != UNSEEN_VALUE;
    throw std::runtime_error("unknown visibility model: " + task.visibility_model);
}
