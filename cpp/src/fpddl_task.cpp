#include "jpm/fpddl.hpp"
#include "jpm/visibility.hpp"
#include "fpddl_syntax.hpp"

namespace {
using namespace fpddl;

bool has_group_query(const Expr& e) {
    if (e.headed("@ep") || e.headed("@jp")) {
        const auto& raw = e.at(1).at(0).word();
        if (raw.size() < 2) return false;
        std::istringstream prefix(raw.substr(1, raw.size()-2));
        std::string op, list;
        while (prefix >> op) {
            if (e.headed("@ep") && !(prefix >> op)) break; // signed layer
            if (op == "eb" || op == "db" || op == "cb") return true;
            prefix >> std::ws;
            if (prefix.get() != '[' || !std::getline(prefix, list, ']')) break;
        }
    }
    return std::any_of(e.items.begin(), e.items.end(), has_group_query);
}

// The individual evaluator uses per-variable value IDs. Construct that same
// Task representation directly from FPDDL for every existing search algorithm.
Variable variable_domain(const Expr& r) {
    Variable v;
    v.type = parse_var_type(r.at(1).word());
    const auto& arg = r.at(2).word();
    if (v.type == VarType::Integer) {
        const auto limits = split_list(arg);
        if (limits.size() != 2) bad("expected integer range " + r.str());
        v.has_integer_range = true;
        v.integer_min = integer(limits.at(0));
        v.integer_max = integer(limits.at(1));
        if (v.integer_min > v.integer_max) bad("invalid range " + r.str());
        for (std::int64_t n = v.integer_min; n <= v.integer_max; ++n) ensure_value(v, std::to_string(n));
    } else if (v.type == VarType::Enumerate) {
        for (const auto& name : split_list(arg)) ensure_value(v, value_name(name));
    } else if (v.type == VarType::String) {
        ensure_value(v, "");
    } else if (v.type == VarType::Boolean) {
        ensure_value(v, "true");
        ensure_value(v, "false");
    } else bad("unsupported individual solver range " + r.str());
    return v;
}

Op relation(const Expr& e) {
    if (e.is("=")) return Op::Equal;
    if (e.is("!=")) return Op::NotEqual;
    if (e.is("<")) return Op::Less;
    if (e.is("<=")) return Op::LessEqual;
    if (e.is(">")) return Op::Greater;
    if (e.is(">=")) return Op::GreaterEqual;
    bad("unsupported comparison " + e.str());
}

struct Compiler {
    Task task;

