// FPDDL reader for the group benchmarks. The planner owns all grounded data;
// no Python parser, callback or translated intermediate file is required.
#include "model.hpp"
#include "fpddl_syntax.hpp"
#include "jpm/visibility.hpp"
#include <algorithm>
#include <cctype>
#include <charconv>
#include <fstream>
#include <functional>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace gjp {
namespace {

using namespace fpddl;

struct Range {
    bool numeric = false;
    Value low = 0, high = 0;
    std::vector<Value> choices;

    bool accepts(std::int64_t v) const {
        if (numeric) return low <= v && v <= high;
        return std::find(choices.begin(), choices.end(), v) != choices.end();
    }
};

struct Symbols {
    std::map<std::string,Range> ranges;
    std::map<std::string,Value> labels;
    std::map<std::string,int> agents, variables;
    std::vector<Range> variable_ranges;

    Value literal(const std::string& token, int slot) const {
        if (variable_ranges.at(slot).numeric) return integer(token);
        return lookup(labels, value_name(token), "enumeration literal");
    }
    int variable(const Expr& e, const Bindings& bindings) const {
        return lookup(variables, variable_name(e, bindings), "variable");
    }
};

void parse_ranges(const Expr& decl, Symbols& symbols) {
    std::map<std::string,std::vector<std::string>> enum_names;
    for (size_t i = 1; i < decl.items.size(); ++i) {
        const auto& item = decl.at(i);
        if (item.items.size() != 3) bad("invalid range " + item.str());
        const auto& name = item.at(0).word();
        auto [pos, fresh] = symbols.ranges.emplace(name, Range{});
        if (!fresh) bad("duplicate range for " + name);
        auto& r = pos->second;
        const auto values = split_list(item.at(2).word());
        if (item.at(1).is("integer")) {
            if (values.size() != 2) bad("expected two integer bounds for " + name);
            r.numeric = true;
            r.low = integer(values.front());
            r.high = integer(values.back());
            if (r.low > r.high || r.low <= unseen) bad("invalid or reserved integer range for " + name);
        } else if (item.at(1).is("enumerate")) {
            if (values.empty()) bad("empty enumeration for " + name);
            for (const auto& v : values) {
                const auto label = value_name(v);
                enum_names[name].push_back(label);
                symbols.labels.emplace(label, 0);
            }
        } else bad("unsupported range " + item.str());
    }
    // Keep enum symbols globally comparable and distinct from integer values.
    // String ordering follows the lexical ordering of the FPDDL enum labels.
    std::int64_t next = std::int64_t(unseen) + 1;
    for (auto& [name, id] : symbols.labels) {
        for (;;) {
            auto start = next;
            for (const auto& entry : symbols.ranges) {
                const auto& r = entry.second;
                if (r.numeric && r.accepts(next)) next = std::int64_t(r.high) + 1;
            }
            if (next == start) break;
        }
        if (next > std::numeric_limits<Value>::max()) bad("no space for enumeration values");
        id = static_cast<Value>(next++);
    }
    for (const auto& [name, labels] : enum_names)
        for (const auto& label : labels) symbols.ranges.at(name).choices.push_back(symbols.labels.at(label));
}


Compare comparison(const std::string& op) {
    if (op == "=") return Compare::Eq;
    if (op == "!=") return Compare::Ne;
    if (op == "<") return Compare::Lt;
    if (op == "<=") return Compare::Le;
    if (op == ">") return Compare::Gt;
    if (op == ">=") return Compare::Ge;
    bad("unsupported comparison " + op);
}

std::vector<Layer> parse_layers(const Expr& wrapper, const Bindings& bound,
                                const Symbols& symbols, bool scalar) {
    if (wrapper.items.size() != 1) bad("invalid modality " + wrapper.str());
    const auto& quoted = wrapper.at(0).word();
    if (quoted.size() < 2 || quoted.front() != '"' || quoted.back() != '"')
        bad("expected a quoted modality");
    const std::string str = quoted.substr(1, quoted.size()-2);
    size_t pos = 0;
    auto skip = [&] { while (pos < str.size() && std::isspace(static_cast<unsigned char>(str[pos]))) ++pos; };
    auto word = [&] {
        skip();
        size_t start = pos;
        while (pos < str.size() && !std::isspace(static_cast<unsigned char>(str[pos]))) ++pos;
        return str.substr(start, pos-start);
    };
    std::vector<Layer> result;
    skip();
    while (pos < str.size()) {
        Layer layer;
        if (!scalar) {
            const auto sign = word();
            if (sign == "!") layer.sign = Sign::Negative;
            else if (sign == "$") layer.sign = Sign::Unknown;
            else if (sign != "+") bad("expected +, ! or $ in " + quoted);
        }
        const auto op = word();
        if (op == "b") layer.op = Op::Belief;
        else if (!scalar && op == "eb") layer.op = Op::Uniform;
        else if (!scalar && op == "db") layer.op = Op::Distributed;
        else if (!scalar && op == "cb") layer.op = Op::Common;
        else bad("unsupported modality " + op + " in " + quoted);
        skip();
        size_t end = str.find(']', pos);
        if (end == std::string::npos) bad("missing agent list in " + quoted);
        for (const auto& name : split_list(str.substr(pos, end-pos+1)))
            layer.members.push_back(lookup(symbols.agents, resolve(name, bound), "agent"));
        if (layer.op == Op::Belief && layer.members.size() != 1) bad("b requires one agent");
        std::sort(layer.members.begin(), layer.members.end());
        layer.members.erase(std::unique(layer.members.begin(), layer.members.end()), layer.members.end());
        result.push_back(std::move(layer));
        pos = end+1;
        if (pos < str.size() && !std::isspace(static_cast<unsigned char>(str[pos])))
            bad("expected whitespace between layers in " + quoted);
        skip();
    }
    if (result.empty()) bad("empty modality");
    return result;
}

Atom read_atom(const Expr& e, const Expr& lhs, const Bindings& bound, const Symbols& s) {
    if (e.items.size() != 3) bad("expected binary comparison in " + e.str());
    Atom atom;
    atom.cmp = comparison(e.at(0).word());
    atom.variable = s.variable(lhs, bound);
    const auto& rhs = e.at(2);
    if (rhs.list) atom.rhs_variable = s.variable(rhs, bound);
    else if (rhs.is("jp.none")) {
        if (atom.cmp != Compare::Eq && atom.cmp != Compare::Ne) bad("jp.none requires equality or inequality");
        atom.test_missing = true;
    } else atom.value = s.literal(rhs.word(), atom.variable);
    return atom;
}

Formula formula(const Expr& e, const Bindings& bound, const Symbols& s) {
    Formula f;
    const auto& lhs = e.at(1);
    if (lhs.headed("@jp") || lhs.headed("@ep")) {
        if (lhs.items.size() != 3 || e.items.size() != 3) bad("invalid epistemic test " + e.str());
        const bool scalar = lhs.headed("@jp");
        f.layers = parse_layers(lhs.at(1), bound, s, scalar);
        if (scalar) {
            f.atom = read_atom(e, lhs.at(2), bound, s);
            f.rhs_in_world = f.atom.rhs_variable >= 0;
        } else {
            if (!e.headed("=") && !e.headed("!=")) bad("@ep requires equality or inequality");
            f.negate_target = e.headed("!=");
            if (e.at(2).is("ep.false")) f.target = Truth::False;
            else if (e.at(2).is("ep.unknown")) f.target = Truth::Unknown;
            else if (!e.at(2).is("ep.true")) bad("unknown epistemic truth constant in " + e.str());
            const auto& inner = lhs.at(2);
            f.atom = read_atom(inner, inner.at(1), bound, s);
        }
    } else f.atom = read_atom(e, lhs, bound, s);
    return f;
}

enum class Update { Assign, Increase, Decrease };
enum class Input { Constant, Variable, Perspective };

struct Effect {
    Update update = Update::Assign;
    Input input = Input::Constant;
    int dest = -1, source = -1;
    Value literal = 0;
    Range range;
    std::vector<Layer> views;

