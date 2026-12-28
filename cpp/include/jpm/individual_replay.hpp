#pragma once

#include "jpm/task.hpp"

struct ReplayResult {
    std::string status;
    std::vector<std::string> plan;
    std::optional<ActionCost> plan_cost;
    int expanded = 0;
    int generated = 0;
    std::vector<bool> goal_results;
    std::vector<Ternary> goal_values;
};

ReplayResult replay_individual(Task& task, const std::vector<std::string>& plan, double seconds);
