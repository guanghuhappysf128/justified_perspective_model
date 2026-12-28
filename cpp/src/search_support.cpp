#include "jpm/search_support.hpp"
#include "jpm/visibility.hpp"

#include <algorithm>
#include <cstdint>
#include <sstream>
#include <tuple>

namespace {

bool query_has_positive_unknown_marker(const std::string &query) {
    std::istringstream stream(query);
    std::string token;
    bool positive = true;
    while (stream >> token) {
        if (token == "!") {
            positive = !positive;
        } else if (token == "$" && positive) {
            return true;
        }
    }
    return false;
}

void append_unsigned(std::string& bytes, std::uint64_t value) {
    while (value >= 128) {
        bytes.push_back(static_cast<char>(0x80 | (value & 0x7f)));
        value >>= 7;
    }
    bytes.push_back(static_cast<char>(value));
}

void append_state_key(std::string& bytes, const std::vector<int>& state) {
    append_unsigned(bytes, state.size());
    for (int value : state) {
        const auto signed_value = static_cast<std::int64_t>(value);
        const auto code = signed_value >= 0 ? 2 * signed_value : -2 * signed_value - 1;
        append_unsigned(bytes, static_cast<std::uint64_t>(code));
    }
}

std::string trim(std::string value) {
    auto not_space = [](unsigned char ch) {
        return !std::isspace(ch);
    };
    value.erase(value.begin(), std::find_if(value.begin(), value.end(), not_space));
    value.erase(std::find_if(value.rbegin(), value.rend(), not_space).base(), value.end());
    return value;
}

std::vector<std::string> split_action_tokens(const std::string &action_name) {
    std::vector<std::string> tokens;
    std::istringstream stream(action_name);
    std::string token;
    while (stream >> token) {
        tokens.push_back(token);
    }
    return tokens;
}

std::tuple<int, int, std::string> action_relevance_key(
    const Task &task,
    int action_id,
    const std::unordered_set<std::string> &goal_agents) {
    const Action &action = task.actions[action_id];
    const std::vector<std::string> tokens = split_action_tokens(action.name);

    std::vector<std::string> action_agents;
    for (std::size_t i = 1; i < tokens.size(); ++i) {
        if (task.agent_names.contains(tokens[i])) {
            action_agents.push_back(tokens[i]);
        }
    }

    if (action_agents.empty()) {
        return {1, 0, action.name};
    }

    bool all_goal_agents = true;
    bool any_goal_agent = false;
    for (const std::string &agent_name : action_agents) {
        if (goal_agents.contains(agent_name)) {
            any_goal_agent = true;
        } else {
            all_goal_agents = false;
        }
    }

    if (all_goal_agents) {
        return {0, static_cast<int>(action_agents.size()), action.name};
    }
    if (any_goal_agent) {
        return {1, static_cast<int>(action_agents.size()), action.name};
    }
    return {2, static_cast<int>(action_agents.size()), action.name};
}

}  // namespace

SearchResult make_result(
    bool solvable,
    const std::string &running,
    std::vector<std::string> plan,
    int path_length,
    const SearchStats &stats,
    const std::string &search_name,
    std::optional<ActionCost> plan_cost) {
    SearchResult result;
    result.solvable = solvable;
    result.running = running;
    result.plan = std::move(plan);
    result.path_length = path_length;
    result.plan_cost = plan_cost;
    result.expanded = stats.expanded;
    result.generated = stats.generated;
    result.pruned = stats.pruned();
    result.pruned_by_unknown = stats.pruned_by_unknown;
    result.pruned_by_visited = stats.pruned_by_visited;
    result.goal_checked = stats.goal_checked;
    result.search = search_name;
    return result;
}

StateSequence reconstruct_state_sequence(const std::vector<SearchNode> &nodes, int node_id) {
    std::vector<int> ids;
    int current = node_id;
    while (current >= 0) {
        ids.push_back(current);
        current = nodes[current].parent;
    }
    std::reverse(ids.begin(), ids.end());
    StateSequence sequence;
    sequence.reserve(ids.size());
    for (int id : ids) {
        sequence.push_back(nodes[id].state);
    }
    return sequence;
}

GoalEvaluation evaluate_goals(
    const Task &task,
    const StateSequence &state_sequence,
    EvalContext &context) {
    GoalEvaluation evaluation;
    evaluation.satisfied.reserve(task.goals.size());
    for (const Condition &goal : task.goals) {
        bool satisfied = is_condition_true(task, state_sequence, goal, context);
        evaluation.satisfied.push_back(satisfied);
        if (!satisfied) {
            ++evaluation.remaining;
        }
    }
    return evaluation;
}

std::vector<bool> unknown_sensitive_goals(const Task &task) {
    std::vector<bool> sensitive(task.goals.size(), false);
    for (int i = 0; i < static_cast<int>(task.goals.size()); ++i) {
        const Condition &goal = task.goals[i];
        if (goal.kind != ConditionKind::Epistemic || !goal.epistemic ||
            goal.epistemic->kind != FormulaKind::Ep) {
            continue;
        }
        if (goal.target_ternary == Ternary::Unknown ||
            query_has_positive_unknown_marker(goal.epistemic->query)) {
            sensitive[i] = true;
        }
    }
    return sensitive;
}

