#include "jpm/evaluator.hpp"

#include "jpm/visibility.hpp"

#include <algorithm>
#include <limits>
#include <sstream>
#include <stdexcept>

namespace {

std::vector<std::string> split_ws(const std::string &input) {
    std::istringstream stream(input);
    std::vector<std::string> tokens;
    std::string token;
    while (stream >> token) {
        tokens.push_back(token);
    }
    return tokens;
}

std::string strip_agent_brackets(const std::string &token) {
    if (token.size() < 3 || token.front() != '[' || token.back() != ']') {
        throw std::runtime_error("agent token must be bracketed, got: " + token);
    }
    std::string agent = token.substr(1, token.size() - 2);
    if (agent.find(',') != std::string::npos) {
        throw std::runtime_error("C++ epistemic evaluator currently supports one agent per query: " + token);
    }
    return agent;
}
Ternary compare_operand(const Task &task, const std::vector<int> &world, const Condition &condition,
                        int variable, int lhs) {
    const auto &left = task.variables[variable];
    const auto &right = condition.target_is_var ? task.variables[condition.target_var] : left;
    const int rhs = condition.target_is_var ? world[condition.target_var] : condition.value;
    const bool test_missing = !condition.target_is_var && rhs == HAVENT_SEEN_VALUE;
    return compare_encoded_values(left, lhs, right, rhs, condition.op, test_missing);
}

// The map hashes these bytes for lookup and compares the whole key on a hash
// collision. Dimensions and agent lengths delimit each part unambiguously.
std::string sequence_cache_key(const std::string &kind, const std::string &agent,
                               const StateSequence &sequence) {
    std::string key = kind;
    key.push_back('|');
    const auto append_size = [&](std::size_t size) {
        key.append(reinterpret_cast<const char*>(&size), sizeof(size));
    };
    append_size(agent.size());
    key += agent;
    for (const auto &state : sequence) {
        append_size(state.size());
        if (!state.empty())
            key.append(reinterpret_cast<const char*>(state.data()), state.size() * sizeof(state.front()));
    }
    return key;
}

const StateSequence &make_observation_sequence(
    const Task &task,
    const StateSequence &parent_sequence,
    const std::string &agent,
    EvalContext &context) {
    std::string key = sequence_cache_key("observation", agent, parent_sequence);
    auto cached = context.observations.find(key);
    if (cached != context.observations.end()) {
        return cached->second;
    }
    StateSequence observations;
    observations.reserve(parent_sequence.size());
    const bool revised = uses_revised_jp(task);
    for (const auto& state : parent_sequence) {
        // A raw observation becomes a total, possibly unknown input to the next view.
        if (revised && std::find(state.begin(), state.end(), UNSEEN_VALUE) != state.end()) {
            auto completed = state;
            std::replace(completed.begin(), completed.end(), UNSEEN_VALUE, HAVENT_SEEN_VALUE);
            observations.push_back(observe_state(task, completed, agent));
        } else {
            observations.push_back(observe_state(task, state, agent));
        }
    }
    auto [it, _inserted] = context.observations.emplace(std::move(key), std::move(observations));
    return it->second;
}

// A projection uses a fixed horizon. Fill each gap from its past sighting
// until the first contradiction, then fill the unresolved suffix backwards.
// A sighting of an unknown is still a boundary and protects blind memory.
StateSequence project(const Task& task, const StateSequence& observations, const std::string& agent) {
    const auto size = observations.size();
    StateSequence result(size, std::vector<int>(task.variables.size(), HAVENT_SEEN_VALUE));
    auto evidence = observations;
    for (std::size_t v = 0; v < task.variables.size(); ++v) {
        const auto ruled_out = [&](std::size_t t, int candidate) {
            if (candidate == HAVENT_SEEN_VALUE) return false;
            // Only the actual observation and this one candidate are available.
            evidence[t][v] = candidate;
            const bool visible = is_visible(task, evidence[t], agent, static_cast<int>(v));
            evidence[t][v] = UNSEEN_VALUE;
            return visible;
        };
        std::size_t first = 0;
        for (std::size_t q = 0; q <= size; ++q) {
            if (q < size && observations[q][v] == UNSEEN_VALUE) continue;
            if (first > 0) {
                const int past = observations[first - 1][v];
                while (first < q && !ruled_out(first, past)) result[first++][v] = past;
            }
            if (q == size) break;
            const int future = observations[q][v];
            result[q][v] = future;
            for (std::size_t t = q; t > first; --t) {
                if (ruled_out(t - 1, future)) break;
                result[t - 1][v] = future;
            }
            first = q + 1;
        }
    }
    return result;
}

const StateSequence &make_perspective_sequence(
    const Task &task,
    const StateSequence &observations,
    const StateSequence &parent_sequence,
    const std::string &agent,
    const std::string &name,
    EvalContext &context) {
    std::string key = sequence_cache_key("perspective", name, parent_sequence);
    auto cached = context.perspectives.find(key);
    if (cached != context.perspectives.end()) {
        return cached->second;
    }
    if (uses_revised_jp(task)) {
        auto row = project(task, observations, agent);
        return context.perspectives.emplace(std::move(key), std::move(row)).first->second;
    }
    StateSequence perspective;
    perspective.reserve(observations.size());
    std::vector<int> latest(task.variables.size(), HAVENT_SEEN_VALUE);
    std::vector<int> memory(task.variables.size(), UNSEEN_VALUE);
    for (std::size_t index = 0; index < observations.size(); ++index) {
        const auto &raw = parent_sequence[index];
        std::vector<int> completed;
        if (std::find(raw.begin(), raw.end(), UNSEEN_VALUE) != raw.end()) {
            completed = raw;
            std::replace(completed.begin(), completed.end(), UNSEEN_VALUE, HAVENT_SEEN_VALUE);
        }
        const auto &state = completed.empty() ? raw : completed;
        std::vector<int> corrected;
        if (!completed.empty()) corrected = observe_state(task, state, agent);
        const auto &observed = completed.empty() ? observations[index] : corrected;
        std::vector<int> local(state.size()), hypothetical;
        for (int v = 0; v < static_cast<int>(state.size()); ++v) {
            if (state[v] >= 0) latest[v] = state[v];
            // Knowledge/seeing may pass a partial observation. Belief observes
            // its completed version, preserving the raw observation for k/s.
            const int seen = observed[v];
            if (seen >= 0) {
                // Computed observers (such as gossip) may emit a local report.
                local[v] = memory[v] = seen;
                continue;
            }
            if (seen != UNSEEN_VALUE || memory[v] == HAVENT_SEEN_VALUE) memory[v] = latest[v];
            int candidate = memory[v] == UNSEEN_VALUE ? HAVENT_SEEN_VALUE : memory[v];
            if (candidate >= 0 && candidate != state[v]) {
                if (hypothetical.empty()) hypothetical = state;
                hypothetical[v] = candidate;
                if (is_visible(task, hypothetical, agent, v)) candidate = HAVENT_SEEN_VALUE;
                hypothetical[v] = state[v];
            }
            local[v] = candidate;
        }
        perspective.push_back(std::move(local));
    }
    // Both vectors influence the next belief, even when the visible row is identical.
    memory.insert(memory.end(), latest.begin(), latest.end());
    context.retrieval_memory.insert_or_assign(name, std::move(memory));
    auto [it, _inserted] = context.perspectives.emplace(std::move(key), std::move(perspective));
    return it->second;
}

std::string join_tokens(const std::vector<std::string> &tokens, std::size_t start) {
    std::string out;
    for (std::size_t i = start; i < tokens.size(); ++i) {
        if (!out.empty()) {
            out.push_back(' ');
        }
        out += tokens[i];
    }
    return out;
}

std::string observation_key(const std::string &parent_key, const std::string &agent) {
    return parent_key + "o [" + agent + "] ";
}

std::string perspective_key_from_observation_key(const std::string &key) {
    std::string out = key;
    std::string marker = "o ";
    std::size_t pos = out.rfind(marker);
    if (pos == std::string::npos) {
        throw std::runtime_error("cannot derive perspective key from observation key: " + key);
    }
    out.replace(pos, marker.size(), "f ");
    return out;
}

const StateSequence &remember_named_perspective(
    EvalContext &context,
    const std::string &key,
    const StateSequence &sequence) {
    auto cached = context.named_perspectives.find(key);
    if (cached != context.named_perspectives.end()) {
        return cached->second;
    }
    auto [it, _inserted] = context.named_perspectives.emplace(key, sequence);
    return it->second;
}

using NestingBase = std::unordered_set<std::string>;
constexpr int unbounded = std::numeric_limits<int>::max();

struct NestingStep {
    bool allowed = true;
    int remaining = unbounded;
    std::optional<NestingBase> next;

