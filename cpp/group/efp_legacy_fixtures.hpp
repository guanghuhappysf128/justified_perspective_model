#pragma once
#include "efp_input.hpp"
#include "model.hpp"

#include <set>

namespace gjp::fixture_input {
namespace source = efp_input;
using source::E;
using Kind = source::Op;

inline bool fixture_literal(const E& e) {
    return e->op == Kind::atom || (e->op == Kind::neg && e->left->op == Kind::atom);
}

// The coin adapter already starts with an unknown tail and false
// learned-whether flags for every agent. NewMA also spells out this same
// initial condition as C(all, !B(i,tail) and !B(i,!tail)), for each i.
inline void normalize_coin_ignorance(source::Input& in) {
    if (std::find(in.fluents.begin(), in.fluents.end(), "tail") == in.fluents.end()) return;
    if (std::none_of(in.actions.begin(), in.actions.end(), [](const auto& entry) {
        return entry.second.information == "tail" && !entry.second.announcement;
    })) return;
    const std::set<std::string> agents(in.agents.begin(), in.agents.end());
    std::set<std::string> ignorant;
    std::vector<E> retained;
    for (const auto& e : in.initial) {
        if (e->op != Kind::common || e->left->op != Kind::both || e->members.size() != agents.size() ||
            std::set<std::string>(e->members.begin(), e->members.end()) != agents) {
            retained.push_back(e);
            continue;
        }
        auto a = e->left->left, b = e->left->right;
        if (a->op != Kind::neg || b->op != Kind::neg || a->left->op != Kind::belief ||
            b->left->op != Kind::belief || a->left->members != b->left->members ||
            !fixture_literal(a->left->left) || !fixture_literal(b->left->left)) {
            retained.push_back(e);
            continue;
        }
        auto l = source::literal(a->left->left), r = source::literal(b->left->left);
        if (l.first != "tail" || r.first != "tail" || l.second == r.second) {
            retained.push_back(e);
            continue;
        }
        ignorant.insert(a->left->members.at(0));
    }
    if (ignorant == agents && !ignorant.empty()) in.initial = std::move(retained);
}

struct PublicEvent {
    std::vector<bool> audience, establishes;
};

template<class Compiler>
std::optional<Model> public_updates(const source::Input& in, const World& pointed,
                                    const World& common, const Compiler& compiler) {
    std::vector<bool> public_facts(common.size());
    for (std::size_t v=0; v<common.size(); ++v) public_facts[v] = common[v] != unknown;
    for (const auto& initial : in.initial) {
        if (initial->op != Kind::common) continue;
        std::vector<E> conjuncts;
        source::flatten(initial->left, Kind::both, conjuncts);
        for (const auto& e : conjuncts) if (!fixture_literal(e)) return {};
    }
    // Executing an event reveals its guard to witnesses. These fixtures only
    // test facts whose initial value and all subsequent changes are public.
    const auto public_guard = [&](const auto& self, const E& e) -> bool {
        if (!e) return true;
        if (e->op == Kind::atom) return public_facts.at(compiler.names.fluent(e->name));
        return self(self,e->left) && self(self,e->right);
    };
    Model m;
    m.agents = in.agents;
    m.variables = in.fluents;
    m.initial = pointed;
    const auto first_flag = static_cast<int>(common.size());
    auto events = std::make_shared<std::vector<PublicEvent>>();
    for (const auto& [name, decl] : in.actions) {
        if (!decl.information.empty() || decl.effects.empty() || !public_guard(public_guard, decl.guard)) return {};
        PublicEvent view{std::vector<bool>(in.agents.size()),std::vector<bool>(common.size())};
        for (const auto& obs : decl.observers) {
            if (obs.guard || obs.partial) return {};
            view.audience[compiler.names.agent(obs.agent)] = true;
        }
        const bool public_audience = std::all_of(view.audience.begin(), view.audience.end(), [](bool x){ return x; });
        std::vector<int> effects;
        for (const auto& effect : decl.effects) {
            const auto v = compiler.names.fluent(effect.fluent);
            if (effect.guard || !effect.value || (public_facts[v] && !public_audience)) return {};
            effects.push_back(v);
            view.establishes[v] = true;
        }
        int flag = -1;
        if (std::any_of(effects.begin(), effects.end(), [&](int v) { return !public_facts[v]; })) {
            flag = static_cast<int>(m.variables.size());
            m.variables.push_back("@established:" + name);
            m.initial.push_back(0);
            events->push_back(std::move(view));
        }
        m.actions.push_back({name, compiler.guard(decl.guard),
            [effects=std::move(effects),flag](Engine& e, History h) {
                World world = e.last(h);
                for (int v : effects) world[v] = 1;
                if (flag >= 0) world[flag] = 1;
                return world;
            }});
    }
    for (const auto& [name, goal] : in.goals) {
        m.goals.push_back(compiler.formula(goal));
        m.goal_names.push_back(name);
    }
    m.visible = [events, first_flag, public_facts](const World& w, int agent, int var) {
        if (var >= first_flag) return bool(events->at(var-first_flag).audience[agent]);
        if (public_facts[var]) return true;
        for (std::size_t i=0; i<events->size(); ++i) {
            const auto& event = (*events)[i];
            if (w[first_flag+i] == 1 && event.audience[agent] && event.establishes[var]) return true;
        }
        return false;
    };
    m.stutter_invariant = true;
    // A private event can only establish true and its audience is fixed. Its
    // cumulative flag survives a projection chain exactly when each observer
    // witnessed it. Public facts are always visible and visibility of an
    // established private fact never retracts. Hence future actions, nested
    // projections, and common closures are determined by these flags and facts.
    m.current_world_sufficient = true;
    return m;
}
}