bool passes_unknown_pruning(
    const GoalEvaluation &goals,
    const std::vector<bool> &unknown_sensitive) {
    for (int i = 0; i < static_cast<int>(goals.satisfied.size()); ++i) {
        if (unknown_sensitive[i] && !goals.satisfied[i]) {
            return false;
        }
    }
    return true;
}

DuplicateKey::DuplicateKey(const Task& task) : task(task) {
    std::unordered_set<std::string> seen;
    const auto collect = [&](const std::shared_ptr<EpFormula>& formula) {
        if (formula && seen.insert(formula->query).second) queries.push_back(formula.get());
    };
    for (const auto& goal : task.goals) collect(goal.epistemic);
    for (const auto& action : task.actions) {
        if (action.has_unsupported_epistemic) continue;
        for (const auto& condition : action.preconditions) collect(condition.epistemic);
        for (const auto& effect : action.effects) collect(effect.epistemic);
    }
}

std::string DuplicateKey::operator()(const StateSequence& path, EvalContext& context) const {
    for (const EpFormula* formula : queries) {
        if (formula->kind == FormulaKind::Jp) evaluate_jp_formula(task, path, *formula, context);
        else evaluate_ep_formula(task, path, *formula, context);
    }
    if (uses_revised_jp(task)) retain_retrospective_history(task, context);
    return duplicate_key(path.back(), context);
}

std::string duplicate_key(
    const std::vector<int> &global_state,
    const EvalContext &context) {
    std::string key;
    key.reserve(global_state.size() + 16 * context.named_perspectives.size());
    append_state_key(key, global_state);
    using Entry = decltype(context.named_perspectives)::value_type;
    std::vector<const Entry*> perspectives;
    for (const auto& entry : context.named_perspectives) {
        if (!entry.second.empty()) perspectives.push_back(&entry);
    }
    std::sort(perspectives.begin(), perspectives.end(),
              [](const Entry* a, const Entry* b) { return a->first < b->first; });
    for (const Entry* entry : perspectives) {
        append_unsigned(key, entry->first.size());
        key.append(entry->first);
        append_state_key(key, entry->second.back());
        auto it = context.retrieval_memory.find(entry->first);
        if (it != context.retrieval_memory.end()) append_state_key(key, it->second);
        else append_unsigned(key, 0);
    }
    return key;
}

std::vector<std::string> extract_plan(
    const std::vector<SearchNode> &nodes,
    const Task &task,
    int goal_id) {
    std::vector<std::string> plan;
    int current = goal_id;
    while (current >= 0 && nodes[current].action >= 0) {
        plan.push_back(task.actions[nodes[current].action].name);
        current = nodes[current].parent;
    }
    std::reverse(plan.begin(), plan.end());
    return plan;
}

std::string json_escape(const std::string &input) {
    std::string out;
    for (char ch : input) {
        if (ch == '"' || ch == '\\') {
            out.push_back('\\');
        }
        out.push_back(ch);
    }
    return out;
}

std::unordered_set<std::string> extract_goal_agents(const Task &task) {
    std::unordered_set<std::string> goal_agents;
    for (const Condition &goal : task.goals) {
        if (goal.kind != ConditionKind::Epistemic || !goal.epistemic) {
            continue;
        }

        const std::string &query = goal.epistemic->query;
        std::size_t start = 0;
        while ((start = query.find('[', start)) != std::string::npos) {
            const std::size_t end = query.find(']', start + 1);
            if (end == std::string::npos) {
                break;
            }
            std::istringstream stream(query.substr(start + 1, end - start - 1));
            std::string token;
            while (std::getline(stream, token, ',')) {
                token = trim(token);
                if (!token.empty()) {
                    goal_agents.insert(token);
                }
            }
            start = end + 1;
        }
    }
    return goal_agents;
}

std::vector<int> ordered_action_ids(
    const Task &task,
    const std::vector<int> &action_ids,
    const std::unordered_set<std::string> &goal_agents) {
    if (action_ids.empty() || goal_agents.empty() || task.agent_names.empty()) {
        return action_ids;
    }

    std::vector<int> ordered = action_ids;
    std::stable_sort(
        ordered.begin(),
        ordered.end(),
        [&](int lhs, int rhs) {
            return action_relevance_key(task, lhs, goal_agents) <
                   action_relevance_key(task, rhs, goal_agents);
        });
    return ordered;
}

std::string novelty_signature(const GoalEvaluation &goals) {
    std::string signature;
    signature.reserve(goals.satisfied.size());
    for (bool satisfied : goals.satisfied) {
        signature.push_back(satisfied ? '1' : '0');
    }
    return signature;
}

std::vector<std::string> novelty_state_items(
    const Task &task,
    const std::vector<int> &state) {
    std::vector<std::string> items;
    items.reserve(state.size());
    for (std::size_t i = 0; i < state.size(); ++i) {
        items.push_back(task.variables[i].name + "@" + std::to_string(state[i]));
    }
    return items;
}