    NestingStep(const Task &task, const NestingBase *base, int budget, const std::string &agent) {
        if (base) {
            // NestingUpdate retains a suffix only if it also occurs in this base.
            allowed = base->contains(agent);
            next.emplace();
            const auto prefix = agent + "-";
            for (const auto &chain : *base) {
                if (!chain.starts_with(prefix)) continue;
                allowed = true;
                auto suffix = chain.substr(prefix.size());
                if (base->contains(suffix)) next->insert(std::move(suffix));
            }
        } else if (!task.nesting_levels.empty()) {
            auto it = task.nesting_levels.find(agent);
            allowed = budget > 0 && it != task.nesting_levels.end();
            remaining = allowed ? std::min(budget - 1, std::max(1, it->second) - 1) : 0;
        }
    }

    const NestingBase *child_base() const { return next ? &*next : nullptr; }
};

struct View {
    const StateSequence &sequence;
    std::string name;
};

View individual_view(const Task &task, const StateSequence &parent, const std::string &parent_key,
                     const std::string &agent, const std::string &mode, bool allowed, EvalContext &context) {
    if (mode != "b" && mode != "k" && mode != "s")
        throw std::runtime_error("C++ individual evaluator expects k, s, or b, got: " + mode);
    auto name = observation_key(parent_key, agent);
    if (!allowed) {
        const bool belief = mode == "b";
        if (belief) name = perspective_key_from_observation_key(name);
        // Excluded views contain one uniform row per timestamp.
        auto key = "excluded|" + std::to_string(parent.size()) + (belief ? "|b" : "|o");
        auto [entry, fresh] = context.observations.try_emplace(key);
        if (fresh) entry->second.assign(parent.size(),
            std::vector<int>(task.variables.size(), belief ? HAVENT_SEEN_VALUE : UNSEEN_VALUE));
        remember_named_perspective(context, name, entry->second);
        return {entry->second, std::move(name)};
    }
    const auto &obs = make_observation_sequence(task, parent, agent, context);
    remember_named_perspective(context, name, obs);
    if (mode != "b") return {obs, std::move(name)};
    name = perspective_key_from_observation_key(name);
    const auto &belief = make_perspective_sequence(task, obs, parent, agent, name, context);
    remember_named_perspective(context, name, belief);
    return {belief, std::move(name)};
}

Ternary evaluate_ep_query(
    const Task &task, const std::string &query, const Condition &varphi,
    const StateSequence &parent_sequence, const std::string &parent_key,
    const NestingBase *base, int budget, EvalContext &context) {
    const auto tokens = split_ws(query);
    if (tokens.size() < 3)
        throw std::runtime_error("EP query should contain at least three tokens: " + query);
    const auto expected = parse_ternary(tokens[0]);
    const auto &mode = tokens[1];
    const auto agent = strip_agent_brackets(tokens[2]);
    const auto rest = join_tokens(tokens, 3);
    const NestingStep step(task, base, budget, agent);
    const auto view = individual_view(task, parent_sequence, parent_key, agent, mode, step.allowed, context);
    Ternary actual;
    if (mode == "s" && rest.empty() && varphi.kind == ConditionKind::Ontic) {
        actual = bool_to_ternary(view.sequence.back()[varphi.var] != UNSEEN_VALUE);
    } else {
        actual = rest.empty()
            ? evaluate_condition(task, view.sequence, varphi, context)
            : evaluate_ep_query(task, rest, varphi, view.sequence, view.name, step.child_base(), step.remaining, context);
        if (mode == "s") actual = bool_to_ternary(actual != Ternary::Unknown);
    }
    return compare_ternary(expected, actual);
}

int evaluate_jp_query(
    const Task &task, const std::string &query, int variable,
    const StateSequence &parent_sequence, const std::string &parent_key,
    const NestingBase *base, int budget, EvalContext &context) {
    const auto tokens = split_ws(query);
    if (tokens.size() < 2)
        throw std::runtime_error("JP query should contain at least two tokens: " + query);
    const auto &mode = tokens[0];
    const auto agent = strip_agent_brackets(tokens[1]);
    const auto rest = join_tokens(tokens, 2);
    const NestingStep step(task, base, budget, agent);
    const auto view = individual_view(task, parent_sequence, parent_key, agent, mode, step.allowed, context);
    return rest.empty() ? view.sequence.back()[variable]
        : evaluate_jp_query(task, rest, variable, view.sequence, view.name, step.child_base(), step.remaining, context);
}

}  // namespace

