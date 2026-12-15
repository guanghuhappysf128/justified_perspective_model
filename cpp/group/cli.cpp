#include "cli.hpp"
#include "model.hpp"
#include "jpm/fpddl.hpp"
#include "jpm/individual_replay.hpp"
#include "jpm/search.hpp"
#include "jpm/search_algorithm.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string_view>
#ifdef __linux__
#include <sys/resource.h>
#endif

namespace gjp {
namespace {
using Clock = std::chrono::steady_clock;

void quoted(std::ostream& out, std::string_view s) {
    static constexpr char hex[] = "0123456789abcdef";
    out << '"';
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') out << '\\' << char(c);
        else if (c < 32) out << "\\u00" << hex[c >> 4] << hex[c & 15];
        else out << char(c);
    }
    out << '"';
}

template<class T>
T number(std::string_view s, std::string_view option) {
    T value{};
    auto [end, ec] = std::from_chars(s.data(), s.data() + s.size(), value);
    if (ec != std::errc{} || end != s.data() + s.size())
        throw std::invalid_argument("invalid number for " + std::string(option));
    return value;
}

void split_plan(std::string_view input, std::vector<std::string>& out) {
    if (input.empty()) return;
    for (;;) {
        auto comma = input.find(',');
        auto action = input.substr(0, comma);
        auto first = action.find_first_not_of(" \t\r\n");
        if (first == action.npos) throw std::invalid_argument("empty action name in plan");
        out.emplace_back(action.substr(first, action.find_last_not_of(" \t\r\n") - first + 1));
        if (comma == input.npos) break;
        input.remove_prefix(comma + 1);
    }
}

void cap_address_space(std::size_t mib) {
#ifdef __linux__
    struct rlimit limit{};
    if (getrlimit(RLIMIT_AS, &limit) != 0) throw std::runtime_error("cannot read address space limit");
    constexpr rlim_t unit = 1024 * 1024;
    if (mib > std::numeric_limits<rlim_t>::max() / unit) throw std::invalid_argument("memory limit out of range");
    limit.rlim_cur = std::min(limit.rlim_cur, static_cast<rlim_t>(mib) * unit);
    if (setrlimit(RLIMIT_AS, &limit) != 0) throw std::runtime_error("cannot set address space limit");
#else
    (void)mib;
#endif
}

void report(const Result& result, const char* duplicate_key, bool replay, double elapsed) {
    auto& out = std::cout;
    out << "{\"backend\":\"cpp\",\"running\":";
    quoted(out, result.status);
    out << ",\"solvable\":" << (result.status == "SUCC" ? "true" : result.status == "UNSOLVED" ? "false" : "null")
        << ",\"valid\":" << (!replay ? "null" : result.status == "SUCC" ? "true" : result.status == "INVALID" ? "false" : "null")
        << ",\"plan\":[";
    for (std::size_t i = 0; i < result.plan.size(); ++i) {
        if (i) out << ',';
        quoted(out, result.plan[i]);
    }
    out << "],\"expanded\":" << result.expanded << ",\"generated\":" << result.generated
        << ",\"pruned_by_visited\":" << result.pruned << ",\"common_computations\":" << result.common_computations
        << ",\"duplicate_key\":";
    if (duplicate_key) quoted(out, duplicate_key);
    else out << "null";
    out << ",\"search_time\":" << elapsed << ",\"goal_results\":[";
    for (std::size_t i = 0; i < result.goal_results.size(); ++i) {
        if (i) out << ',';
        out << (result.goal_results[i] ? "true" : "false");
    }
    out << "],\"goal_values\":[";
    for (std::size_t i = 0; i < result.goal_values.size(); ++i) {
        if (i) out << ',';
        auto v = result.goal_values[i];
        quoted(out, v == Truth::True ? "TRUE" : v == Truth::False ? "FALSE" : "UNKNOWN");
    }
    out << "]}\n";
}
}

void print_usage(std::ostream& out) {
    out << "jpm_cpp_solver (--efp FILE | --domain DOMAIN --problem PROBLEM | --task INDIVIDUAL.json)\n"
        << "  [--search ALGORITHM] [--timeout SEC] [--memory-mib MIB]\n"
        << "  [--plan-actions 'first action,second action' | --replay ACTION ...]\n";
    out << "Group search: bfs, bfsdc (default), greedy. Use --max-depth N for a depth bound.\n"
        << "  EFP Coin automatically uses exact projection summaries when supported.\n"
        << "  --coin-history forces the full-history evaluator; --coin-summary selects automatic mode.\n"
        << "Individual search: ";
    for (const auto& name : available_search_algorithm_names()) out << name << ' ';
    out << "\n  [--max-expanded N] [--search-options-json JSON]\n";
}

