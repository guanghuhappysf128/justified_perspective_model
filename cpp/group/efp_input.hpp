#pragma once

#include <algorithm>
#include <cctype>
#include <fstream>
#include <map>
#include <memory>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace gjp::efp_input {

enum class Op { atom, neg, both, either, belief, common };
struct Expr;
using E = std::shared_ptr<const Expr>;
struct Expr {
    Op op;
    std::string name;
    std::vector<std::string> members;
    E left, right;
};

inline E node(Op op, E left, E right = {}) {
    return std::make_shared<Expr>(Expr{op, {}, {}, std::move(left), std::move(right)});
}
inline bool same_expression(const E& a, const E& b) {
    if (!a || !b) return a == b;
    return a->op == b->op && a->name == b->name && a->members == b->members &&
           same_expression(a->left,b->left) && same_expression(a->right,b->right);
}

// The source uses comma for conjunction as well as for separating an agent
// from the scope of B and C. Parse the scope inside its own parentheses.
class Parser {
    const std::string& text;
    std::size_t pos = 0;
    void whitespace() {
        while (pos < text.size() && std::isspace(static_cast<unsigned char>(text[pos]))) ++pos;
    }
    bool take(char ch) {
        whitespace();
        if (pos == text.size() || text[pos] != ch) return false;
        ++pos;
        return true;
    }
    void need(char ch) {
        if (!take(ch)) throw std::runtime_error("Expected '" + std::string(1, ch) + "' in " + text);
    }
    E term() {
        if (take('-')) return node(Op::neg, term());
        if (take('(')) {
            E e = disjunction();
            need(')');
            return e;
        }
        auto name = word();
        if ((name == "B" || name == "C") && take('(')) {
            std::vector<std::string> members;
            if (name == "B") members.push_back(word());
            else {
                need('[');
                do { members.push_back(word()); } while (take(','));
                need(']');
            }
            need(',');
            E scope = disjunction();
            need(')');
            return std::make_shared<Expr>(Expr{name == "B" ? Op::belief : Op::common,
                                               {}, std::move(members), std::move(scope), {}});
        }
        return std::make_shared<Expr>(Expr{Op::atom, std::move(name), {}, {}, {}});
    }
    E conjunction() {
        E e = term();
        while (take(',')) e = node(Op::both, e, term());
        return e;
    }
    E disjunction() {
        E e = conjunction();
        while (take('|')) e = node(Op::either, e, conjunction());
        return e;
    }
public:
    explicit Parser(const std::string& input) : text(input) {}
    std::string word() {
        whitespace();
        std::size_t start = pos;
        while (pos < text.size() && (std::isalnum(static_cast<unsigned char>(text[pos])) || text[pos] == '_')) ++pos;
        if (pos == start) throw std::runtime_error("Expected name in " + text);
        return text.substr(start, pos-start);
    }
    bool done() { whitespace(); return pos == text.size(); }
    void finish() {
        if (!done()) throw std::runtime_error("Unexpected trailing input in " + text);
    }
    E expression() {
        E e = disjunction();
        finish();
        return e;
    }
    std::vector<std::string> list() {
        std::vector<std::string> names;
        do { names.push_back(word()); } while (take(','));
        finish();
        return names;
    }
    E optional_guard() {
        if (done()) return {};
        if (word() != "if") throw std::runtime_error("Expected if in " + text);
        return expression();
    }
    bool minus() { return take('-'); }
    bool comma() { return take(','); }
};

inline void flatten(const E& e, Op op, std::vector<E>& out) {
    if (e->op == op) {
        flatten(e->left, op, out);
        flatten(e->right, op, out);
    } else out.push_back(e);
}

inline std::pair<std::string, bool> literal(const E& e) {
    if (e->op == Op::atom) return {e->name, true};
    if (e->op == Op::neg && e->left->op == Op::atom) return {e->left->name, false};
    throw std::runtime_error("Expected a ground fluent literal");
}

