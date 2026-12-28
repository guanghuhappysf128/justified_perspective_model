#pragma once

#include "jpm/cost.hpp"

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
#include <vector>

namespace fpddl {
[[noreturn]] inline void bad(const std::string& what) {
    throw std::runtime_error("FPDDL: " + what);
}

struct Expr {
    bool list = false;
    std::string atom;
    std::vector<Expr> items;
    unsigned line = 0;

    const Expr& at(size_t index) const {
        if (!list || index >= items.size()) {
            bad("incomplete expression at line " + std::to_string(line));
        }
        return items[index];
    }
    const std::string& word() const {
        if (list) bad("expected a name at line " + std::to_string(line));
        return atom;
    }
    bool is(const char* s) const { return !list && atom == s; }
    bool headed(const char* s) const { return list && !items.empty() && items[0].is(s); }
    std::string str() const {
        if (!list) return atom;
        std::string result = "(";
        for (size_t i = 0; i < items.size(); ++i) {
            if (i) result += " ";
            result += items[i].str();
        }
        return result + ")";
    }
};

class Reader {
    std::string text;
    size_t pos = 0;
    unsigned line = 1;
    void skip() {
        while (pos < text.size()) {
            char c = text[pos];
            if (c == ';') {
                while (pos < text.size() && text[pos] != '\n') ++pos;
            } else if (std::isspace(static_cast<unsigned char>(c)) || c == ',') {
                if (c == '\n') ++line;
                ++pos;
            } else break;
        }
    }
    Expr read() {
        skip();
        if (pos == text.size()) bad("unexpected end of input");
        Expr out;
        out.line = line;
        char c = text[pos];
        if (c == '(') {
            out.list = true;
            ++pos;
            skip();
            while (pos < text.size() && text[pos] != ')') {
                out.items.push_back(read());
                skip();
            }
            if (pos == text.size()) bad("unclosed expression at line " + std::to_string(out.line));
            ++pos;
        } else if (c == ')') {
            bad("unexpected closing parenthesis at line " + std::to_string(line));
        } else if (c == '"' || c == '\'' || c == '[') {
            char close = c == '[' ? ']' : c;
            size_t begin = pos++;
            while (pos < text.size() && text[pos] != close) {
                if (text[pos++] == '\n') ++line;
            }
            if (pos == text.size()) bad("unclosed literal at line " + std::to_string(out.line));
            out.atom = text.substr(begin, ++pos - begin);
        } else {
            size_t begin = pos;
            while (pos < text.size() && !std::isspace(static_cast<unsigned char>(text[pos])) &&
                   text[pos] != ';' && text[pos] != '(' && text[pos] != ')' && text[pos] != ',') ++pos;
            out.atom = text.substr(begin, pos - begin);
        }
        return out;
    }
public:
    explicit Reader(const std::string& path) {
        std::ifstream in(path);
        if (!in) bad("cannot open " + path);
        std::ostringstream buffer;
        buffer << in.rdbuf();
        text = buffer.str();
        std::transform(text.begin(), text.end(), text.begin(),
                       [](unsigned char c) { return char(std::tolower(c)); });
    }
    Expr document() {
        Expr root = read();
        skip();
        if (pos != text.size() || !root.headed("define")) bad("expected one (define ...) document");
        return root;
    }
};

inline const Expr& section(const Expr& root, const char* name) {
    const Expr* match = nullptr;
    for (const auto& e : root.items) {
        if (e.headed(name)) {
            if (match) bad(std::string("duplicate section ") + name);
            match = &e;
        }
    }
    if (!match) bad(std::string("missing section ") + name);
    return *match;
}

using Bindings = std::map<std::string,std::string>;
using Typed = std::vector<std::pair<std::string,std::string>>;

inline Typed typed(const Expr& e, size_t first, bool require_types) {
    Typed out;
    std::vector<std::string> names;
    for (size_t i = first; i < e.items.size(); ++i) {
        const auto& name = e.at(i).word();
        if (name != "-") {
            names.push_back(name);
            continue;
        }
        if (names.empty()) bad("missing name before - in " + e.str());
        const auto& type = e.at(++i).word();
        for (const auto& n : names) out.emplace_back(n, type);
        names.clear();
    }
    if (require_types && !names.empty()) bad("missing type in " + e.str());
    for (const auto& n : names) out.emplace_back(n, "");
    return out;
}

inline std::vector<std::string> split_list(const std::string& s) {
    if (s.size() < 2 || s.front() != '[' || s.back() != ']') bad("expected bracketed list in " + s);
    std::vector<std::string> result;
    size_t start = 1;
    while (start < s.size()) {
        size_t end = s.find_first_of(",]", start);
        if (end == std::string::npos) bad("malformed list " + s);
        auto value = s.substr(start, end - start);
        size_t a = value.find_first_not_of(" \t\r\n");
        if (a == std::string::npos) bad("empty list entry in " + s);
        result.push_back(value.substr(a, value.find_last_not_of(" \t\r\n") + 1 - a));
        start = end + 1;
    }
    return result;
}

inline std::string value_name(const std::string& atom) {
    if (atom.size() >= 2 && (atom.front() == '\'' || atom.front() == '"') && atom.front() == atom.back())
        return atom.substr(1, atom.size() - 2);
    return atom;
}

inline int integer(const std::string& atom) {
    int n;
    auto result = std::from_chars(atom.data(), atom.data() + atom.size(), n);
    if (result.ec != std::errc() || result.ptr != atom.data() + atom.size()) bad("invalid integer " + atom);
    return n;
}

inline std::string resolve(const std::string& name, const Bindings& bindings) {
    if (name.empty() || name.front() != '?') return name;
    auto it = bindings.find(name);
    if (it == bindings.end()) bad("unbound parameter " + name);
    return it->second;
}

inline std::string variable_name(const Expr& e, const Bindings& bindings) {
    std::string key = e.at(0).word();
    for (size_t i = 1; i < e.items.size(); ++i) key += " " + resolve(e.at(i).word(), bindings);
    return key;
}

// Validate scalar fields once per schema, even if it has no ground instances.
inline ActionCost action_cost(const Expr& action) {
    ActionCost cost = 1;
    bool specified = false;
    for (size_t i = 2; i < action.items.size(); i += 2) {
        const auto& field = action.at(i);
        if (field.is(":cost")) {
            if (specified) bad("duplicate :cost in " + action.at(1).word());
            specified = true;
            if (i + 1 == action.items.size()) bad("missing :cost value in " + action.at(1).word());
            cost = parse_action_cost(action.at(i + 1).word());
        } else if (!field.is(":parameters") && !field.is(":precondition") && !field.is(":effect")) {
            bad("unknown action field " + field.str() + " in " + action.at(1).word());
        }
    }
    return cost;
}

inline const Expr& action_section(const Expr& action, const char* name) {
    for (size_t k = 2; k + 1 < action.items.size(); k += 2)
        if (action.at(k).is(name)) return action.at(k+1);
    bad("missing " + std::string(name) + " in " + action.at(1).word());
}

// Accept the surface FPDDL bare list of conjuncts and the explicit (and ...) spelling.
template<class Fn>
void each_conjunct(const Expr& e, Fn emit) {
    if (!e.list) bad("expected a conjunction at line " + std::to_string(e.line));
    if (e.items.empty()) return;
    if (!e.at(0).list && !e.headed("and")) {
        emit(e);
    } else {
        for (size_t i = e.headed("and") ? 1 : 0; i < e.items.size(); ++i)
            emit(e.at(i));
    }
}

template<class Map>
auto const& lookup(const Map& map, const std::string& name, const char* kind) {
    auto it = map.find(name);
    if (it == map.end()) bad(std::string("undeclared ") + kind + " " + name);
    return it->second;
}

class Entities {
    std::map<std::string,std::string> parents;
    Typed names;
public:
    explicit Entities(const Expr& types) {
        size_t begin = 1;
        while (begin < types.items.size()) {
            size_t end = begin + 1;
            while (end < types.items.size() && types.at(end).line == types.at(begin).line) ++end;
            Expr row;
            row.list = true;
            row.items.assign(types.items.begin()+begin, types.items.begin()+end);
            for (const auto& [type, parent] : typed(row, 0, false)) {
                // In FPDDL an explicitly listed root may also occur as a parent.
                if (!parents.emplace(type, parent).second) bad("duplicate type " + type);
            }
            begin = end;
        }
        for (const auto& [type, parent] : parents) {
            std::set<std::string> seen;
            auto t = type;
            while (!t.empty()) {
                if (!seen.insert(t).second) bad("cyclic parent for type " + type);
                t = lookup(parents, t, "type");
            }
        }
    }
    void add(const std::string& name, const std::string& type) {
        lookup(parents, type, "type");
        for (const auto& entry : names) if (entry.first == name) bad("duplicate entity " + name);
        names.emplace_back(name, type);
    }
    void ground(const Typed& params, std::function<void(const Bindings&)> visit) const {
        Bindings bound;
        std::function<void(size_t)> bind = [&](size_t i) {
            if (i == params.size()) { visit(bound); return; }
            const auto& [parameter, type] = params[i];
            lookup(parents, type, "type");
            if (bound.count(parameter)) bad("repeated parameter " + parameter);
            for (const auto& [entity, declared_type] : names) {
                auto t = declared_type;
                while (!t.empty() && t != type) t = parents.at(t);
                if (t.empty()) continue;
                bound[parameter] = entity;
                bind(i+1);
                bound.erase(parameter);
            }
        };
        bind(0);
    }
};

inline std::string ground_name(std::string base, const Typed& params, const Bindings& bound) {
    for (const auto& p : params) base += " " + bound.at(p.first);
    return base;
}

} // namespace fpddl
