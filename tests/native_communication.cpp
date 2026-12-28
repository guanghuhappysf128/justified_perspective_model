// Native counterpart of tools/check_communication_privacy.py.
#include "jpm/fpddl.hpp"
#include "jpm/transition.hpp"
#include "jpm/visibility.hpp"

#include <algorithm>
#include <filesystem>
#include <iostream>
#include <stdexcept>

namespace fs = std::filesystem;

namespace {
void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

struct Trace {
    Task task;
    StateSequence path;

    explicit Trace(const fs::path& problem)
        : task(load_individual_fpddl((problem.parent_path() / "domain.pddl").string(), problem.string())),
          path{task.initial_state} {}

    void step(const std::string& name) {
        const auto it = std::find_if(task.actions.begin(), task.actions.end(),
                                    [&](const Action& a) { return a.name == name; });
        EvalContext context;
        require(it != task.actions.end() && is_applicable(task, path, *it, context), "inapplicable " + name);
        auto next = successor(task, path, *it, context);
        require(next.has_value(), "no successor for " + name);
        path.push_back(std::move(*next));
    }

    void belief(const std::string& query, const std::string& field, const std::string& expected) {
        EvalContext context;
        EpFormula formula;
        formula.kind = FormulaKind::Jp;
        formula.query = query;
        formula.variable = lookup_var(task, field);
        const int actual = evaluate_jp_formula(task, path, formula, context);
        require(actual == (expected.empty() ? HAVENT_SEEN_VALUE :
                           encode_value(task.variables.at(formula.variable), expected)),
                "unexpected belief for " + query + " " + field);
    }

    void grapevine() {
        auto announce = [&](const std::string& action, const std::string& listener,
                            const std::string& outsider, const std::string& message) {
            const auto outside = observe_state(task, path.back(), outsider);
            step(action);
            require(observe_state(task, path.back(), outsider) == outside, "an outsider saw " + action);
            const auto inside = observe_state(task, path.back(), listener);
            require(state_value_is(task, inside, "shared_value as", message), "listener missed " + action);
            step("quiet as");
            require(observe_state(task, path.back(), outsider) == outside, "an outsider saw quiet");
            require(observe_state(task, path.back(), listener).at(lookup_var(task, "shared_value as"))
                    == UNSEEN_VALUE, "message visible during quiet");
            belief("b [" + listener + "]", "shared_value as", message);
        };
        step("move_right c");
        announce("sharing_own_secret a as", "b", "c", "t");
        step("move_left c");
        belief("b [c]", "shared_value as", "");
        step("move_right c");
        announce("lying_own_secret a as", "b", "c", "f");
        step("move_right b");
        announce("sharing_others_secret b as", "c", "a", "f");
        step("move_left b");
        announce("sharing_own_secret a as", "b", "c", "t");
        belief("b [c] b [b]", "shared_value as", "f");
        step("move_right a");
        announce("sharing_others_secret b as", "d", "a", "t");
        announce("lying_own_secret a as", "c", "b", "f");
        belief("b [a] b [b]", "shared_value as", "t");
    }

    void corridor() {
        const auto silence = [&] {
            for (const auto& agent : task.agent_names) {
                auto obs = observe_state(task, path.back(), agent);
                require(obs.at(lookup_var(task, "shared_loc s")) == UNSEEN_VALUE &&
                        obs.at(lookup_var(task, "shared_value s")) == UNSEEN_VALUE, "visible during silence");
            }
        };
        silence();
        step("move_right a");
        step("sense a s");
        step("move_left a");
        const auto before = observe_state(task, path.back(), "c");
        step("shout_truth a s");
        require(observe_state(task, path.back(), "c") == before, "C observed a distant shout");
        belief("b [c]", "shared_value s", "");
        for (int i = 0; i < 3; ++i) {
            step("move_right a");
            silence();
        }
        step("shout_lie a s");
        belief("b [b]", "shared_value s", "t");
        belief("b [c]", "shared_value s", "f");
        step("shout_truth a s");
        step("move_left a");
        silence();
        step("move_left a");
        step("shout_lie a s");
        step("sense a s");
        silence();
        belief("b [b]", "shared_value s", "f");
    }
};
}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    for (const auto* folder : {"benchmarks/grapevine", "converted_from_epddl/grapevine",
                               "benchmarks/corridor", "benchmarks/new_corridor"}) {
        auto domain = fs::path(argv[1]) / folder;
        int count = 0;
        for (const auto& entry : fs::directory_iterator(domain)) {
            auto path = entry.path();
            if (path.extension() != ".pddl" || path.filename() == "domain.pddl") continue;
            try {
                Trace trace(path);
                if (domain.filename() == "grapevine") trace.grapevine();
                else trace.corridor();
                ++count;
            } catch (const std::exception& e) {
                std::cerr << path << " " << e.what() << '\n';
                return 1;
            }
        }
        if (!count) return 1;
        std::cout << folder << " passed " << count << " replays\n";
    }
}