    bool write(World& world, Value rhs) const {
        if (update != Update::Assign && !range.numeric) {
            // Enumerated counters (e.g. turn_coin) cycle in declaration order.
            const auto current = std::find(range.choices.begin(), range.choices.end(), world[dest]);
            if (current == range.choices.end()) return false;
            const std::int64_t n = range.choices.size();
            const auto delta = update == Update::Increase ? std::int64_t(rhs) : -std::int64_t(rhs);
            auto index = ((current - range.choices.begin()) + delta) % n;
            world[dest] = range.choices[index < 0 ? index + n : index];
            return true;
        }
        std::int64_t updated = rhs;
        if (update == Update::Increase) updated = std::int64_t(world[dest]) + rhs;
        if (update == Update::Decrease) updated = std::int64_t(world[dest]) - rhs;
        if (!range.accepts(updated)) return false;
        world[dest] = static_cast<Value>(updated);
        return true;
    }
};

Effect effect(const Expr& e, const Bindings& bound, const Symbols& s) {
    if (e.items.size() != 3) bad("expected binary effect " + e.str());
    Effect effect;
    effect.dest = s.variable(e.at(1), bound);
    effect.range = s.variable_ranges.at(effect.dest);
    if (e.headed("increase")) effect.update = Update::Increase;
    else if (e.headed("decrease")) effect.update = Update::Decrease;
    else if (!e.headed("assign")) bad("unsupported effect " + e.str());
    const Expr& rhs = e.at(2);
    if (rhs.headed("@jp")) {
        if (rhs.items.size() != 3 || effect.update != Update::Assign) bad("unsupported scalar effect " + e.str());
        effect.input = Input::Perspective;
        effect.source = s.variable(rhs.at(2), bound);
        effect.views = parse_layers(rhs.at(1), bound, s, true);
    } else if (rhs.list) {
        effect.input = Input::Variable;
        effect.source = s.variable(rhs, bound);
    } else effect.literal = effect.update == Update::Assign ? s.literal(rhs.word(), effect.dest) : integer(rhs.word());
    return effect;
}

Action make_action(const Expr& action, const Typed& params, const Bindings& bound, const Symbols& s) {
    Action result;
    result.name = ground_name(action.at(1).word(), params, bound);
    std::vector<Formula> pre;
    each_conjunct(action_section(action, ":precondition"), [&](const Expr& e) {
        pre.push_back(formula(e, bound, s));
    });
    result.enabled = [pre=std::move(pre)](Engine& engine, History h) {
        return std::all_of(pre.begin(), pre.end(), [&](const Formula& f) { return engine.holds(h, f); });
    };
    std::vector<Effect> constants, variables, projected;
    each_conjunct(action_section(action, ":effect"), [&](const Expr& e) {
        auto item = effect(e, bound, s);
        if (item.input == Input::Constant) constants.push_back(std::move(item));
        else if (item.input == Input::Variable) variables.push_back(std::move(item));
        else projected.push_back(std::move(item));
    });
    result.apply = [constants=std::move(constants), variables=std::move(variables),
                    projected=std::move(projected)](Engine& engine, History h) -> std::optional<World> {
        auto world = engine.last(h);
        for (const auto& item : constants) if (!item.write(world, item.literal)) return {};
        for (const auto& item : variables) if (!item.write(world, world[item.source])) return {};
        if (!projected.empty()) {
            // All scalar reads see the same provisional history. A source which is
            // itself pending reads the belief immediately before this action.
            for (const auto& item : projected) world[item.dest] = unseen;
            const auto provisional = engine.extend(h, world);
            const auto& masked = engine.last(provisional);
            for (const auto& item : projected) {
                auto view = masked[item.source] == unseen ? h : provisional;
                for (const auto& layer : item.views) view = engine.project(view, layer.members);
                if (!item.write(world, engine.last(view)[item.source])) return {};
            }
        }
        return world;
    };
    return result;
}

struct Variable {
    std::string schema;
    std::vector<std::string> arguments;
};

// Resolve observation dependencies at load time. The innermost projection
// loop then needs only slots into the current projected world.
enum class ViewRule { Public, Peeking, GroupShared, GroupSecret };
struct Observation {
    ViewRule rule = ViewRule::Public;
    int room = -1, speaker_room = -1;

