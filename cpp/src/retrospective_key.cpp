#include "jpm/duplicate_key.hpp"

#include <algorithm>
#include <map>
#include <sstream>

namespace {
using Symbol = std::vector<int>;

// Append distinct symbols in reverse order of their last occurrence. Rank
// them locally so deeper profiles never need to copy earlier alphabets.
Symbol profile(const StateSequence& observations, int depth) {
    StateSequence word;
    std::unique_copy(observations.begin(), observations.end(), std::back_inserter(word));
    Symbol result{depth};
    while (depth-- > 0) {
        std::map<Symbol, int> ranks;
        Symbol ids(word.size());
        const auto count_index = result.size();
        result.push_back(0);
        for (auto i = word.size(); i-- > 0;) {
            auto [entry, fresh] = ranks.try_emplace(word[i], static_cast<int>(ranks.size()));
            ids[i] = entry->second;
            if (fresh) {
                ++result[count_index];
                result.push_back(static_cast<int>(word[i].size()));
                result.insert(result.end(), word[i].begin(), word[i].end());
            }
        }
        if (depth == 0 || ranks.size() == word.size()) break;

        // At each intermediate position we need both directions. A separator
        // outside the rank alphabet distinguishes the two orders.
        const auto touch = [](Symbol& order, int id) {
            std::erase(order, id);
            order.push_back(id);
        };
        Symbol order;
        for (std::size_t i = 0; i < ids.size(); ++i) {
            touch(order, ids[i]);
            word[i] = order;
        }
        order.clear();
        for (auto i = ids.size(); i-- > 0;) {
            touch(order, ids[i]);
            word[i].push_back(-1);
            word[i].insert(word[i].end(), order.begin(), order.end());
        }
    }
    return result;
}

bool public_chain(const Task& task, const EvalContext& context) {
    if (task.nesting_base || !task.nesting_levels.empty() ||
        (task.visibility_model != "native_coin" && task.visibility_model != "thief")) return false;
    for (const auto& [name, _] : context.named_perspectives) {
        const auto last_belief = name.rfind("f [");
        if (last_belief != std::string::npos && name.find("o [") < last_belief) return false;
    }
    return true;
}
}  // namespace

// The latest values are already in the key. Only remember observations that
// can change a nested answer when a future sighting fills an earlier gap.
void retain_retrospective_history(const Task& task, EvalContext& context) {
    auto& memory = context.retrieval_memory;
    memory.clear();
    const auto& rows = context.named_perspectives;
    if (public_chain(task, context)) {
        for (const auto& [name, row] : rows) {
            auto pos = name.rfind("f [");
            if (pos == std::string::npos || pos == 0 || name.find("o [") != std::string::npos) continue;
            auto observation = name;
            observation[pos] = 'o';
            const auto& evidence = rows.at(observation);
            for (std::size_t v = 0; v < row.back().size(); ++v) {
                if (row.back()[v] == HAVENT_SEEN_VALUE &&
                    std::any_of(evidence.rbegin(), evidence.rend(),
                                [v](const auto& state) { return state[v] != UNSEEN_VALUE; }))
                    memory[name].push_back(static_cast<int>(v));
            }
        }
        return;
    }

    std::map<std::string, int> required;
    for (const auto& [name, _] : rows) {
        std::istringstream query(name);
        std::string op, agent, prefix;
        std::vector<std::string> beliefs;
        while (query >> op >> agent) {
            prefix += op + " " + agent + " ";
            if (op == "f") beliefs.push_back(prefix);
        }
        for (std::size_t i = 0; i + 1 < beliefs.size(); ++i) {
            auto obs = beliefs[i];
            obs[obs.rfind("f [")] = 'o';
            if (!rows.contains(obs)) break;  // Masked by the nesting base.
            const auto& last = rows.at(beliefs[i]).back();
            if (std::find(last.begin(), last.end(), HAVENT_SEEN_VALUE) == last.end()) continue;
            required[obs] = std::max(required[obs], static_cast<int>(beliefs.size() - i));
            break;
        }
    }
    for (const auto& [name, depth] : required)
        memory.emplace(name, profile(rows.at(name), depth));
}
