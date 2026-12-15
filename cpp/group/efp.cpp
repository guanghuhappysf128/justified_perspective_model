#include "efp_input.hpp"
#include "efp_communication.hpp"
#include "efp_legacy_fixtures.hpp"
#include "intern.hpp"
#include "model.hpp"
#include "coin_summary.hpp"

#include <unordered_map>

namespace gjp {
namespace {
namespace src = efp_input;
using src::E;
using Kind = src::Op;
using Bits = std::vector<std::uint64_t>;
using Test = std::function<bool(Engine&, History)>;
using Prop = std::function<bool(const World&)>;

struct Names {
    std::map<std::string, int> fluents, agents;
    explicit Names(const src::Input& in) {
        for (const auto& v : in.fluents) fluents.emplace(v, fluents.size());
        for (const auto& a : in.agents) agents.emplace(a, agents.size());
    }
    int fluent(const std::string& v) const {
        auto i = fluents.find(v);
        if (i == fluents.end()) throw std::runtime_error("Undeclared EFP fluent: " + v);
        return i->second;
    }
    int agent(const std::string& a) const {
        auto i = agents.find(a);
        if (i == agents.end()) throw std::runtime_error("Undeclared EFP agent: " + a);
        return i->second;
    }
};

using Literal = std::pair<int, bool>;
Literal literal(const E& e, const Names& n) {
    auto [name, value] = src::literal(e);
    return {n.fluent(name), value};
}
bool is_literal(const E& e) {
    return e->op == Kind::atom || (e->op == Kind::neg && e->left->op == Kind::atom);
}
bool matches(const World& w, const std::optional<Literal>& guard) {
    return !guard || w[guard->first] == guard->second;
}
std::vector<int> members(const E& e, const Names& n) {
    std::vector<int> ids;
    for (const auto& name : e->members) ids.push_back(n.agent(name));
    std::sort(ids.begin(), ids.end());
    if (std::adjacent_find(ids.begin(), ids.end()) != ids.end())
        throw std::runtime_error("Repeated member in EFP modality");
    return ids;
}

Prop propositional(const E& e, const Names& n) {
    if (e->op == Kind::atom) {
        int v = n.fluent(e->name);
        return [v](const World& w) { return w[v] == 1; };
    }
    if (e->op == Kind::neg) {
        auto p = propositional(e->left, n);
        return [p](const World& w) { return !p(w); };
    }
    if (e->op == Kind::either || e->op == Kind::both) {
        auto l = propositional(e->left, n), r = propositional(e->right, n);
        if (e->op == Kind::either) return [l,r](const World& w) { return l(w) || r(w); };
        return [l,r](const World& w) { return l(w) && r(w); };
    }
    throw std::runtime_error("Initial world constraints must be propositional");
}

struct Init {
    World pointed, public_facts;
    std::vector<Prop> constraints;
};
void set_fact(World& w, const Literal& lit) {
    auto& value = w[lit.first];
    if (value != unknown && value != lit.second) throw std::runtime_error("Inconsistent EFP initial literal");
    value = lit.second;
}
Init initial(const src::Input& in, const Names& n) {
    World missing(in.fluents.size(), unknown);
    Init init{missing, missing, {}};
    for (const auto& e : in.initial) {
        const bool common = e->op == Kind::common;
        if (common) {
            if (members(e, n).size() != in.agents.size())
                throw std::runtime_error("EFP initial constraints must be common to all agents");
            init.constraints.push_back(propositional(e->left, n));
        }
        std::vector<E> terms;
        src::flatten(common ? e->left : e, Kind::both, terms);
        for (const auto& term : terms) {
            if (common && !is_literal(term)) continue;
            auto lit = literal(term, n);
            set_fact(init.pointed, lit);
            if (common) set_fact(init.public_facts, lit);
        }
    }
    if (std::find(init.pointed.begin(), init.pointed.end(), unknown) != init.pointed.end())
        throw std::runtime_error("Incomplete EFP pointed world");
    for (const auto& constraint : init.constraints) if (!constraint(init.pointed))
        throw std::runtime_error("Pointed EFP world violates a common initial constraint");
    return init;
}

// In these Coin instances the coin is static and no one initially knows its
// value. Witnessing a peek can reveal who learned whether, without its answer.
struct Compiler {
    const Names& names;
    int learned;  // first per-agent learned-whether variable, or -1 outside Coin
    int tail;
    std::function<Formula(Formula)> rewrite;