    bool visible(const World& w, Value peeking_true) const {
        switch (rule) {
        case ViewRule::Public: return true;
        case ViewRule::Peeking: return w[room] == peeking_true;
        case ViewRule::GroupShared: case ViewRule::GroupSecret: {
            Value shared = w[speaker_room];
            return (rule == ViewRule::GroupShared && shared == 0) ||
                   ((shared == 1 || shared == 2) && shared == w[room]);
        }
        }
        throw std::logic_error("invalid observation rule");
    }
};

// Boolean native observers inspect Task values by their variable-local IDs.
// GJP uses one alphabet across variables so comparisons remain meaningful
// after pooling observations. Translate at the observer boundary only.
struct RegisteredObserver {
    Task task;
    std::vector<std::string> agents;
    std::vector<std::unordered_map<Value,int>> enum_ids;
    World last;
    std::vector<int> encoded;

    RegisteredObserver(const std::string& model, const std::string& domain, const std::string& problem,
                       const Symbols& symbols, const std::vector<Variable>& vars, const Model& m)
        : agents(m.agents), enum_ids(vars.size()), encoded(vars.size()) {
        task.domain = domain;
        task.problem = problem;
        task.visibility_model = model;
        task.agent_names.insert(agents.begin(), agents.end());
        std::map<Value,std::string> labels;
        for (const auto& [name, code] : symbols.labels) labels.emplace(code, name);
        for (std::size_t i=0; i<vars.size(); ++i) {
            auto& target = task.variables.emplace_back();
            target.name = m.variables[i];
            target.schema = vars[i].schema;
            target.arguments = vars[i].arguments;
            task.var_to_id.emplace(target.name, static_cast<int>(i));
            const auto& r = symbols.variable_ranges[i];
            if (r.numeric) {
                target.type = VarType::Integer;
                target.has_integer_range = true;
                target.integer_min = r.low;
                target.integer_max = r.high;
                for (std::int64_t n=r.low; n<=r.high; ++n) ensure_value(target, std::to_string(n));
            } else {
                target.type = VarType::Enumerate;
                for (Value code : r.choices)
                    enum_ids[i].emplace(code, ensure_value(target, labels.at(code)));
            }
        }
        encode(m.initial);
        task.initial_state = encoded;
    }
    void encode(const World& w) {
        if (last == w) return;
        for (std::size_t i=0; i<w.size(); ++i) {
            if (w[i] == unseen) encoded[i] = UNSEEN_VALUE;
            else if (w[i] == unknown) encoded[i] = HAVENT_SEEN_VALUE;
            else if (task.variables[i].has_integer_range)
                encoded[i] = static_cast<int>(std::int64_t(w[i]) - task.variables[i].integer_min);
            else encoded[i] = enum_ids[i].at(w[i]);
        }
        // The projection loop passes counterfactuals using reused buffers; a
        // pointer comparison would reuse the wrong encoding after a mutation.
        last = w;
    }
    bool visible(const World& w, int agent, int variable) {
        encode(w);
        return is_visible(task, encoded, agents[agent], variable);
    }
};

void install_observer(const std::string& domain, const std::string& problem,
                      const std::string& registered, const Symbols& s,
                      const std::vector<Variable>& variables, Model& m) {
    if (!registered.empty()) {
        if (registered == ALL_VISIBLE_MODEL) {
            m.visible = [](const World&, int, int){ return true; };
        } else {
            auto observer = std::make_shared<RegisteredObserver>(registered, domain, problem, s, variables, m);
            m.visible = [observer](const World& w, int a, int v){ return observer->visible(w,a,v); };
        }
        return;
    }
    std::vector<std::vector<Observation>> table;
    for (const auto& viewer : m.agents) {
        auto& observations = table.emplace_back();
        auto slot = [&](const std::string& name) { return lookup(s.variables, name, "observer variable"); };
        for (const auto& v : variables) {
            auto& o = observations.emplace_back();
            if (domain == "group_number") {
                if (v.schema == "peeking") continue;
                if (v.schema != "num") bad("unknown Number variable " + v.schema);
                o.rule = ViewRule::Peeking;
                o.room = slot("peeking " + viewer);
            } else {
                if (v.schema == "agent_at") continue;
                if ((v.schema != "secret" && v.schema != "shared") || v.arguments.size() != 1)
                    bad("unknown group Grapevine variable " + v.schema);
                const auto& owner = v.arguments.front();
                if (v.schema == "secret" && owner == viewer) continue;
                o.rule = v.schema == "shared" ? ViewRule::GroupShared : ViewRule::GroupSecret;
                o.room = slot("agent_at " + viewer);
                o.speaker_room = slot("shared " + owner);
            }
        }
    }
    const Value truth = domain == "group_number" ? lookup(s.labels, std::string("t"), "peeking literal") : 0;
    m.visible = [table=std::move(table),truth](const World& world, int a, int v) {
        return table[a][v].visible(world, truth);
    };
}

} // namespace