int planner_cli(int argc, char** argv) {
    try {
        Options opts;
        SearchOptions individual;
        std::string domain, problem, efp, task_path;
        std::optional<bool> summarize_coin;
        bool memory_given = false, timeout_given = false, individual_options = false;
        std::optional<std::vector<std::string>> plan;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = argv[i];
            const auto value = [&]() -> std::string {
                if (i + 1 == argc) throw std::invalid_argument("missing argument for " + arg);
                return argv[++i];
            };
            if (arg == "--efp") efp = value();
            else if (arg == "--coin-summary" || arg == "--coin-history") {
                bool requested = arg == "--coin-summary";
                if (summarize_coin && *summarize_coin != requested)
                    throw std::invalid_argument("choose one Coin evaluation mode");
                summarize_coin = requested;
            }
            else if (arg == "--task" || arg == "-t") task_path = value();
            else if (arg == "--domain" || arg == "-d") domain = value();
            else if (arg == "--problem" || arg == "-p") problem = value();
            else if (arg == "--search" || arg == "-s") individual.algorithm = opts.search = value();
            else if (arg == "--max-expanded") {
                individual.max_expanded = number<int>(value(), arg);
                if (individual.max_expanded < 0) throw std::invalid_argument("max expanded must be nonnegative");
                individual_options = true;
            } else if (arg == "--search-options-json") {
                auto parsed = json::Parser(value()).parse();
                if (!parsed.is_object()) throw std::invalid_argument("search options must be a JSON object");
                individual.search_options = parsed.as_object();
                individual_options = true;
            } else if (arg == "--max-depth") {
                opts.max_depth = number<int>(value(), arg);
                if (opts.max_depth < 0) throw std::invalid_argument("max depth must be nonnegative");
            } else if (arg == "--timeout") {
                opts.seconds = number<double>(value(), arg);
                if (!std::isfinite(opts.seconds) || opts.seconds <= 0) throw std::invalid_argument("timeout must be positive");
                timeout_given = true;
            } else if (arg == "--memory-mib") {
                opts.memory_mib = number<std::size_t>(value(), arg);
                if (!opts.memory_mib) throw std::invalid_argument("memory limit must be positive");
                memory_given = true;
            } else if (arg.starts_with("--plan-actions=") || arg.starts_with("--plan_actions=")) {
                if (plan) throw std::invalid_argument("multiple replay options");
                plan.emplace();
                split_plan(std::string_view(arg).substr(arg.find('=') + 1), *plan);
            } else if (arg == "--plan-actions" || arg == "--plan_actions" || arg == "--replay") {
                if (plan) throw std::invalid_argument("multiple replay options");
                plan.emplace();
                if (arg == "--replay") {
                    while (i + 1 < argc) plan->emplace_back(argv[++i]);
                } else split_plan(value(), *plan);
            } else if (arg == "-h" || arg == "--help") {
                print_usage(std::cout);
                return 0;
            } else throw std::invalid_argument("unknown argument: " + arg);
        }
        if (summarize_coin && efp.empty()) throw std::invalid_argument("Coin evaluation options require --efp");
        if (domain.empty() != problem.empty() || int(!efp.empty()) + int(!domain.empty()) + int(!task_path.empty()) != 1)
            throw std::invalid_argument("choose --efp, --task, or both --domain and --problem");
        if (memory_given || task_path.empty()) cap_address_space(opts.memory_mib);
        if (efp.empty() && (domain.empty() || !fpddl_requires_groups(domain, problem))) {
            if (opts.max_depth >= 0) throw std::invalid_argument("--max-depth is available for group search");
            auto task = task_path.empty() ? load_individual_fpddl(domain, problem) : load_task(task_path);
            if (task.domain == "group_number" || task.domain == "group_grapevine")
                throw std::invalid_argument("group tasks use --domain and --problem with the original F-PDDL files");
            if (plan) {
                auto start = Clock::now();
                auto result = replay_individual(task, *plan, opts.seconds);
                report(result, nullptr, true, std::chrono::duration<double>(Clock::now() - start).count());
                return 0;
            }
            if (timeout_given) {
                if (opts.seconds > std::numeric_limits<int>::max() || std::floor(opts.seconds) != opts.seconds)
                    throw std::invalid_argument("individual search timeout must be a whole number of seconds");
                individual.timeout_seconds = static_cast<int>(opts.seconds);
            }
            return solve(task, individual);
        }
        if (individual_options) throw std::invalid_argument("individual search options supplied for a group input");
        if (opts.search != "bfs" && opts.search != "bfsdc" && opts.search != "greedy")
            throw std::invalid_argument("group search must be bfs, bfsdc, or greedy");
        auto model = efp.empty() ? load_fpddl(domain, problem) : load_efp(efp, summarize_coin.value_or(true));
        auto start = Clock::now();
        Engine engine(model, opts);
        auto result = plan ? engine.replay(*plan) : engine.solve();
        report(result, model.current_world_sufficient ? "world" : "history", plan.has_value(),
               std::chrono::duration<double>(Clock::now() - start).count());
        return 0;
    } catch (const std::bad_alloc&) {
        std::cout << "{\"backend\":\"cpp\",\"running\":\"MEMORYOUT\",\"plan\":[]}\n";
        return 0;
    } catch (const std::exception& e) {
        std::cout << "{\"backend\":\"cpp\",\"running\":\"ERROR\",\"reason\":";
        quoted(std::cout, e.what());
        std::cout << "}\n";
        return 3;
    }
}
}