    Literal complementary(const E& e, bool negative, int& who) const {
        auto l = e->left, r = e->right;
        if (negative) {
            if (l->op != Kind::neg || r->op != Kind::neg)
                throw std::runtime_error("Expected two negative beliefs in ignorance query");
            l = l->left; r = r->left;
        }
        if (l->op != Kind::belief || r->op != Kind::belief || l->members != r->members)
            throw std::runtime_error("Expected complementary beliefs of one agent");
        auto a = literal(l->left, names), b = literal(r->left, names);
        if (a.first != b.first || a.second == b.second)
            throw std::runtime_error("Expected complementary belief literals");
        who = names.agent(l->members.front());
        return a;
    }
    Formula formula(E e) const {
        Formula f;
        if (e->op == Kind::neg && e->left->op == Kind::belief) {
            f.negate_target = true;
            e = e->left;
        }
        while (e->op == Kind::belief || e->op == Kind::common) {
            f.layers.push_back({e->op == Kind::belief ? Op::Belief : Op::Common,
                                Sign::Positive, members(e, names)});
            e = e->left;
        }
        Literal lit;
        if (e->op == Kind::both || e->op == Kind::either) {
            int who;
            lit = complementary(e, e->op == Kind::both, who);
            if (learned >= 0 && lit.first == tail) {
                lit = {learned + who, e->op == Kind::either};
            } else if (e->op == Kind::both) {
                f.layers.push_back({Op::Belief, Sign::Unknown, {who}});
            } else throw std::runtime_error("Unsupported embedded EFP disjunction");
        } else if (learned < 0 && e->op == Kind::neg && e->left->op == Kind::belief) {
            auto inner = e->left;
            f.layers.push_back({Op::Belief, Sign::NotTrue, members(inner,names)});
            lit = literal(inner->left, names);
        } else lit = literal(e, names);
        f.atom.variable = lit.first;
        f.atom.value = lit.second;
        return rewrite ? rewrite(std::move(f)) : f;
    }
    Test guard(const E& e) const {
        if (!e) return [](Engine&, History) { return true; };
        if (e->op == Kind::either || e->op == Kind::both) {
            // In Assembly the sensing guard is a conjunction of two negative
            // beliefs. The two separate 'not true' tests also accept UNKNOWN.
            auto l = guard(e->left), r = guard(e->right);
            if (e->op == Kind::either) return [l,r](Engine& m, History h){ return l(m,h) || r(m,h); };
            return [l,r](Engine& m, History h){ return l(m,h) && r(m,h); };
        }
        auto f = formula(e);
        if (f.layers.empty() && !f.negate_target && f.target == Truth::True) {
            return [f](Engine& m, History h){ return m.last(h)[f.atom.variable] == f.atom.value; };
        }
        return [f](Engine& m, History h){ return m.holds(h, f); };
    }
};

struct Observer { int agent; bool partial; std::optional<Literal> guard; };
struct Effect { int var; bool value; std::optional<Literal> guard; };
struct Ground {
    std::vector<Observer> observers;
    std::vector<Effect> effects;
    int info = -1, evidence_var = -1;
    bool announces = false;
};
Ground ground(const src::Action& a, const Names& n) {
    Ground g;
    auto guard = [&](const E& e) -> std::optional<Literal> {
        if (!e) return {};
        return literal(e, n);
    };
    for (const auto& o : a.observers)
        g.observers.push_back({n.agent(o.agent), o.partial, guard(o.guard)});
    for (const auto& x : a.effects)
        g.effects.push_back({n.fluent(x.fluent), x.value, guard(x.guard)});
    if (!a.information.empty()) g.info = n.fluent(a.information);
    g.announces = a.announcement;
    return g;
}

using Id = detail::Index;
Value as_value(Id id) {
    if (id > static_cast<Id>(std::numeric_limits<Value>::max()))
        throw std::length_error("Too many EFP observation identifiers");
    return static_cast<Value>(id);
}
template <class Seq>
using Pool = detail::InternPool<Seq, detail::SequenceHash<Seq>>;

struct Coin {
    Pool<std::vector<int>> events;
    int tail, learned, event, agents;
    std::shared_ptr<CoinSummary> summary;
    Coin(int t, int nf, int na) : tail(t), learned(nf), event(nf+na), agents(na) {
        events.intern(std::vector<int>{});  // ID zero denotes the common initial setup
    }
    bool visible(const World& state, int agent, int var) const {
        Value id = state[event];
        if (id == 0) return var != tail;
        if (id < 0) return false;
        const auto& e = events[id];
        const int audience = e[2+agent];
        return audience && (var == event || e[2+agents+var] || (audience == 2 && var == e[1]));
    }
    World apply(const Ground& a, int action_id, const World& before) {
        World result = before;
        // [action id, information variable, audience levels..., updated-variable flags...]
        std::vector<int> key(2 + agents + event + 1, 0);
        key[0] = action_id;
        key[1] = a.info;
        for (const auto& o : a.observers) if (matches(before, o.guard)) {
            auto& level = key[2+o.agent];
            level = std::max(level, o.partial ? 1 : 2);
        }
        auto change = [&](int var, bool val) {
            int& changed = key[2+agents+var];
            if (changed && result[var] != val) throw std::runtime_error("Conflicting EFP action effects");
            changed = 1;
            result[var] = val;
        };
        for (const auto& effect : a.effects) if (matches(before, effect.guard)) change(effect.var, effect.value);
        if (a.info >= 0) for (int i = 0; i < agents; ++i) if (key[2+i] == 2) change(learned+i, true);
        if (summary) {
            summary->update(result, key);
            // Every input guard and goal has been compiled. No successor reads
            // the previous event, so its label need not split the visited key.
            result[event] = 0;
        } else result[event] = as_value(events.intern(std::move(key)));
        return result;
    }
};

// A bit represents one static valuation consistent with all initial common
// constraints. The pointed world's bit remains present after every update.
struct Evidence {
    Pool<Bits> pool;
    std::vector<Bits> compatible;
    std::vector<bool> dynamic, dynamic_public;
    std::unordered_map<std::uint64_t, std::vector<bool>> entailed;
    int pub;
    Value universe;