Ternary evaluate_ep_formula(
    const Task &task,
    const StateSequence &state_sequence,
    const EpFormula &formula,
    EvalContext &context) {
    if (formula.kind == FormulaKind::Ep) {
        if (!formula.varphi) {
            throw std::runtime_error("EP formula is missing varphi");
        }
        return evaluate_ep_query(task, formula.query, *formula.varphi, state_sequence, "",
                                 task.nesting_base ? &*task.nesting_base : nullptr, unbounded, context);
    }
    throw std::runtime_error("JP formulas are not implemented in the C++ evaluator yet");
}

int evaluate_jp_formula(
    const Task &task,
    const StateSequence &state_sequence,
    const EpFormula &formula,
    EvalContext &context) {
    if (formula.kind != FormulaKind::Jp) {
        throw std::runtime_error("expected a JP formula");
    }
    return evaluate_jp_query(task, formula.query, formula.variable, state_sequence, "",
                             task.nesting_base ? &*task.nesting_base : nullptr, unbounded, context);
}

Ternary evaluate_condition(
    const Task &task,
    const StateSequence &state_sequence,
    const Condition &condition,
    EvalContext &context) {
    if (state_sequence.empty()) {
        throw std::runtime_error("cannot evaluate condition on an empty state sequence");
    }
    if (condition.kind == ConditionKind::Ontic) {
        return compare_operand(task, state_sequence.back(), condition, condition.var, state_sequence.back()[condition.var]);
    }
    if (!condition.epistemic) {
        throw std::runtime_error("epistemic condition is missing formula");
    }
    if (condition.epistemic->kind == FormulaKind::Jp) {
        int lhs = evaluate_jp_formula(task, state_sequence, *condition.epistemic, context);
        return compare_operand(task, state_sequence.back(), condition, condition.epistemic->variable, lhs);
    }
    Ternary actual = evaluate_ep_formula(task, state_sequence, *condition.epistemic, context);
    switch (condition.op) {
        case Op::Equal: return bool_to_ternary(actual == condition.target_ternary);
        case Op::NotEqual: return bool_to_ternary(actual != condition.target_ternary);
        default:
            throw std::runtime_error("epistemic conditions only support equal/not_equal comparisons");
    }
}

bool is_condition_true(
    const Task &task,
    const StateSequence &state_sequence,
    const Condition &condition,
    EvalContext &context) {
    return evaluate_condition(task, state_sequence, condition, context) == Ternary::True;
}
