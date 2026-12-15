#include "model.hpp"
#include "intern.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <deque>
#include <numeric>
#include <set>
#include <stdexcept>
#include <unordered_map>
#if defined(__linux__) || defined(__APPLE__)
#include <sys/resource.h>
#endif

namespace gjp {
namespace {
using detail::Index;
using Clock = std::chrono::steady_clock;

std::uint64_t pair_key(Index a, Index b) {
    return (std::uint64_t(a) << 32) | b;
}

struct KeyHash {
    std::size_t operator()(std::uint64_t key) const { return detail::mix(key); }
};

struct StepHash {
    std::size_t operator()(const std::array<Index, 4>& v) const {
        return detail::mix(pair_key(v[0], v[1]) ^ detail::mix(pair_key(v[2], v[3])));
    }
};

bool missing(Value x) { return x == unknown || x == unseen; }

Truth signed_truth(Sign sign, Truth value) {
    if (sign == Sign::Positive) return value;
    if (sign == Sign::NotTrue) return value == Truth::True ? Truth::False : Truth::True;
    if (sign == Sign::Unknown) return value == Truth::Unknown ? Truth::True : Truth::False;
    if (value == Truth::Unknown) return value;
    return value == Truth::True ? Truth::False : Truth::True;
}

Truth atom_truth(const Atom& atom, const World& state, const World& rhs_state) {
    const auto lhs = state.at(atom.variable);
    if (atom.test_missing) {
        if (atom.cmp != Compare::Eq && atom.cmp != Compare::Ne)
            throw std::invalid_argument("jp.none supports only equality or inequality");
        return (missing(lhs) == (atom.cmp == Compare::Eq)) ? Truth::True : Truth::False;
    }
    const auto rhs = atom.rhs_variable < 0 ? atom.value : rhs_state.at(atom.rhs_variable);
    if (missing(lhs) || missing(rhs)) return Truth::Unknown;
    bool result;
    switch (atom.cmp) {
    case Compare::Eq: result = lhs == rhs; break;
    case Compare::Ne: result = lhs != rhs; break;
    case Compare::Lt: result = lhs < rhs; break;
    case Compare::Le: result = lhs <= rhs; break;
    case Compare::Gt: result = lhs > rhs; break;
    case Compare::Ge: result = lhs >= rhs; break;
    default: throw std::invalid_argument("Unknown atom comparison");
    }
    return result ? Truth::True : Truth::False;
}

bool accepted(const Formula& f, Truth value) {
    return (value == f.target) != f.negate_target;
}

std::size_t peak_rss_kib() {
#if defined(__linux__) || defined(__APPLE__)
    struct rusage data {};
    if (getrusage(RUSAGE_SELF, &data) == 0) {
#if defined(__APPLE__)
        return static_cast<std::size_t>(data.ru_maxrss) / 1024;
#else
        return static_cast<std::size_t>(data.ru_maxrss);
#endif
    }
#endif
    return 0;
}

struct Limit { const char* status; };
}

struct Engine::Impl {
    const Model& model;
    Options options;
    detail::InternPool<World, detail::SequenceHash<World>> worlds;
    // 0 is the empty history. A packed pair uniquely names its complete prefix
    // and the final world, including hidden event/evidence variables.
    detail::InternPool<std::uint64_t, KeyHash> histories;
    detail::InternPool<std::vector<int>, detail::SequenceHash<std::vector<int>>> groups;
    std::vector<Index> latest;  // latest concrete parent value of each variable
    std::vector<Index> singletons, action_order;
    std::unordered_map<std::string, Index> action_ids;
    Index root, never_seen;

    struct View { History history; Index memory; };
    struct Step { Index output; Index memory; };
    std::unordered_map<std::uint64_t, View, KeyHash> projections;
    std::unordered_map<std::array<Index, 4>, Step, StepHash> steps;
    std::unordered_map<std::uint64_t, std::vector<History>, KeyHash> closures;
    std::uint64_t common_computations = 0, ticks = 0;
    Clock::time_point started, next_memory;
    bool running = false;

    Impl(const Model& m, Options o) : model(m), options(std::move(o)) {
        if (m.initial.size() != m.variables.size() || !m.visible)
            throw std::invalid_argument("Inconsistent group model or missing visibility callback");
        if (options.seconds < 0 || options.max_depth < -1)
            throw std::invalid_argument("Negative search bound");
        const auto bottom = worlds.intern(World(m.initial.size(), unknown));
        never_seen = worlds.intern(World(m.initial.size(), unseen));
        histories.intern(pair_key(detail::empty_slot, detail::empty_slot));
        latest.push_back(bottom);
        root = append(0, worlds.intern(m.initial));
        for (std::size_t a = 0; a < m.agents.size(); ++a)
            singletons.push_back(groups.intern(std::vector<int>{static_cast<int>(a)}));
        action_order.resize(m.actions.size());
        std::iota(action_order.begin(), action_order.end(), 0);
        for (Index i : action_order) {
            if (!action_ids.emplace(m.actions[i].name, i).second)
                throw std::invalid_argument("Duplicate action: " + m.actions[i].name);
        }
        std::sort(action_order.begin(), action_order.end(), [&](Index a, Index b) {
            return m.actions[a].name < m.actions[b].name;
        });
    }

