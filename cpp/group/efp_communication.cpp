#include "efp_communication.hpp"
#include <set>

namespace gjp {
namespace {
namespace input = efp_input;
using input::E;
using Kind = input::Op;
using Mask = std::uint64_t;
using Literal = std::pair<int, bool>;
using Guard = std::function<bool(Engine&, History)>;

// Each message slot records that a truthful, static fact has been revealed to
// every member of this audience. Its participants can see the slot inside a nested
// perspective. An outsider never sees it. Locations only control who hears.
struct Message { int slot; Mask audience; };
struct Communication {
    int nf, na, start;
    std::map<std::string,int> fluent, agent;
    std::vector<Mask> owners;
    std::vector<bool> dynamic;
    std::vector<Mask> location_observers;
    std::vector<int> status_fact, status_agent;
    std::map<std::pair<int,int>,int> status;
    std::vector<std::vector<Message>> messages;
    std::vector<Mask> channel_visibility;
    World pointed, public_initial;

    explicit Communication(const input::Input& in)
        : nf(in.fluents.size()), na(in.agents.size()), start(nf), owners(nf), dynamic(nf),
          location_observers(nf), messages(nf), pointed(nf,unknown), public_initial(nf,unknown) {
        if (na > 63) throw std::runtime_error("Communication audience exceeds native mask width");
        std::fill(location_observers.begin(),location_observers.end(),all());
        for (int i=0;i<nf;++i) fluent.emplace(in.fluents[i],i);
        for (int i=0;i<na;++i) agent.emplace(in.agents[i],i);
    }
    Mask bit(int a) const { return Mask{1} << a; }
    Mask all() const { return bit(na)-1; }
    Literal literal(const E& e) const {
        auto [name,positive] = input::literal(e);
        return {fluent.at(name),positive};
    }
    std::tuple<int,int,bool> complementary(const E& e) const {
        if (e->op != Kind::both && e->op != Kind::either)
            throw std::runtime_error("Expected a knowing-whether formula");
        auto l=e->left,r=e->right;
        if (e->op == Kind::both) {
            if (l->op != Kind::neg || r->op != Kind::neg)
                throw std::runtime_error("Expected two negative belief alternatives");
            l=l->left; r=r->left;
        }
        if (l->op != Kind::belief || r->op != Kind::belief || l->members!=r->members)
            throw std::runtime_error("Expected alternatives for a single observer");
        auto a=literal(l->left), b=literal(r->left);
        if (a.first!=b.first || a.second==b.second)
            throw std::runtime_error("Belief alternatives must be complementary literals");
        return {agent.at(l->members.at(0)),a.first,e->op==Kind::either};
    }
    void demands(const E& e, Mask viewers, std::map<int,std::set<Mask>>& needed) const {
        if (!e) return;
        if (e->op==Kind::atom) {
            // A projected message survives a chain if every member in that
            // chain heard it. Retain all subgroups requested by this formula,
            // including the extra innermost agent in knowing-whether tests.
            for (auto mask=viewers;mask;mask=(mask-1)&viewers) needed[fluent.at(e->name)].insert(mask);
            return;
        }
        for (const auto& name : e->members) viewers|=bit(agent.at(name));
        demands(e->left,viewers,needed);
        demands(e->right,viewers,needed);
    }
    void initial(const input::Input& in) {
        for (const auto& e : in.initial) {
            bool common=e->op==Kind::common;
            if (common && std::set<std::string>(e->members.begin(),e->members.end()) !=
                          std::set<std::string>(in.agents.begin(),in.agents.end()))
                throw std::runtime_error("Expected all-agent common initial conditions");
            std::vector<E> terms;
            input::flatten(common?e->left:e,Kind::both,terms);
            for (const auto& t : terms) {
                if (common && t->op==Kind::either) {
                    auto [a,f,knows]=complementary(t);
                    if (knows) owners[f]|=bit(a);
                } else {
                    auto [f,value]=literal(t);
                    if (pointed[f]!=unknown && pointed[f]!=value)
                        throw std::runtime_error("Contradictory initial communication state");
                    pointed[f]=value;
                    if (common) { public_initial[f]=value; owners[f]=all(); }
                }
            }
        }
        if (std::find(pointed.begin(),pointed.end(),unknown)!=pointed.end())
            throw std::runtime_error("Incomplete initial communication state");
    }
    bool visible(const World& w,int a,int v) const {
        if (v==start) return true;
        if (v>start && v<=start+static_cast<int>(status_fact.size())) {
            const int idx=v-start-1, f=status_fact[idx], who=status_agent[idx];
            if (w[start]==1 || a==who || (owners[f]&bit(who))) return true;
            const auto both=bit(a)|bit(who);
            for (const auto& msg : messages[f])
                if ((msg.audience&both)==both && w[msg.slot]==1) return true;
            return false;
        }
        if (v>start) return (channel_visibility.at(v-start-1-status_fact.size())&bit(a))!=0;
        if (dynamic[v]) return (location_observers[v]&bit(a)) || w[start]==1;
        if (owners[v]&bit(a)) return true;
        for (const auto& msg : messages[v])
            if ((msg.audience&bit(a)) && w[msg.slot]==1) return true;
        return false;
    }
    Formula formula(E e) const {
        Formula f;
        if (e->op==Kind::neg && e->left->op==Kind::belief) {
            f.negate_target=true; e=e->left;
        }
        while (e->op==Kind::belief || e->op==Kind::common) {
            std::vector<int> who;
            for (const auto& a : e->members) who.push_back(agent.at(a));
            f.layers.push_back({e->op==Kind::belief?Op::Belief:Op::Common,Sign::Positive,std::move(who)});
            e=e->left;
        }
        if (e->op==Kind::either || e->op==Kind::both) {
            auto [who,fact,value]=complementary(e);
            f.atom={status.at({fact,who}),Compare::Eq,value};
        } else if (e->op==Kind::neg && e->left->op==Kind::belief) {
            auto inner=e->left;
            auto [fact,value]=literal(inner->left);
            if (dynamic[fact] || pointed[fact]!=value || owners[fact])
                throw std::runtime_error("Unsupported embedded negative belief in communication");
            f.atom={status.at({fact,agent.at(inner->members.at(0))}),Compare::Eq,0};
        } else {
            auto [fact,value]=literal(e);
            if (dynamic[fact]) for (const auto& layer : f.layers) for (int agent : layer.members)
                if (!(location_observers[fact]&bit(agent)))
                    throw std::runtime_error("Epistemic location query includes a non-observer of movement");
            f.atom={fact,Compare::Eq,value};
        }
        return f;
    }
    Guard guard(const E& e) const {
        if (!e) return [](Engine&,History){return true;};
        if (e->op==Kind::both || e->op==Kind::either) {
            auto left=guard(e->left),right=guard(e->right);
            if (e->op==Kind::both) return [left,right](Engine& m,History h){return left(m,h)&&right(m,h);};
            return [left,right](Engine& m,History h){return left(m,h)||right(m,h);};
        }
        const auto f=formula(e);
        return [f](Engine& m,History h){return m.holds(h,f);};
    }
};
struct Rule {
    int var;
    bool value;
    std::optional<Literal> condition;
    bool applies(const World& w) const { return !condition || w[condition->first]==condition->second; }
};
}

bool is_communication_task(const input::Input& in) {
    return in.actions.contains("shout_1") || in.actions.contains("share_a_sa_1");
}

Model load_communication(const input::Input& in) {
    Model m;
    m.agents=in.agents; m.variables=in.fluents;
    auto c=std::make_shared<Communication>(in);
    c->initial(in);
    m.initial=c->pointed;
    m.variables.push_back("@initial"); m.initial.push_back(1);
    std::map<int,std::set<Mask>> needed;
    for (const auto& [name,goal] : in.goals) c->demands(goal,0,needed);
    for (const auto& [name,act] : in.actions) c->demands(act.guard,0,needed);
    std::map<int,std::set<Mask>> possible;
    for (const auto& [name,act] : in.actions) {
        Mask mandatory=0,conditional=0;
        for (const auto& obs : act.observers) {
            if (obs.partial) throw std::runtime_error("Communication adapter needs full or oblivious observers");
            auto bit=c->bit(c->agent.at(obs.agent));
            if (obs.guard) conditional|=bit; else mandatory|=bit;
        }
        for (const auto& eff : act.effects) {
            int v=c->fluent.at(eff.fluent);
            c->dynamic[v]=true;
            c->location_observers[v]&=mandatory;
        }
        if (!act.information.empty()) {
            auto& groups=possible[c->fluent.at(act.information)];
            for (auto subset : needed[c->fluent.at(act.information)])
                if ((subset&(mandatory|conditional))==subset) groups.insert(subset);
        }
    }
    for (const auto& [fact,audiences] : possible) {
        if (c->dynamic[fact]) throw std::runtime_error("Communicated facts must be static");
        for (int a=0;a<c->na;++a) {
            c->status.emplace(std::pair{fact,a},m.variables.size());
            m.variables.push_back("@knows-whether:"+in.fluents[fact]+":"+in.agents[a]);
            m.initial.push_back(bool(c->owners[fact]&c->bit(a)));
            c->status_fact.push_back(fact); c->status_agent.push_back(a);
        }
    }
    for (const auto& [fact,audiences] : possible) for (auto audience : audiences) {
        auto slot=static_cast<int>(m.variables.size());
        c->messages[fact].push_back({slot,audience});
        c->channel_visibility.push_back(audience);
        m.variables.push_back("@heard:"+in.fluents[fact]+":"+std::to_string(audience));
        m.initial.push_back(0);
    }
    for (int v=0;v<c->nf;++v) if (c->dynamic[v] && c->public_initial[v]==unknown)
        throw std::runtime_error("Expected initially common locations");
    for (const auto& [text,goal] : in.goals) {
        m.goals.push_back(c->formula(goal));
        m.goal_names.push_back(text);
    }
    for (const auto& [name,act] : in.actions) {
        auto condition=[&](const E& cond)->std::optional<Literal>{
            if (!cond) return {};
            return c->literal(cond);
        };
        std::vector<Rule> effects, observers;
        for (const auto& x : act.effects) effects.push_back({c->fluent.at(x.fluent),x.value,condition(x.guard)});
        for (const auto& o : act.observers) observers.push_back({c->agent.at(o.agent),true,condition(o.guard)});
        int info=act.information.empty()?-1:c->fluent.at(act.information);
        if (act.announcement && c->pointed.at(info)!=1)
            throw std::runtime_error("Communication adapter requires truthful announcements");
        auto apply=[c,info,effects=std::move(effects),observers=std::move(observers)](Engine& engine, History h) {
            const auto& before=engine.last(h);
            auto next=before;
            next[c->start]=0;
            for (const auto& e : effects) if (e.applies(before)) next[e.var]=e.value;
            if (info>=0) {
                Mask audience=0;
                for (const auto& o : observers) if (o.applies(before)) {
                    audience|=c->bit(o.var);
                    next[c->status.at({info,o.var})]=1;
                }
                for (const auto& msg : c->messages[info])
                    if ((audience&msg.audience)==msg.audience) next[msg.slot]=1;
            }
            return next;
        };
        m.actions.push_back({name,c->guard(act.guard),std::move(apply)});
    }
    m.visible=[c](const World& w,int a,int v){return c->visible(w,a,v);};
    // In every individual projection a channel bit can only change from 0
    // to 1. Learning a static fact persists. For a query chain, each message
    // remains visible exactly through members of its audience, while its
    // ignorant outsiders retain their initial status. Those values depend on
    // which channels fired, independent of their order. Epistemic tests of
    // changing variables are restricted above to public positions.
    m.current_world_sufficient=true;
    m.stutter_invariant=true;
    return m;
}
}