    Evidence(const Init& init, std::vector<bool> changing)
        : compatible(changing.size()), dynamic(std::move(changing)), dynamic_public(dynamic.size()),
          pub(static_cast<int>(dynamic.size())) {
        std::vector<int> free;
        for (int v=0; v<pub; ++v) {
            dynamic_public[v] = dynamic[v] && init.public_facts[v] != unknown;
            if (!dynamic[v] && init.public_facts[v] == unknown) free.push_back(v);
        }
        Bits all;
        std::size_t count = 0;
        World w = init.pointed;
        auto visit = [&](auto& recur, std::size_t pos) -> void {
            if (pos < free.size()) {
                w[free[pos]] = 0; recur(recur, pos+1);
                w[free[pos]] = 1; recur(recur, pos+1);
                return;
            }
            for (const auto& constraint : init.constraints) if (!constraint(w)) return;
            const auto word = count / 64;
            const auto bit = std::uint64_t{1} << (count++ % 64);
            if (word == all.size()) {
                all.push_back(0);
                for (int v=0; v<pub; ++v) if (!dynamic[v]) compatible[v].push_back(0);
            }
            all[word] |= bit;
            for (int v=0; v<pub; ++v) if (!dynamic[v] && w[v] == init.pointed[v])
                compatible[v][word] |= bit;
        };
        visit(visit, 0);
        if (!count) throw std::runtime_error("No compatible initial EFP worlds");
        universe = as_value(pool.intern(std::move(all)));
    }
    bool visible(const World& w, int agent, int var) {
        const int own = pub+1+agent;
        if (var >= pub) return var == pub || var == own;
        if (dynamic[var]) return dynamic_public[var] || w[var] == 1;
        if (w[pub] < 0) throw std::runtime_error("Lost EFP public evidence");
        const auto shared = static_cast<Id>(w[pub]);
        const auto private_id = static_cast<Id>(w[own] < 0 ? universe : w[own]);
        const auto key = (std::uint64_t{shared} << 32) | private_id;
        auto hit = entailed.find(key);
        if (hit == entailed.end()) {
            const auto& p = pool[shared];
            const auto& q = pool[private_id];
            std::vector<bool> known(pub, false);
            for (int v=0; v<pub; ++v) if (!dynamic[v]) {
                known[v] = true;
                for (std::size_t j=0; j<p.size(); ++j)
                    if ((p[j] & q[j] & ~compatible[v][j]) != 0) { known[v] = false; break; }
            }
            hit = entailed.emplace(key, std::move(known)).first;
        }
        return hit->second[var];
    }
    World apply(const Ground& a, const World& before) {
        World w = before;
        if (a.info >= 0) {
            if (a.announces && !before[a.info]) throw std::runtime_error("False EFP announcement");
            Bits next = pool[before[a.evidence_var]];
            for (std::size_t i=0; i<next.size(); ++i) next[i] &= compatible[a.info][i];
            w[a.evidence_var] = as_value(pool.intern(std::move(next)));
        } else {
            std::vector<bool> assigned(pub);
            for (const auto& x : a.effects) if (matches(before, x.guard)) {
                if (assigned[x.var] && w[x.var] != x.value) throw std::runtime_error("Conflicting EFP action effects");
                assigned[x.var] = true;
                w[x.var] = x.value;
            }
        }
        return w;
    }
};

void add_evidence_action(Ground& a, const src::Action& decl, const Evidence& evidence,
                         const Names& n, bool assembly) {
    std::vector<bool> audience(n.agents.size());
    for (const auto& o : a.observers) {
        if (o.partial || o.guard) throw std::runtime_error("CC/Assembly requires unconditional full observers");
        audience[o.agent] = true;
    }
    auto size = std::count(audience.begin(), audience.end(), true);
    if (a.info >= 0) {
        if (!a.effects.empty() || (size != 1 && size != static_cast<int>(audience.size())) || evidence.dynamic[a.info])
            throw std::runtime_error("Unsupported CC/Assembly information event");
        a.evidence_var = evidence.pub;
        if (size != static_cast<int>(audience.size()))
            a.evidence_var += 1 + static_cast<int>(std::find(audience.begin(), audience.end(), true) - audience.begin());
        if (a.announces) {
            std::vector<E> guards;
            if (decl.guard) src::flatten(decl.guard, Kind::both, guards);
            bool truthful = std::any_of(guards.begin(), guards.end(), [&](const E& term) {
                return term->op == Kind::belief && term->left->op == Kind::atom &&
                       n.fluent(term->left->name) == a.info;
            });
            if (!truthful) throw std::runtime_error("Announcement must require belief in its content");
        }
    } else {
        if (a.effects.empty() || size != static_cast<int>(audience.size()))
            throw std::runtime_error("CC/Assembly ontic effects must be public");
        for (const auto& effect : a.effects) {
            if (!assembly && (!effect.guard || !evidence.dynamic_public[effect.guard->first]))
                throw std::runtime_error("CC move effects must depend on a common position");
            if (assembly && (effect.guard || !effect.value))
                throw std::runtime_error("Assembly updates must publicly establish a fact");
        }
    }
}
Model build_efp(const src::Input& in, bool summarize_coin) {
    const Names names(in);
    const auto init = initial(in, names);
    if (auto model = fixture_input::public_updates(in, init.pointed, init.public_facts,
                                                   Compiler{names, -1, -1, {}}))
        return std::move(*model);
    Model m;
    m.stutter_invariant = true;
    m.agents = in.agents;
    m.variables = in.fluents;
    m.initial = init.pointed;
    const int nf = static_cast<int>(in.fluents.size()), na = static_cast<int>(in.agents.size());
    const bool coin = names.fluents.count("tail");
    const bool assembly = names.fluents.count("assemble") && names.fluents.count("restart");
    Compiler c{names, coin ? nf : -1, coin ? names.fluent("tail") : -1, {}};
    std::shared_ptr<CoinSummary> summary;
    if (coin && summarize_coin) {
        summary = std::make_shared<CoinSummary>(c.tail, na, nf+na+1, init.pointed[c.tail]);
        auto initial = init.pointed;
        initial.resize(nf+na+1, 0);
        c.rewrite = [summary, initial=std::move(initial)](Formula f) {
            return summary->compile(std::move(f), initial);
        };
    }
    for (const auto& [text, e] : in.goals) {
        m.goals.push_back(c.formula(e));
        m.goal_names.push_back(text);
    }
    std::shared_ptr<Coin> coins;
    std::shared_ptr<Evidence> evidence;
    if (coin) {
        for (const auto& e : in.initial) if (e->op == Kind::common && !is_literal(e->left))
            throw std::runtime_error("Coin initialization requires common literals");
        for (int v=0; v<nf; ++v) if ((init.public_facts[v] == unknown) != (v == c.tail))
            throw std::runtime_error("Coin requires exactly one initially uncertain fluent, tail");
        coins = std::make_shared<Coin>(c.tail, nf, na);
        coins->summary = summary;
        for (const auto& agent : m.agents) m.variables.push_back("@learned:" + agent);
        m.variables.push_back("@event");
        m.initial.resize(m.variables.size(), 0);
        m.visible = [coins](const World& w, int a, int v){ return coins->visible(w,a,v); };
    } else {
        std::vector<bool> dynamic(nf);
        for (const auto& [name, a] : in.actions) for (const auto& x : a.effects)
            dynamic[names.fluent(x.fluent)] = true;
        for (int v=0; v<nf; ++v) if (dynamic[v] && init.public_facts[v] == unknown &&
                                       (!assembly || init.pointed[v] != 0))
            throw std::runtime_error("CC positions must be common initially");
        evidence = std::make_shared<Evidence>(init, std::move(dynamic));
        m.variables.push_back("@public");
        for (const auto& agent : m.agents) m.variables.push_back("@private:" + agent);
        m.initial.resize(m.variables.size(), evidence->universe);
        m.visible = [evidence](const World& w, int a, int v){ return evidence->visible(w,a,v); };
        // In validated CC domains, every projection always sees the current
        // positions and public mask. The private mask of agent i survives a
        // chain of individual projections exactly when every member is i.
        // Evidence masks only shrink. Once a static fact is visible it stays
        // visible, with the same pointed value. Thus retrieval at the endpoint
        // is a function of the current masks, for every projection chain,
        // including those in a common-belief closure. Guards and transitions
        // read just these facts, so equal worlds also agree after any suffix.
        m.current_world_sufficient = !assembly;
    }
    for (const auto& [name, decl] : in.actions) {
        auto data = ground(decl, names);
        Action a{name, c.guard(decl.guard), {}};
        if (coin) {
            if ((data.info >= 0 && data.info != c.tail) ||
                std::any_of(data.effects.begin(), data.effects.end(), [&](const Effect& e){ return e.var == c.tail; }))
                throw std::runtime_error("Coin information must concern a static coin");
            int id = static_cast<int>(m.actions.size());
            a.apply = [coins, data=std::move(data), id](Engine& e, History h){ return coins->apply(data, id, e.last(h)); };
        } else {
            add_evidence_action(data, decl, *evidence, names, assembly);
            a.apply = [evidence,data=std::move(data)](Engine& e, History h){ return evidence->apply(data,e.last(h)); };
        }
        m.actions.push_back(std::move(a));
    }
    if (summary) summary->finish(m);
    return m;
}
} // namespace

Model load_efp(const std::filesystem::path& path, bool summarize_coin) {
    auto in = src::read(path.string());
    if (is_communication_task(in)) return load_communication(in);
    fixture_input::normalize_coin_ignorance(in);
    try {
        return build_efp(in, summarize_coin);
    } catch (const CoinSummaryUnsupported&) {
        // The complete-history evaluator handles formulas outside the fragment.
        return build_efp(in, false);
    }
}
} // namespace gjp