    int slot(const Expr& e, const Bindings& b) const {
        return lookup_var(task, variable_name(e, b));
    }
    std::string modality(const Expr& wrapper, const Bindings& b, bool scalar) const {
        const auto& raw = wrapper.at(0).word();
        if (wrapper.items.size() != 1 || raw.size() < 2 || raw.front() != '"' || raw.back() != '"')
            bad("expected a quoted modality in " + wrapper.str());
        std::istringstream words(raw.substr(1,raw.size()-2));
        std::string query, word;
        while (words >> word) {
            if (!query.empty()) query += " ";
            if (!scalar) {
                if (word != "+" && word != "!" && word != "$") bad("missing sign in " + raw);
                query += word + " ";
                if (!(words >> word)) bad("missing operator in " + raw);
            }
            if (word != "b" && word != "k" && word != "s")
                bad("unsupported individual modality " + word + " in " + raw);
            query += word + " ";
            words >> std::ws;
            if (words.get() != '[' || !std::getline(words,word,']') || words.eof()) bad("expected agent list in " + raw);
            const auto names = split_list("[" + word + "]");
            if (names.size() != 1) bad("individual modality requires one agent in " + raw);
            auto agent = resolve(names[0], b);
            if (!task.agent_names.count(agent)) bad("unknown agent " + agent);
            query += "[" + agent + "]";
        }
        if (query.empty()) bad("empty individual modality");
        return query;
    }
    std::shared_ptr<EpFormula> epistemic(const Expr& lhs, const Bindings& b) {
        if (lhs.items.size() != 3) bad("malformed epistemic expression " + lhs.str());
        auto f = std::make_shared<EpFormula>();
        const bool scalar = lhs.headed("@jp");
        f->kind = scalar ? FormulaKind::Jp : FormulaKind::Ep;
        f->query = modality(lhs.at(1), b, scalar);
        if (scalar) f->variable = slot(lhs.at(2), b);
        else f->varphi = std::make_shared<Condition>(condition(lhs.at(2), b));
        task.has_epistemic_formulas = true;
        return f;
    }
    Condition condition(const Expr& e, const Bindings& b) {
        if (e.items.size() != 3) bad("invalid comparison " + e.str());
        const auto& lhs = e.at(1);
        const auto& rhs = e.at(2);
        Condition c;
        c.op = relation(e.at(0));
        if (lhs.headed("@ep") || lhs.headed("@jp")) {
            c.kind = ConditionKind::Epistemic;
            c.epistemic = epistemic(lhs, b);
            if (lhs.headed("@ep")) {
                if (c.op != Op::Equal && c.op != Op::NotEqual) bad("@ep requires equality or inequality");
                c.target_ternary = parse_ternary(rhs.word());
                return c;
            }
        } else c.var = slot(lhs, b);
        if (rhs.list) {
            c.target_is_var = true;
            c.target_var = slot(rhs, b);
        } else {
            auto& var = task.variables[c.epistemic ? c.epistemic->variable : c.var];
            const auto literal = value_name(rhs.word());
            if (var.type == VarType::String && literal != "jp.none") ensure_value(var,literal);
            c.value = parse_special_or_encoded_value(var, literal);
        }
        return c;
    }
    Effect effect(const Expr& e, const Bindings& b) {
        if (e.items.size() != 3) bad("invalid effect " + e.str());
        Effect out;
        out.target = slot(e.at(1), b);
        out.effect = parse_effect_kind(e.at(0).word());
        const auto& rhs = e.at(2);
        if (rhs.headed("@jp")) {
            if (out.effect != EffectKind::Assign) bad("epistemic arithmetic is unsupported");
            out.update = UpdateKind::Epistemic;
            out.epistemic = epistemic(rhs, b);
        } else if (rhs.list) {
            out.update = UpdateKind::Ontic;
            out.source_var = slot(rhs,b);
        } else {
            out.literal_value = value_name(rhs.word());
            auto& v = task.variables[out.target];
            if (out.effect == EffectKind::Assign) {
                out.value = v.type == VarType::String ? ensure_value(v, out.literal_value) : encode_value(v, out.literal_value);
            }
        }
        return out;
    }
};

// The exported IR sorted its source expressions before substituting parameters.
std::vector<const Expr*> ordered_clauses(const Expr& e) {
    std::map<std::string,const Expr*> ordered;
    each_conjunct(e, [&](const Expr& child) { ordered[child.str()] = &child; });
    std::vector<const Expr*> result;
    for (const auto& entry : ordered) result.push_back(entry.second);
    return result;
}

void explicit_nesting(Task& task, const Expr& section) {
    task.nesting_base.emplace();
    for (size_t i = 1; i < section.items.size(); ++i) {
        const auto& path = section.at(i).word();
        size_t begin = 0;
        std::vector<std::string> agents;
        for (;;) {
            size_t end = path.find('-',begin);
            const auto name = path.substr(begin,end-begin);
            if (!task.nesting_levels.count(name) || (!agents.empty() && agents.back() == name))
                bad("invalid explicit nesting chain " + path);
            agents.push_back(name);
            if (end == std::string::npos) break;
            begin = end+1;
        }
        for (size_t j=0; j<agents.size(); ++j)
            if (std::size_t(task.nesting_levels.at(agents[j])) < agents.size()-j)
                bad("explicit nesting chain exceeds the agent's level: " + path);
        task.nesting_base->insert(path);
    }
    task.nesting_levels.clear();
}
}

bool fpddl_requires_groups(const std::string& domain, const std::string& problem) {
    const auto d = fpddl::Reader(domain).document();
    const auto& name = fpddl::section(d, "domain").at(1).word();
    return name == "group_number" || name == "group_grapevine" || has_group_query(d) ||
           has_group_query(fpddl::Reader(problem).document());
}

