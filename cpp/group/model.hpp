#pragma once

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace gjp {
using Value = std::int32_t;
using World = std::vector<Value>;
using History = std::uint32_t;
constexpr Value unknown = std::numeric_limits<Value>::min();
constexpr Value unseen = unknown + 1;
enum class Truth { False, Unknown, True };
enum class Op { Belief, Uniform, Distributed, Common };
enum class Sign { Positive, Negative, Unknown, NotTrue };
enum class Compare { Eq, Ne, Lt, Le, Gt, Ge };
struct Layer {
    Op op = Op::Belief;
    Sign sign = Sign::Positive;
    std::vector<int> members;
};
struct Atom {
    int variable = -1;
    Compare cmp = Compare::Eq;
    Value value = 0;
    int rhs_variable = -1;
    bool test_missing = false;  // literal jp.none supports equality and inequality
};
struct Formula {
    std::vector<Layer> layers;
    Atom atom;
    Truth target = Truth::True;
    bool negate_target = false;  // outer !=, distinct from a negated modal layer
    bool rhs_in_world = false;   // scalar @jp comparison reads its RHS from the queried world
};
class Engine;
struct Action {
    std::string name;
    std::function<bool(Engine&, History)> enabled;
    std::function<std::optional<World>(Engine&, History)> apply;
};
struct Model {
    std::vector<std::string> variables, agents;
    World initial;
    std::vector<Action> actions;
    std::vector<Formula> goals;
    std::vector<std::string> goal_names;
    std::function<bool(const World&, int agent, int variable)> visible;
    // Opt-in only if this adapter's complete world determines the truth of every
    // supported query after every suffix of actions. Group histories are the default.
    bool current_world_sufficient = false;
    // State-based callbacks and GJP queries are invariant to repeating one
    // consecutive complete world, including its event and observation fields.
    bool stutter_invariant = false;
};
struct Options {
    std::string search = "bfsdc";
    int max_depth = -1;
    double seconds = 60;
    std::size_t memory_mib = 8192;
};
struct Result {
    std::string status;  // SUCC, INVALID, UNSOLVED, DEPTH_LIMIT, TIMEOUT, MEMORYOUT
    std::vector<std::string> plan;
    std::vector<bool> goal_results;
    std::vector<Truth> goal_values;
    std::uint64_t expanded = 0, generated = 0, pruned = 0, common_computations = 0;
};
class Engine {
public:
    explicit Engine(const Model&, Options = {});
    ~Engine();
    Engine(const Engine&) = delete;
    Engine& operator=(const Engine&) = delete;
    History initial() const;
    History extend(History, const World&);
    const World& last(History) const;  // stable across extend/project
    History project(History, const std::vector<int>& members);
    Truth evaluate(History, const Formula&);  // signed inner formula
    bool holds(History, const Formula&);     // including outer comparison
    Result solve();
    Result replay(const std::vector<std::string>&);
private:
    struct Impl;
    std::unique_ptr<Impl> impl;
};
Model load_efp(const std::filesystem::path&, bool summarize_coin = true);
Model load_fpddl(const std::filesystem::path& domain, const std::filesystem::path& problem);
}
