#include "jpm/individual_replay.hpp"
#include "jpm/evaluator.hpp"
#include "jpm/transition.hpp"

#include <chrono>
#include <stdexcept>
#include <string_view>
#include <unordered_map>

namespace {
gjp::Truth truth(Ternary value) {
    if (value == Ternary::Unknown) return gjp::Truth::Unknown;
    return value == Ternary::True ? gjp::Truth::True : gjp::Truth::False;
}
}

gjp::Result replay_individual(Task& task, const std::vector<std::string>& plan, double seconds) {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    const auto expired = [&] { return std::chrono::duration<double>(Clock::now() - start).count() >= seconds; };
    gjp::Result result;
    result.generated = 1;
    try {
        result.status = "INVALID";
        std::unordered_map<std::string_view, const Action*> actions;
        for (const Action& action : task.actions) {
            if (!actions.emplace(action.name, &action).second)
                throw std::invalid_argument("Duplicate individual action: " + action.name);
        }
        StateSequence path{task.initial_state};
        for (const auto& name : plan) {
            if (expired()) { result.status = "TIMEOUT"; return result; }
            ++result.expanded;
            const auto match = actions.find(name);
            if (match == actions.end()) return result;
            EvalContext context;
            const auto& action = *match->second;
            const bool applicable = is_applicable(task, path, action, context);
            if (expired()) { result.status = "TIMEOUT"; return result; }
            if (!applicable) return result;
            auto next = successor(task, path, action, context);
            if (expired()) { result.status = "TIMEOUT"; return result; }
            if (!next) return result;
            path.push_back(std::move(*next));
            ++result.generated;
        }
        bool valid = true;
        EvalContext context;
        for (const auto& goal : task.goals) {
            if (expired()) { result.status = "TIMEOUT"; return result; }
            auto value = evaluate_condition(task, path, goal, context);
            const bool satisfied = value == Ternary::True;
            result.goal_results.push_back(satisfied);
            if (goal.kind == ConditionKind::Epistemic && goal.epistemic->kind == FormulaKind::Ep)
                value = evaluate_ep_formula(task, path, *goal.epistemic, context);
            result.goal_values.push_back(truth(value));
            valid = valid && satisfied;
        }
        if (expired()) result.status = "TIMEOUT";
        else if (valid) { result.status = "SUCC"; result.plan = plan; }
    } catch (const std::bad_alloc&) { result.status = "MEMORYOUT"; }
    return result;
}