    void start() {
        started = next_memory = Clock::now();
        ticks = common_computations = 0;
        running = true;
    }

    void poll(bool force = false) {
        if (!running || (!force && (++ticks & 127) != 0)) return;
        const auto now = Clock::now();
        if (std::chrono::duration<double>(now - started).count() >= options.seconds)
            throw Limit{"TIMEOUT"};
        if (now >= next_memory || force) {
            if (peak_rss_kib() > options.memory_mib * 1024ULL) throw Limit{"MEMORYOUT"};
            next_memory = now + std::chrono::milliseconds(30);
        }
    }

    Index group(const std::vector<int>& members) {
        if (members.empty()) throw std::invalid_argument("An epistemic group cannot be empty");
        for (int a : members)
            if (a < 0 || std::size_t(a) >= singletons.size())
                throw std::invalid_argument("Unknown agent in group");
        if (members.size() == 1) return singletons[members.front()];
        if (std::adjacent_find(members.begin(), members.end(), std::greater_equal<int>()) == members.end())
            return groups.intern(members);
        auto canonical = members;
        std::sort(canonical.begin(), canonical.end());
        canonical.erase(std::unique(canonical.begin(), canonical.end()), canonical.end());
        return groups.intern(std::move(canonical));
    }

    Index parent(History h) const { return static_cast<Index>(histories[h] >> 32); }
    Index world(History h) const { return static_cast<Index>(histories[h]); }

    History append(History prefix, Index w) {
        const auto result = histories.intern(pair_key(prefix, w));
        if (result < latest.size()) return result;
        const auto& current = worlds[w];
        Index latest_id = w;
        if (std::any_of(current.begin(), current.end(), missing)) {
            const auto& prior = worlds[latest.at(prefix)];
            World updated = current;
            for (std::size_t v = 0; v < updated.size(); ++v)
                if (missing(updated[v])) updated[v] = prior[v];
            latest_id = worlds.intern(std::move(updated));
        }
        latest.push_back(latest_id);
        return result;
    }

    bool visible(const World& state, Index g, int variable) const {
        for (int a : groups[g])
            if (model.visible(state, a, variable)) return true;
        return false;
    }

    Step project_step(Index world_id, Index recent_id, Index memory_id, Index g) {
        // Applying the retrieval rule at one timestamp needs only these four
        // interned values. Equivalent inputs share the result across prefixes.
        const std::array<Index, 4> key{world_id, recent_id, memory_id, g};
        const auto found = steps.find(key);
        if (found != steps.end()) return found->second;
        const auto& raw = worlds[world_id];
        World completed;
        if (std::find(raw.begin(), raw.end(), unseen) != raw.end()) {
            completed = raw;
            std::replace(completed.begin(), completed.end(), unseen, unknown);
        }
        const auto& state = completed.empty() ? raw : completed;
        const auto& recent = worlds[recent_id];
        World memory = worlds[memory_id], out(state.size()), hypothetical;
        for (std::size_t v = 0; v < state.size(); ++v) {
            const auto index = static_cast<int>(v);
            const bool observed = visible(state, g, index);
            if (observed || memory[v] == unknown) memory[v] = recent[v];
            auto value = memory[v] == unseen ? unknown : memory[v];
            // Counterfactual rejection changes the output, never the memory.
            if (value != unknown && value != state[v]) {
                if (hypothetical.empty()) hypothetical = state;
                hypothetical[v] = value;
                if (visible(hypothetical, g, index)) value = unknown;
                hypothetical[v] = state[v];
            }
            out[v] = value;
        }
        const Step step{worlds.intern(std::move(out)), worlds.intern(std::move(memory))};
        steps.emplace(key, step);
        return step;
    }

    History project(History h, Index g) {
        if (h == 0) throw std::invalid_argument("Cannot project an empty history");
        const auto key = pair_key(h, g);
        const auto found = projections.find(key);
        if (found != projections.end()) return found->second.history;
        // An iterative walk also handles long replay paths without recursion.
        std::vector<History> suffix;
        View preceding{0, never_seen};
        do {
            poll();
            suffix.push_back(h);
            h = parent(h);
            auto known = projections.find(pair_key(h, g));
            if (known != projections.end()) {
                preceding = known->second;
                break;
            }
        } while (h);
        for (auto i = suffix.rbegin(); i != suffix.rend(); ++i) {
            poll();
            auto step = project_step(world(*i), latest[*i], preceding.memory, g);
            preceding = {append(preceding.history, step.output), step.memory};
            projections.emplace(pair_key(*i, g), preceding);
        }
        return preceding.history;
    }

