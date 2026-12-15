#include "model.hpp"
#include "intern.hpp"

#include <algorithm>
#include <iostream>
#include <stdexcept>

using namespace gjp;

namespace {
void check(bool ok, const char* reason) {
    if (!ok) throw std::logic_error(reason);
}

void check_interning() {
    struct ConstantHash { std::size_t operator()(const World&) const { return 3; } };
    detail::InternPool<World, ConstantHash> pool;
    detail::Bitmap bitmap;
    for (Value i = 0; i < 140; ++i) {
        auto id = pool.intern(World{i});
        check(id == static_cast<unsigned>(i) && bitmap.insert(id), "dense distinct IDs across collisions");
    }
    for (Value i = 139; i >= 0; --i) {
        const auto id = pool.intern(World{i});
        check(pool[id] == World{i} && !bitmap.insert(id), "exact lookup after rehash");
    }
}

World reference(const Model& m, const std::vector<World>& path, const std::vector<int>& group) {
    const int now = static_cast<int>(path.size()) - 1;
    World output(path.back().size(), unknown);
    for (int v = 0; v < static_cast<int>(output.size()); ++v) {
        const auto sees = [&](const World& s) {
            return std::any_of(group.begin(), group.end(), [&](int a) { return m.visible(s, a, v); });
        };
        int observed = now;
        while (observed >= 0 && !sees(path[observed])) --observed;
        if (observed < 0) continue;
        Value value = unknown;
        for (int t = observed; t >= 0 && value == unknown; --t) value = path[t][v];
        for (int t = observed + 1; t <= now && value == unknown; ++t) value = path[t][v];
        World hypothetical = path.back();
        hypothetical[v] = value;
        if (value == path.back()[v] || !sees(hypothetical)) output[v] = value;
    }
    return output;
}

void check_projections() {
    Model m;
    m.variables = {"x", "y"};
    m.agents = {"a", "b"};
    m.visible = [](const World& s, int a, int v) {
        return a == 0 ? s[0] == 0 || s[1] == 1 : s[v] == unknown;
    };
    std::vector<World> states;
    for (Value x : {unknown, 0, 1})
        for (Value y : {unknown, 0, 1}) states.push_back({x, y});
    const std::vector<std::vector<int>> groups{{0}, {1}, {0, 1}};
    for (const auto& first : states) {
        m.initial = first;
        Engine e(m);
        for (const auto& second : states) {
            auto h2 = e.extend(e.initial(), second);
            for (const auto& third : states) {
                auto h3 = e.extend(h2, third);
                for (const auto& g : groups) {
                    auto p = e.project(h3, g);
                    check(e.last(p) == reference(m, {first, second, third}, g), "direct projection definition");
                    auto first_view = reference(m, {first}, g);
                    auto second_view = reference(m, {first, second}, g);
                    auto third_view = e.last(p);
                    for (const auto& inner : groups)
                        check(e.last(e.project(p, inner)) == reference(m, {first_view, second_view, third_view}, inner),
                              "nested projection definition");
                }
            }
        }
    }
}

Formula equals(int var, int value, std::vector<Layer> layers = {}) {
    Formula f;
    f.layers = std::move(layers);
    f.atom.variable = var;
    f.atom.value = value;
    return f;
}

void check_modal_evaluation() {
    Model m;
    m.variables = {"open", "x", "y"};
    m.agents = {"a", "b"};
    m.initial = {1, 1, 1};
    m.visible = [](const World& s, int, int v) { return v == 0 || s[0] == 1; };
    Engine e(m);
    auto h = e.extend(e.initial(), {0, 0, 0});
    check(e.holds(h, equals(1, 1, {{Op::Common, Sign::Positive, {1, 0, 0}}})), "false common belief");
    auto scalar = equals(1, 0, {{Op::Belief, Sign::Positive, {0}}});
    scalar.atom.rhs_variable = 2;
    check(e.holds(h, scalar), "inner comparison uses both projected values");
    scalar.rhs_in_world = true;
    check(!e.holds(h, scalar), "scalar @jp uses the real RHS variable");

    m.visible = [](const World&, int a, int) { return a == 0; };
    Engine other(m);
    auto f = equals(1, 1, {{Op::Uniform, Sign::Unknown, {1, 0}}});
    check(other.holds(other.initial(), f), "uniform unknown sign");
    f.layers.front() = {Op::Distributed, Sign::Negative, {1, 0}};
    check(other.evaluate(other.initial(), f) == Truth::False, "distributed negative sign");
    f.negate_target = true;
    check(other.holds(other.initial(), f), "outer inequality");
    f.layers = {{Op::Belief, Sign::Positive, {1}}};
    f.negate_target = false;
    f.atom.test_missing = true;
    check(other.holds(other.initial(), f), "explicit jp.none test");
    f.atom.cmp = Compare::Ne;
    check(!other.holds(other.initial(), f), "explicit jp.none inequality");

    // The Number example gives A and B different justified values, and a
    // common-belief fixed point containing several projected histories.
    Model number;
    number.variables = {"peek a", "peek b", "number"};
    number.agents = {"a", "b"};
    number.initial = {0, 0, 2};
    number.visible = [](const World& s, int a, int v) { return v < 2 || s[a] == 1; };
    Engine n(number);
    auto path = n.initial();
    for (const World& state : std::vector<World>{{1,0,2}, {0,0,2}, {0,0,1}, {0,1,1}})
        path = n.extend(path, state);
    const Layer common{Op::Common, Sign::Positive, {0, 1}};
    for (int agent : {0, 1}) {
        auto nested = equals(2, 2 - agent, {{Op::Belief, Sign::Positive, {agent}}, common});
        check(n.holds(path, nested), "nested common belief from each agent's history");
    }
    auto upper_bound = equals(2, 3, {common});
    upper_bound.atom.cmp = Compare::Lt;
    check(n.holds(path, upper_bound), "all histories satisfy the common upper bound");
    check(n.holds(path, equals(2, 1, {{Op::Distributed, Sign::Positive, {0, 1}}})),
          "distributed group pools its latest observation");
}

Action transition(std::string name, int from, int to) {
    return {std::move(name), [from](Engine& e, History h) { return e.last(h)[0] == from; },
            [to](Engine& e, History h) {
                World next = e.last(h);
                next[0] = to;
                return next;
            }};
}

void check_search() {
    Model m;
    m.variables = {"phase", "secret"};
    m.agents = {"a"};
    m.initial = {0, 1};
    m.visible = [](const World& s, int, int v) { return v == 0 || s[0] == 1; };
    m.actions = {transition("a-miss", 0, 2), transition("a-miss-alias", 0, 2),
                 transition("b-see", 0, 1), transition("after-miss", 2, 3), transition("after-see", 1, 3)};
    auto finish = transition("finish", 3, 4);
    const auto knows = equals(1, 1, {{Op::Belief, Sign::Positive, {0}}});
    finish.enabled = [knows](Engine& e, History h) { return e.last(h)[0] == 3 && e.holds(h, knows); };
    m.actions.push_back(finish);
    m.goals = {equals(0, 4)};
    const std::vector<std::string> plan{"b-see", "after-see", "finish"};
    for (const std::string search : {"bfs", "bfsdc", "greedy"}) {
        Options options;
        options.search = search;
        options.max_depth = 3;
        Engine e(m, options);
        const auto outcome = e.solve();
        check(outcome.status == "SUCC" && outcome.plan == plan, "distinct histories with equal final world");
        check((outcome.pruned > 0) == (search != "bfs"), "duplicate sibling histories pruned");
        check(e.replay(plan).status == "SUCC", "plan replay");
        check(e.replay({"a-miss", "after-miss", "finish"}).status == "INVALID", "failed precondition");
        check(e.replay({}).status == "INVALID", "unmet goal on empty replay");
    }
    Options options;
    options.max_depth = 2;
    check(Engine(m, options).solve().status == "DEPTH_LIMIT", "depth cutoff");
    options.seconds = 0;
    check(Engine(m, options).solve().status == "TIMEOUT", "time cutoff");
    m.current_world_sufficient = true;
    m.actions = {transition("stay", 0, 0)};
    check(Engine(m).solve().status == "UNSOLVED", "world-sufficient cyclic search exhausts");
}

void check_bounded_greedy_reopen() {
    Model m;
    m.variables = {"stage", "ready"};
    m.agents = {"a"};
    m.visible = [](const World&, int, int) { return true; };
    m.current_world_sufficient = true;
    m.initial = {0, 0};
    const auto move = [](std::string name, int from, int to, int ready) {
        auto action = transition(std::move(name), from, to);
        action.apply = [to, ready](Engine&, History) { return World{to, ready}; };
        return action;
    };
    // The long branch satisfies the ready goal throughout. Greedy visits the
    // merge at the depth cutoff before considering the shorter branch.
    m.actions = {move("long1", 0, 1, 1), move("long2", 1, 3, 1),
                 move("long3", 3, 4, 1), move("long4", 4, 5, 1),
                 move("short1", 0, 2, 0), move("short2", 2, 5, 1),
                 move("finish", 5, 6, 1)};
    m.goals = {equals(0, 6), equals(1, 1)};
    Options bounded;
    bounded.search = "greedy";
    bounded.max_depth = 4;
    auto result = Engine(m, bounded).solve();
    check(result.status == "SUCC" && result.plan == std::vector<std::string>{"short1", "short2", "finish"},
          "bounded greedy reopens at smaller depth");
}

void check_stutters() {
    Model m;
    m.variables = {"open", "x"};
    m.agents = {"a", "b"};
    m.initial = {1, 1};
    m.visible = [](const World& s, int, int v) { return v == 0 || s[0] == 1; };
    m.actions = {transition("stay", 1, 1)};
    m.goals = {equals(1, 0, {{Op::Uniform, Sign::Positive, {0, 1}},
                             {Op::Common, Sign::Positive, {0, 1}}})};
    m.stutter_invariant = true;
    Options options;
    options.max_depth = 2;
    Engine e(m, options);
    auto r = e.solve();
    check(r.status == "UNSOLVED" && r.generated == 1 && r.pruned == 1, "immediate stutter pruning");
    const auto h = e.extend(e.initial(), {0, 0});
    const auto duplicate = e.extend(h, {0, 0});
    const auto next = e.extend(h, {1, 0});
    const auto next_via_stutter = e.extend(duplicate, {1, 0});
    check(e.evaluate(h, m.goals[0]) == e.evaluate(duplicate, m.goals[0]) &&
          e.evaluate(next, m.goals[0]) == e.evaluate(next_via_stutter, m.goals[0]),
          "nested queries and suffixes agree after a complete state repeats");
    options.search = "bfs";
    check(Engine(m, options).solve().status == "DEPTH_LIMIT", "plain BFS retains stutters");
    m.goals = {equals(1, 1)};
    const std::vector<std::string> plan{"stay", "stay"};
    check(Engine(m).replay(plan).plan == plan, "validation retains all repeated actions");
    options.search = "bfsdc";
    m.stutter_invariant = false;
    auto finish = transition("finish", 1, 2);
    finish.enabled = [](Engine& engine, History h) { return h != engine.initial(); };
    m.actions.push_back(finish);
    m.goals = {equals(0, 2)};
    check(Engine(m, options).solve().plan == std::vector<std::string>{"stay", "finish"},
          "arbitrary callbacks must explicitly opt into stutter pruning");
}
} // namespace

int main() {
    try {
        check_interning();
        check_projections();
        check_modal_evaluation();
        check_search();
        check_bounded_greedy_reopen();
        check_stutters();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
