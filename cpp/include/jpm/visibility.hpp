#pragma once

#include "jpm/task.hpp"

#include <filesystem>
#include <string>
#include <vector>

inline constexpr const char *ALL_VISIBLE_MODEL = "all_visible";

using VisibilityEvaluator = bool (*)(
    const Task &task,
    const std::vector<int> &state,
    const std::string &agent,
    const Variable &var);

class VisibilityModelRegistration {
public:
    VisibilityModelRegistration(const std::string &model, VisibilityEvaluator evaluator);
};

using StateObserver = std::vector<int> (*)(const Task&, const std::vector<int>&, const std::string&);
class ObservationModelRegistration {
public:
    ObservationModelRegistration(const std::string& model, StateObserver observer);
};
std::vector<int> observe_state(const Task&, const std::vector<int>&, const std::string& agent);

std::string detect_visibility_model_name(const Task &task);
bool has_visibility_model(const std::string &name);
bool uses_revised_jp(const Task& task);
bool has_boolean_visibility_model(const std::string &name);
std::string read_visibility_model(const std::filesystem::path& domain);

bool is_visible(
    const Task &task,
    const std::vector<int> &state,
    const std::string &agent,
    int var_id);

std::string known_value_string(const Task &task, const std::vector<int> &state, int var_id);

bool state_value_is(
    const Task &task,
    const std::vector<int> &state,
    const std::string &name,
    const std::string &expected);

bool same_value_string(
    const Task &task,
    const std::vector<int> &state,
    const std::string &left,
    const std::string &right);