Task load_individual_fpddl(const std::string& domain_path, const std::string& problem_path) {
    using namespace fpddl;
    const auto d = Reader(domain_path).document();
    const auto p = Reader(problem_path).document();
    Compiler c;
    auto& t = c.task;
    t.domain = section(d,"domain").at(1).word();
    t.problem = section(p,"problem").at(1).word();
    t.visibility_model = read_visibility_model(domain_path);
    if (section(p,":domain").at(1).word() != t.domain) bad("domain and problem names do not match");
    Entities entities(section(d, ":types"));
    for (const auto& [agent,type] : typed(section(p,":agents"), 1, true)) {
        entities.add(agent,type);
        t.agent_names.insert(agent);
    }
    for (const auto& [object,type] : typed(section(p,":objects"), 1, true)) entities.add(object,type);
    std::map<std::string,Variable> ranges, vars;
    const auto& rs = section(p,":ranges");
    for (size_t i=1; i<rs.items.size(); ++i) {
        const auto& range = rs.at(i);
        if (!ranges.emplace(range.at(0).word(), variable_domain(range)).second) bad("duplicate range " + range.str());
    }
    const auto& fs = section(d,":functions");
    for (size_t i=1; i<fs.items.size(); ++i) {
        const auto& f = fs.at(i);
        const auto& head = f.at(0).word();
        auto params = typed(f, 1, true);
        entities.ground(params,[&](const Bindings& b) {
            Variable variable = lookup(ranges, head, "range");
            variable.name = ground_name(head,params,b);
            variable.schema = head;
            for (const auto& kv : params) variable.arguments.push_back(b.at(kv.first));
            const auto key = variable.name;
            if (!vars.emplace(key, std::move(variable)).second) bad("duplicate variable " + key);
        });
    }
    for (auto& [name,v] : vars) {
        t.var_to_id[name] = static_cast<int>(t.variables.size());
        t.variables.push_back(std::move(v));
    }
    const Expr* explicit_base = nullptr;
    for (const auto& e : p.items) {
        if (!e.list) continue;
        if (e.headed(":agent_spec")) {
            for (size_t i=1; i<e.items.size(); ++i) {
                const auto& decl = e.at(i);
                if (!decl.headed("=") || !decl.at(1).headed("nesting")) bad("unsupported agent specification " + decl.str());
                const auto& agent = decl.at(1).at(1).word();
                int level = integer(decl.at(2).word());
                if (!t.agent_names.count(agent) || level < 1 || !t.nesting_levels.emplace(agent,level).second)
                    bad("invalid nesting specification " + decl.str());
            }
        } else if (e.headed(":nesting")) {
            if (explicit_base) bad("duplicate :nesting");
            explicit_base = &e;
        } else if (e.headed(":rules")) {
            for (size_t i=1; i<e.items.size(); ++i) {
                const auto& rule = e.at(i);
                if (!rule.headed("static") || !rule.at(2).is("[]")) bad("unsupported transition rule " + rule.str());
                c.slot(rule.at(1), {});
            }
        } else if (!e.headed("problem") && !e.headed(":domain") && !e.headed(":agents") && !e.headed(":objects")
                   && !e.headed(":init") && !e.headed(":goal") && !e.headed(":ranges"))
            bad("unsupported individual problem section " + e.at(0).word());
    }
    if (explicit_base) explicit_nesting(t,*explicit_base);
    const auto& init = section(p,":init");
    // Individual JSON tasks default unspecified ground tuples to their first
    // domain value. Converted CC omits the self-communication tuples.
    t.initial_state.assign(t.variables.size(), 0);
    std::vector<bool> initialized(t.variables.size());
    for (size_t i=1; i<init.items.size(); ++i) {
        const auto& entry = init.at(i);
        if (!entry.headed("assign") || entry.items.size() != 3) bad("invalid initial assignment " + entry.str());
        int id = c.slot(entry.at(1), {});
        if (initialized[id]) bad("duplicate initial value for " + t.variables[id].name);
        initialized[id] = true;
        auto& v = t.variables[id];
        const auto literal = value_name(entry.at(2).word());
        t.initial_state[id] = (v.type == VarType::Integer || v.type == VarType::String) ?
            ensure_value(v,literal) : encode_value(v,literal);
    }
    for (const auto* expr : ordered_clauses(section(p,":goal").at(1)))
        t.goals.push_back(c.condition(*expr,{}));
    for (const auto& a : d.items) {
        if (!a.list || a.headed("domain") || a.headed(":types") || a.headed(":functions")) continue;
        if (!a.headed(":action")) bad("unsupported individual domain section " + a.at(0).word());
        for (size_t i=2; i<a.items.size(); i+=2) {
            if (!a.at(i).is(":parameters") && !a.at(i).is(":precondition") && !a.at(i).is(":effect"))
                bad("unsupported field " + a.at(i).str() + " in " + a.at(1).word());
        }
        auto params = typed(action_section(a,":parameters"),0,true);
        auto pre = ordered_clauses(action_section(a,":precondition"));
        auto eff = ordered_clauses(action_section(a,":effect"));
        entities.ground(params, [&](const Bindings& b) {
            Action action;
            action.name = ground_name(a.at(1).word(),params,b);
            for (auto e : pre) action.preconditions.push_back(c.condition(*e,b));
            for (auto e : eff) action.effects.push_back(c.effect(*e,b));
            t.actions.push_back(std::move(action));
        });
    }
    std::sort(t.actions.begin(),t.actions.end(),[](const auto& a,const auto& b) { return a.name < b.name; });
    return std::move(c.task);
}