Model load_fpddl(const std::filesystem::path& domain_path, const std::filesystem::path& problem_path) {
    const auto domain = Reader(domain_path.string()).document();
    const auto problem = Reader(problem_path.string()).document();
    const auto& name = section(domain, "domain").at(1).word();
    if (section(problem, ":domain").at(1).word() != name) bad("domain and problem names do not match");
    std::string registered;
    if (name != "group_number" && name != "group_grapevine") {
        registered = read_visibility_model(domain_path);
        if (!has_boolean_visibility_model(registered))
            bad("group queries require boolean visibility; computed observer '" + registered + "' cannot pool observations");
    }
    for (const auto& e : problem.items) {
        if (!e.list) continue;
        if (e.headed(":nesting") || e.headed(":agent_spec"))
            bad("bounded perspectives are unsupported by the group solver");
        if (!e.headed("problem") && !e.headed(":domain") && !e.headed(":agents") && !e.headed(":objects") &&
            !e.headed(":ranges") && !e.headed(":init") && !e.headed(":goal") && !e.headed(":rules"))
            bad("unsupported problem section " + e.at(0).word());
    }
    Entities entities(section(domain, ":types"));
    Model m;
    m.stutter_invariant = true;
    Symbols s;
    for (const auto& [agent, type] : typed(section(problem, ":agents"), 1, true)) {
        entities.add(agent, type);
        s.agents.emplace(agent, static_cast<int>(m.agents.size()));
        m.agents.push_back(agent);
    }
    for (const auto& [object, type] : typed(section(problem, ":objects"), 1, true))
        entities.add(object, type);
    parse_ranges(section(problem, ":ranges"), s);
    std::vector<Variable> variables;
    const auto& functions = section(domain, ":functions");
    for (size_t i = 1; i < functions.items.size(); ++i) {
        const auto& function = functions.at(i);
        const auto& schema = function.at(0).word();
        const auto& range = lookup(s.ranges, schema, "function range");
        const auto params = typed(function, 1, true);
        entities.ground(params, [&](const Bindings& bound) {
            const auto key = ground_name(schema, params, bound);
            if (!s.variables.emplace(key, static_cast<int>(m.variables.size())).second)
                bad("duplicate function " + key);
            m.variables.push_back(key);
            s.variable_ranges.push_back(range);
            auto& v = variables.emplace_back();
            v.schema = schema;
            for (const auto& p : params) v.arguments.push_back(bound.at(p.first));
        });
    }
    m.initial.assign(m.variables.size(), unseen);
    for (const auto& e : problem.items) if (e.headed(":rules")) {
        // An explicit static rule is the default retrieval rule in FPDDL.
        for (std::size_t i=1; i<e.items.size(); ++i) {
            const auto& rule = e.at(i);
            if (!rule.headed("static") || rule.items.size() != 3 || !rule.at(2).is("[]"))
                bad("unsupported transition rule " + rule.str());
            s.variable(rule.at(1), {});
        }
    }
    const auto& init = section(problem, ":init");
    for (size_t i = 1; i < init.items.size(); ++i) {
        const auto& entry = init.at(i);
        if (!entry.headed("assign") || entry.items.size() != 3) bad("invalid initial assignment " + entry.str());
        auto slot = s.variable(entry.at(1), {});
        if (m.initial[slot] != unseen) bad("duplicate initial assignment " + entry.str());
        Value v = s.literal(entry.at(2).word(), slot);
        if (!s.variable_ranges.at(slot).accepts(v)) bad("initial value out of range " + entry.str());
        m.initial[slot] = v;
    }
    for (size_t i = 0; i < m.variables.size(); ++i)
        if (m.initial[i] == unseen) bad("missing initial value for " + m.variables[i]);
    install_observer(name, section(problem,"problem").at(1).word(), registered, s, variables, m);
    const auto& goal = section(problem, ":goal");
    if (goal.items.size() != 2) bad("expected a goal expression with conjuncts");
    each_conjunct(goal.at(1), [&](const Expr& e) {
        m.goals.push_back(formula(e, {}, s));
        m.goal_names.push_back(e.str());
    });
    for (const auto& item : domain.items) {
        if (!item.list) continue;
        if (item.headed("domain") || item.headed(":types") || item.headed(":functions")) continue;
        if (!item.headed(":action")) bad("unsupported domain section " + item.at(0).word());
        for (size_t i = 2; i < item.items.size(); i += 2) {
            const auto& k = item.at(i);
            if (!k.is(":parameters") && !k.is(":precondition") && !k.is(":effect")) bad("unknown action field " + k.str());
        }
        const auto params = typed(action_section(item, ":parameters"), 0, true);
        entities.ground(params, [&](const Bindings& bound) { m.actions.push_back(make_action(item, params, bound, s)); });
    }
    std::sort(m.actions.begin(), m.actions.end(), [](const auto& a, const auto& b) { return a.name < b.name; });
    auto repeated = std::adjacent_find(m.actions.begin(), m.actions.end(), [](const auto& a, const auto& b) {
        return a.name == b.name;
    });
    if (repeated != m.actions.end()) bad("duplicate action " + repeated->name);
    return m;
}
} // namespace gjp
