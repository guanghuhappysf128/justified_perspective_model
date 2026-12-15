#pragma once

#include "model.hpp"
#include <algorithm>
#include <map>
#include <stdexcept>

namespace gjp {

struct CoinSummaryUnsupported : std::invalid_argument {
    using std::invalid_argument::invalid_argument;
};

// Incremental projection summaries for EFP Coin's static information fluent.
// A projection chain sees an event iff all of its members were in its audience:
// an oblivious observer's remembered event is rejected by the counterfactual
// visibility test. Non-event visibility depends only on that event.
class CoinSummary {
    using Mask = std::uint64_t;
    struct Fact { Mask audience; int source, slot; };
    struct Witness { Mask audience, full; int slot; };
    struct TailQuery { std::vector<int> required; int slot; };
    int tail_, agents_, base_;
    Value actual_;
    std::vector<Value> initial_;
    std::vector<Fact> facts_;
    std::vector<Witness> witnesses_;
    std::vector<TailQuery> queries_;

    int slot(Value initial) {
        int id = base_ + static_cast<int>(initial_.size());
        initial_.push_back(initial);
        return id;
    }
    int fact(Mask audience, int source, Value initial) {
        for (const auto& f : facts_) if (f.audience == audience && f.source == source) return f.slot;
        int id = slot(initial);
        facts_.push_back({audience, source, id});
        return id;
    }
    int witness(Mask audience, int agent) {
        Mask full = Mask{1} << agent;
        for (const auto& w : witnesses_) if (w.audience == audience && w.full == full) return w.slot;
        int id = slot(0);
        witnesses_.push_back({audience, full, id});
        return id;
    }
    int tail_query(std::vector<int> required) {
        std::sort(required.begin(), required.end());
        required.erase(std::unique(required.begin(), required.end()), required.end());
        for (const auto& q : queries_) if (q.required == required) return q.slot;
        int id = slot(unknown);
        queries_.push_back({std::move(required), id});
        return id;
    }
public:
    CoinSummary(int tail, int agents, int base, Value actual)
        : tail_(tail), agents_(agents), base_(base), actual_(actual) {
        if (agents_ < 1 || agents_ > 64)
            throw CoinSummaryUnsupported("Coin summaries support groups of 1 to 64 agents");
    }
    Formula compile(Formula f, const World& initial) {
        if (f.layers.empty()) return f;
        Mask mask = 0;
        std::vector<int> required;
        const auto source = f.atom.variable;
        if (f.atom.cmp != Compare::Eq || f.atom.test_missing || f.atom.rhs_variable >= 0)
            throw CoinSummaryUnsupported("Coin summaries require Boolean literals");
        for (std::size_t i = 0; i < f.layers.size(); ++i) {
            const auto& layer = f.layers[i];
            if (layer.sign != Sign::Positive) throw CoinSummaryUnsupported("Unsupported signed Coin summary layer");
            Mask members = 0;
            for (int a : layer.members) members |= Mask{1} << a;
            const auto prefix = mask;
            mask |= members;
            if (layer.op == Op::Belief && layer.members.size() == 1) {
                // Tail is learned on this prefix exactly when its parent has
                // learned it AND this prefix has ever observed the information.
                // An observed unknown waits for a later concrete parent value.
                if (source == tail_) required.push_back(witness(mask, layer.members.front()));
            } else if (layer.op == Op::Common && i + 1 == f.layers.size() &&
                       source == tail_ && f.atom.value == actual_) {
                // Repeating an observer is idempotent. The fixed point contains
                // words covering the group and ending in each possible member.
                // These full-group witnesses imply the tests for every shorter
                // prefix by audience inclusion. For a true static literal, the
                // minimum is TRUE iff all words know it, UNKNOWN otherwise.
                for (int a : layer.members) required.push_back(witness(mask, a));
            } else if (layer.op == Op::Common && i + 1 == f.layers.size() &&
                       source >= base_ - agents_ - 1 && source < base_ - 1 &&
                       f.atom.value == 0 && (prefix & members)) {
                // Each learned-whether flag starts publicly false and only
                // changes to true on a witnessed event. Extending a chain
                // can only remove such witnesses. A repeated prefix member
                // of the group retains the prefix witnesses at every depth:
                // all closure views still see false iff the prefix does.
                mask = prefix;
            } else {
                throw CoinSummaryUnsupported("Unsupported common-belief query in the Coin summary");
            }
        }
        f.atom.variable = source == tail_ ? tail_query(std::move(required))
                                          : fact(mask, source, initial.at(source));
        f.layers.clear();
        return f;
    }
    void finish(Model& m) const {
        if (m.initial.size() != static_cast<std::size_t>(base_))
            throw std::logic_error("invalid Coin summary offset");
        for (std::size_t i = 0; i < initial_.size(); ++i) {
            m.variables.push_back("@coin-summary:" + std::to_string(i));
            m.initial.push_back(initial_[i]);
        }
        m.current_world_sufficient = true;
    }
    void update(World& w, const std::vector<int>& event) const {
        Mask audience = 0, full = 0;
        for (int a = 0; a < agents_; ++a) {
            if (event[2+a] != 0) audience |= Mask{1} << a;
            if (event[2+a] == 2) full |= Mask{1} << a;
        }
        // All ordinary initial facts are common. On a witnessed definition
        // every observer in the chain receives the new value at the same tick.
        // If any member misses it, the previous value persists.
        for (const auto& f : facts_)
            if ((f.audience & audience) == f.audience && event[2+agents_+f.source])
                w[f.slot] = w[f.source];
        if (event[1] == tail_) {
            for (const auto& p : witnesses_)
                if ((p.audience & audience) == p.audience && (p.full & full)) w[p.slot] = 1;
            for (const auto& q : queries_)
                if (std::all_of(q.required.begin(), q.required.end(), [&](int slot){ return w[slot] == 1; }))
                    w[q.slot] = actual_;
        }
    }
};
}  // namespace gjp