struct Effect { std::string fluent; bool value; E guard; };
struct Observer { std::string agent; bool partial; E guard; };
struct Action {
    E guard;
    bool guard_declared = false;
    std::vector<Effect> effects;
    std::vector<Observer> observers;
    std::string information;
    bool announcement = false;
};
struct Input {
    std::vector<std::string> fluents, agents;
    std::map<std::string, Action> actions;
    std::vector<E> initial;
    std::vector<std::pair<std::string, E>> goals;
};

inline Input read(const std::string& path) {
    std::ifstream file(path);
    if (!file) throw std::runtime_error("Cannot open EFP input " + path);
    std::string all, line;
    while (std::getline(file, line)) all += line.substr(0, line.find('%')) + " ";
    if (all.compare(0, 3, "\xef\xbb\xbf") == 0) all.erase(0, 3);
    // A first pass collects declarations, including declared actions without
    // argument lists. The same input can distribute them over many lines.
    Input in;
    std::vector<std::string> rules;
    for (std::size_t i = 0; i < all.size();) {
        auto end = all.find(';', i);
        std::string statement = all.substr(i, end == std::string::npos ? end : end - i);
        Parser p(statement);
        if (!p.done()) {
            if (end == std::string::npos) throw std::runtime_error("EFP declaration is missing ';'");
            std::string word = p.word();
            if (word == "agent" || word == "fluent") {
                auto& list = word == "agent" ? in.agents : in.fluents;
                for (auto& name : p.list()) {
                    if (std::find(list.begin(), list.end(), name) == list.end()) list.push_back(name);
                }
            } else if (word == "action") {
                for (const auto& name : p.list()) in.actions.try_emplace(name);
            } else if (word == "initially") in.initial.push_back(p.expression());
            else if (word == "goal") {
                auto label = statement.substr(statement.find("goal") + 4);
                label.erase(0, label.find_first_not_of(" \n\r\t"));
                in.goals.emplace_back(label, p.expression());
            } else rules.push_back(statement);
        }
        if (end == std::string::npos) break;
        i = end + 1;
    }
    if (in.agents.empty() || in.fluents.empty() || in.actions.empty() || in.goals.empty())
        throw std::runtime_error("EFP input requires agents, fluents, actions and goals");
    auto action = [&](const std::string& name) -> Action& {
        auto it = in.actions.find(name);
        if (it == in.actions.end()) throw std::runtime_error("Undeclared EFP action: " + name);
        return it->second;
    };
    for (const auto& stmt : rules) {
        Parser p(stmt);
        auto name = p.word();
        auto verb = p.word();
        if (name == "executable") {
            Action& a = action(verb);
            auto guard = p.optional_guard();
            if (a.guard_declared && !same_expression(a.guard,guard))
                throw std::runtime_error("Distinct repeated executability clauses for " + verb);
            a.guard_declared = true;
            a.guard = std::move(guard);
        } else if (verb == "observes" || verb == "aware_of") {
            if (std::find(in.agents.begin(), in.agents.end(), name) == in.agents.end())
                throw std::runtime_error("Undeclared EFP observer " + name);
            action(p.word()).observers.push_back({name, verb == "aware_of", p.optional_guard()});
        } else if (verb == "causes") {
            std::vector<Effect> effects;
            do {
                bool positive = !p.minus();
                effects.push_back({p.word(), positive, {}});
            } while (p.comma());
            auto guard = p.optional_guard();
            for (auto& effect : effects) {
                effect.guard = guard;
                action(name).effects.push_back(std::move(effect));
            }
        } else if (verb == "determines" || verb == "announces") {
            Action& a = action(name);
            if (!a.information.empty()) throw std::runtime_error("Multiple information outcomes: " + stmt);
            a.announcement = verb == "announces";
            a.information = p.word();
            p.finish();
        } else throw std::runtime_error("Unsupported EFP declaration: " + stmt);
    }
    for (const auto& [name, a] : in.actions) if (!a.guard_declared)
        throw std::runtime_error("Missing executability for " + name);
    return in;
}
}  // namespace gjp::efp_input