    std::vector<History> everyone(const std::vector<History>& parents, Index g) {
        std::vector<History> next;
        for (auto h : parents)
            for (int a : groups[g]) {
                poll();
                next.push_back(project(h, singletons[a]));
            }
        std::sort(next.begin(), next.end());
        next.erase(std::unique(next.begin(), next.end()), next.end());
        return next;
    }

    const std::vector<History>& common(History h, Index g) {
        const auto key = pair_key(h, g);
        auto hit = closures.find(key);
        if (hit != closures.end()) return hit->second;
        ++common_computations;
        std::vector<History> current{h};
        std::set<std::vector<History>> seen;
        while (seen.insert(current).second) {
            auto next = everyone(current, g);
            if (next == current)
                return closures.emplace(key, std::move(current)).first->second;
            current = std::move(next);
        }
        throw std::domain_error("Common belief cycles under these observation rules");
    }

    Truth eval(History h, const Formula& f, std::size_t layer, const World& actual) {
        poll();
        if (layer == f.layers.size()) {
            const World& state = worlds[world(h)];
            return atom_truth(f.atom, state, f.rhs_in_world ? actual : state);
        }
        const auto& op = f.layers[layer];
        const auto g = group(op.members);
        auto value = Truth::True;
        if (op.op == Op::Belief || op.op == Op::Distributed) {
            if (op.op == Op::Belief && groups[g].size() != 1)
                throw std::invalid_argument("Individual belief requires exactly one agent");
            value = eval(project(h, g), f, layer + 1, actual);
        } else if (op.op == Op::Uniform) {
            for (History child : everyone({h}, g))
                value = std::min(value, eval(child, f, layer + 1, actual));
        } else if (op.op == Op::Common) {
            for (History child : common(h, g))
                value = std::min(value, eval(child, f, layer + 1, actual));
        } else {
            throw std::invalid_argument("Unsupported modal operator");
        }
        return signed_truth(op.sign, value);
    }
};

Engine::Engine(const Model& m, Options o) : impl(std::make_unique<Impl>(m, std::move(o))) {}
Engine::~Engine() = default;
History Engine::initial() const { return impl->root; }
const World& Engine::last(History h) const { return impl->worlds[impl->world(h)]; }
History Engine::extend(History h, const World& w) {
    if (!h || h >= impl->histories.size() || w.size() != impl->model.initial.size())
        throw std::invalid_argument("Invalid history prefix or successor width");
    return impl->append(h, impl->worlds.intern(w));
}
History Engine::project(History h, const std::vector<int>& members) {
    return impl->project(h, impl->group(members));
}
Truth Engine::evaluate(History h, const Formula& f) { return impl->eval(h, f, 0, last(h)); }
bool Engine::holds(History h, const Formula& f) { return accepted(f, evaluate(h, f)); }

Result Engine::solve() {
    Result result;
    auto& p = *impl;
    const bool greedy = p.options.search == "greedy";
    const bool deduplicate = p.options.search != "bfs";
    if (!greedy && p.options.search != "bfs" && p.options.search != "bfsdc")
        throw std::invalid_argument("Expected bfs, bfsdc, or greedy");
    p.start();
    try {
        p.poll(true);
        struct Node { History history; Index parent, action; int depth; };
        std::vector<Node> nodes{{initial(), 0, 0, 0}};
        const auto unmet = [&](History h) {
            std::size_t count = 0;
            for (const auto& goal : p.model.goals) {
                if (!holds(h, goal)) {
                    ++count;
                    if (!greedy) break;
                }
            }
            return count;
        };
        detail::Bitmap discovered;
        const auto state_key = [&](History h) { return p.model.current_world_sufficient ? p.world(h) : h; };
        // A depth-bounded greedy search can reach a world again by a shorter
        // path. Reopen it with the larger remaining depth budget.
        const bool reopen = greedy && p.options.max_depth >= 0 && p.model.current_world_sufficient;
        std::vector<int> shallowest;
        const auto discover = [&](Index key, int depth) {
            bool fresh = discovered.insert(key);
            if (!reopen) return fresh;
            if (shallowest.size() <= key) shallowest.resize(std::size_t(key) + 1);
            if (!fresh && shallowest[key] <= depth) return false;
            shallowest[key] = depth;
            return true;
        };
        if (deduplicate) discover(state_key(initial()), 0);
        std::vector<std::deque<Index>> buckets(greedy ? p.model.goals.size() + 1 : 0);
        std::size_t head = 0, best = unmet(initial());
        if (greedy) buckets[best].push_back(0);
        result.generated = 1;
        bool cutoff = false;
        Index goal_id = best == 0 ? 0 : detail::empty_slot;
        while (goal_id == detail::empty_slot) {
            p.poll();
            Index id;
            if (greedy) {
                while (best < buckets.size() && buckets[best].empty()) ++best;
                if (best == buckets.size()) break;
                id = buckets[best].front();
                buckets[best].pop_front();
                if (best == 0) { goal_id = id; break; }
            } else {
                if (head == nodes.size()) break;
                id = static_cast<Index>(head++);
            }
            const Node node = nodes[id];
            if (reopen && node.depth > shallowest[state_key(node.history)]) continue;
            if (p.options.max_depth >= 0 && node.depth >= p.options.max_depth) {
                cutoff = true;
                continue;
            }
            ++result.expanded;
            for (Index action_id : p.action_order) {
                p.poll();
                const auto& a = p.model.actions[action_id];
                if (a.enabled && !a.enabled(*this, node.history)) continue;
                auto world = a.apply(*this, node.history);
                if (!world) continue;
                if (world->size() != p.model.initial.size())
                    throw std::invalid_argument("Invalid successor width");
                const auto w = p.worlds.intern(std::move(*world));
                const auto child_depth = node.depth + 1;
                // Repeating a complete world leaves each observation, latest
                // value and retrieval memory unchanged. Its projections also
                // stutter, including those reached through common closure.
                if (deduplicate && p.model.stutter_invariant && w == p.world(node.history)) {
                    ++result.pruned;
                    continue;
                }
                if (deduplicate && p.model.current_world_sufficient && !discover(w, child_depth)) {
                    ++result.pruned;
                    continue;
                }
                const auto h = p.append(node.history, w);
                if (deduplicate && !p.model.current_world_sufficient && !discover(h, child_depth)) {
                    ++result.pruned;
                    continue;
                }
                if (nodes.size() >= detail::empty_slot)
                    throw Limit{"MEMORYOUT"};
                const auto child = static_cast<Index>(nodes.size());
                nodes.push_back({h, id, action_id, child_depth});
                ++result.generated;
                const auto rank = unmet(h);
                if (greedy) {
                    buckets[rank].push_back(child);
                    best = std::min(rank, best);
                } else if (rank == 0) {
                    goal_id = child;
                    break;
                }
            }
        }
        if (goal_id != detail::empty_slot) {
            for (auto id = goal_id; id != 0; id = nodes[id].parent)
                result.plan.push_back(p.model.actions[nodes[id].action].name);
            std::reverse(result.plan.begin(), result.plan.end());
            for (const auto& goal : p.model.goals) {
                auto v = evaluate(nodes[goal_id].history, goal);
                result.goal_values.push_back(v);
                result.goal_results.push_back(accepted(goal, v));
            }
            result.status = "SUCC";
        } else {
            result.status = cutoff ? "DEPTH_LIMIT" : "UNSOLVED";
        }
        p.poll(true);
    } catch (const Limit& limit) { result.status = limit.status; }
      catch (const std::bad_alloc&) { result.status = "MEMORYOUT"; }
    p.running = false;
    result.common_computations = p.common_computations;
    if (result.status != "SUCC") result.plan.clear();
    return result;
}

Result Engine::replay(const std::vector<std::string>& plan) {
    auto& p = *impl;
    Result result;
    result.status = "INVALID";
    result.generated = 1;
    p.start();
    try {
        p.poll(true);
        History h = initial();
        bool legal = true;
        for (const auto& name : plan) {
            p.poll();
            auto i = p.action_ids.find(name);
            ++result.expanded;
            if (i == p.action_ids.end()) { legal = false; break; }
            const auto& action = p.model.actions[i->second];
            if (action.enabled && !action.enabled(*this, h)) { legal = false; break; }
            auto next = action.apply(*this, h);
            if (!next) { legal = false; break; }
            h = extend(h, *next);
            ++result.generated;
        }
        if (legal) {
            bool valid = true;
            for (const auto& goal : p.model.goals) {
                auto value = evaluate(h, goal);
                result.goal_values.push_back(value);
                result.goal_results.push_back(accepted(goal, value));
                valid = valid && result.goal_results.back();
            }
            if (valid) { result.status = "SUCC"; result.plan = plan; }
        }
        p.poll(true);
    } catch (const Limit& limit) { result.status = limit.status; }
      catch (const std::bad_alloc&) { result.status = "MEMORYOUT"; }
    p.running = false;
    result.common_computations = p.common_computations;
    if (result.status != "SUCC") result.plan.clear();
    return result;
}
} // namespace gjp
