#include "jpm/evaluator.hpp"
#include "jpm/duplicate_key.hpp"
#include "jpm/individual_replay.hpp"
#include "jpm/visibility.hpp"

#include <iostream>
#include <stdexcept>

namespace {
void require(bool ok, const char* message) {
    if (!ok) throw std::logic_error(message);
}

bool observes(const Task&, const std::vector<int>& s, const std::string& agent, const Variable& var) {
    return var.name == "phase" || s[0] == 0 || (s[0] == 1 && agent == "a" && s[1] == 1);
}

int read(const Task& t, const StateSequence& path, std::string query, EvalContext& context) {
    EpFormula f;
    f.kind = FormulaKind::Jp;
    f.variable = 1;
    f.query = std::move(query);
    return evaluate_jp_formula(t, path, f, context);
}

void check() {
    VisibilityModelRegistration observer("individual-test", observes);
    Task t;
    t.visibility_model = "individual-test";
    t.variables.resize(2);
    t.variables[0].name = "phase";
    t.variables[1].name = "x";
    t.variables[0].type = t.variables[1].type = VarType::Integer;
    t.variables[0].values = {"0", "1", "2"};
    t.variables[1].values = {"1", "2"};
    // A and B see identical actual rows but only A would see a stale 1 in
    // phase 1. Its rejected value returns when it is compatible in phase 2.
    StateSequence path{{0, 1}, {1, 0}, {2, 0}};
    EvalContext context;
    require(read(t, path, "b [a]", context) == 1, "counterfactual keeps retrieval memory");
    require(context.named_perspectives.at("f [a] ")[1][1] == HAVENT_SEEN_VALUE, "counterfactual rejection");
    require(read(t, path, "b [b]", context) == 1 &&
            context.named_perspectives.at("f [b] ")[1][1] == 1, "observer-sensitive perspective cache");
    require(read(t, path, "k [a]", context) == UNSEEN_VALUE, "knowledge uses the raw observation");
    require(read(t, path, "s [a]", context) == UNSEEN_VALUE, "seeing uses the raw observation");

    // Both prefixes currently hide x. Only one has a remembered value which
    // can reappear in phase 2. A future action reads that belief in an effect.
    auto query = std::make_shared<EpFormula>();
    query->kind = FormulaKind::Jp;
    query->query = "b [a]";
    query->variable = 1;
    Effect effect;
    effect.update = UpdateKind::Epistemic;
    effect.epistemic = query;
    t.actions.push_back({"relay", {}, {effect}, false, 0});
    EvalContext remembered, unseen;
    const DuplicateKey key_for(t);
    const auto remembered_key = key_for({{0, 1}, {1, 0}}, remembered);
    const auto unseen_key = key_for({{1, 0}}, unseen);
    require(remembered.named_perspectives.at("f [a] ").back() ==
            unseen.named_perspectives.at("f [a] ").back(), "same visible belief rows");
    require(remembered_key != unseen_key, "retain temporarily rejected beliefs in duplicate keys");
    t.actions.clear();
    StateSequence unknown{{0, HAVENT_SEEN_VALUE}, {2, HAVENT_SEEN_VALUE}, {2, 1}};
    context = {};
    require(read(t, unknown, "b [a]", context) == 1, "first subsequent concrete value retrieved");
    require(context.named_perspectives.at("f [a] ")[1][1] == HAVENT_SEEN_VALUE,
            "future evidence cannot change earlier perspective rows");
    context = {};
    require(read(t, {{0, UNSEEN_VALUE}, {2, 1}}, "b [a]", context) == 1,
            "a visible unknown after completion starts retrieval");

    ObservationModelRegistration reports("computed-test", [](const Task&, const std::vector<int>& state,
                                                             const std::string&) {
        auto out = state;
        out[1] = state[0] == 0 ? 1 : UNSEEN_VALUE;
        return out;
    });
    t.visibility_model = "computed-test";
    context = {};
    require(read(t, {{0, 0}, {2, 0}}, "b [a]", context) == 1,
            "a computed observation remembers the reported value rather than the physical value");
    t.visibility_model = ALL_VISIBLE_MODEL;
    Condition compared;
    compared.var = 0;
    compared.target_is_var = true;
    compared.target_var = 1;
    context = {};
    require(evaluate_condition(t, {{1, 0}}, compared, context) == Ternary::True,
            "variable IDs in different domains compare by their values");
    compared.op = Op::NotEqual;
    require(evaluate_condition(t, {{1, HAVENT_SEEN_VALUE}}, compared, context) == Ternary::Unknown,
            "missing RHS variable differs from an explicit jp.none test");
    compared.target_is_var = false;
    compared.value = HAVENT_SEEN_VALUE;
    require(evaluate_condition(t, {{1, 0}}, compared, context) == Ternary::True,
            "explicit jp.none comparison");
    t.initial_state = {0, 1};
    path = {t.initial_state};
    t.nesting_levels = {{"a", 1}, {"b", 3}};
    auto check_query = [&](const char* query, int expected) {
        EvalContext clean;
        require(read(t, path, query, clean) == expected, query);
    };
    check_query("b [a] b [b]", HAVENT_SEEN_VALUE);
    check_query("b [a] k [b]", UNSEEN_VALUE);
    check_query("b [b] b [a]", 1);
    check_query("k [b] b [b] b [a]", 1);
    check_query("k [b] b [b] b [a] b [b]", HAVENT_SEEN_VALUE);
    t.nesting_levels.clear();
    t.nesting_base = {{"a-b", "b"}};
    check_query("b [a] b [b]", 1);
    t.nesting_base = {{"a-b"}};
    check_query("b [a] b [b]", HAVENT_SEEN_VALUE);
    t.nesting_base.emplace();
    check_query("s [a]", UNSEEN_VALUE);

    auto empty = replay_individual(t, {}, 1);
    require(empty.status == "SUCC" && empty.plan_cost == 0, "initial goal replay");
    t.actions.push_back({"wait", {}, {}, false, 0});
    t.actions.push_back({"check", {}, {}, false, 4});
    auto full = replay_individual(t, {"check", "wait", "check"}, 1);
    require(full.plan.size() == 3 && full.plan_cost == 8, "whole replay after initial goal");
    auto invalid = replay_individual(t, {"check", "absent"}, 1);
    require(invalid.status == "INVALID" && !invalid.plan_cost, "unknown action after paid prefix");
    require(replay_individual(t, {}, 0).status == "TIMEOUT", "empty plan timeout");
}
}

int main() {
    try { check(); }
    catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
}
