#include "jpm/fpddl.hpp"
#include "jpm/visibility.hpp"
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

void report(const ReplayResult& result, double elapsed, bool revised) {
    auto& out = std::cout;
    out << "{\"backend\":\"cpp\",\"jp_model\":\"" << (revised ? "revised" : "legacy")
        << "\",\"running\":";
    quoted(out, result.status);
    out << ",\"solvable\":" << (result.status == "SUCC" ? "true" : result.status == "UNSOLVED" ? "false" : "null")
        << ",\"valid\":" << (result.status == "SUCC" ? "true" : result.status == "INVALID" ? "false" : "null")
        << ",\"plan\":[";
    for (std::size_t i = 0; i < result.plan.size(); ++i) {
        if (i) out << ',';
        quoted(out, result.plan[i]);
    }
    out << "],\"path_length\":" << result.plan.size() << ",\"plan_cost\":";
    if (result.plan_cost) out << *result.plan_cost;
    else out << "null";
    out << ",\"expanded\":" << result.expanded << ",\"generated\":" << result.generated
        << ",\"search_time\":" << elapsed << ",\"goal_results\":[";
    for (std::size_t i = 0; i < result.goal_results.size(); ++i) {
        if (i) out << ',';
        out << (result.goal_results[i] ? "true" : "false");
    }
    out << "],\"goal_values\":[";
    for (std::size_t i = 0; i < result.goal_values.size(); ++i) {
        if (i) out << ',';
        auto v = result.goal_values[i];
        quoted(out, v == Ternary::True ? "TRUE" : v == Ternary::False ? "FALSE" : "UNKNOWN");
    }
    out << "]}\n";
}
}

void print_usage(std::ostream& out) {
    out << "jpm_cpp_solver (--domain DOMAIN --problem PROBLEM | --task INDIVIDUAL.json)\n"
        << "  [--jp-model auto|legacy|revised] [--search ALGORITHM] [--timeout SEC] [--memory-mib MIB]\n"
        << "  [--plan-actions 'first action,second action' | --replay ACTION ...]\n";
    out << "Individual search: ";
    for (const auto& name : available_search_algorithm_names()) out << name << ' ';
    out << "\n  [--max-expanded N] [--search-options-json JSON]\n";
}

int main(int argc, char** argv) {
    try {
        SearchOptions individual;
        JPModel model = JPModel::Auto;
        individual.algorithm = "bfsdc";
        std::string domain, problem, task_path;
        std::optional<std::vector<std::string>> plan;
        for (int i = 1; i < argc; ++i) {
            const std::string arg = argv[i];
            const auto value = [&]() -> std::string {
                if (i + 1 == argc) throw std::invalid_argument("missing argument for " + arg);
                return argv[++i];
            };
            if (arg == "--task" || arg == "-t") task_path = value();
            else if (arg == "--domain" || arg == "-d") domain = value();
            else if (arg == "--problem" || arg == "-p") problem = value();
            else if (arg == "--search" || arg == "-s") individual.algorithm = value();
            else if (arg == "--jp-model") {
                const auto name = value();
                if (name == "revised") model = JPModel::Revised;
                else if (name == "legacy") model = JPModel::Legacy;
                else if (name == "auto") model = JPModel::Auto;
                else throw std::invalid_argument("expected --jp-model auto, revised or legacy");
            } else if (arg == "--max-expanded") {
                individual.max_expanded = number<int>(value(), arg);
                if (individual.max_expanded < 0) throw std::invalid_argument("max expanded must be nonnegative");
            } else if (arg == "--search-options-json") {
                auto parsed = json::Parser(value()).parse();
                if (!parsed.is_object()) throw std::invalid_argument("search options must be a JSON object");
                individual.search_options = parsed.as_object();
            } else if (arg == "--timeout") {
                individual.timeout_seconds = number<int>(value(), arg);
                if (individual.timeout_seconds <= 0) throw std::invalid_argument("timeout must be positive");
            } else if (arg == "--memory-mib") {
                const auto mib = number<std::size_t>(value(), arg);
                if (!mib) throw std::invalid_argument("memory limit must be positive");
                cap_address_space(mib);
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
        if (domain.empty() != problem.empty() || domain.empty() == task_path.empty())
            throw std::invalid_argument("choose --task or both --domain and --problem");
        if (!domain.empty() && fpddl_requires_groups(domain, problem))
            throw std::invalid_argument("this planner supports individual beliefs only");
        auto task = task_path.empty() ? load_individual_fpddl(domain, problem) : load_task(task_path);
        task.jp_model = model;
        const bool revised = uses_revised_jp(task);
        if (plan) {
            auto start = Clock::now();
            auto result = replay_individual(task, *plan, individual.timeout_seconds);
            report(result, std::chrono::duration<double>(Clock::now() - start).count(), revised);
            return 0;
        }
        return solve(task, individual);
    } catch (const std::bad_alloc&) {
        std::cout << "{\"backend\":\"cpp\",\"running\":\"MEMORYOUT\",\"plan\":[],\"path_length\":0,\"plan_cost\":null}\n";
        return 0;
    } catch (const std::exception& e) {
        std::cout << "{\"backend\":\"cpp\",\"running\":\"ERROR\",\"plan_cost\":null,\"reason\":";
        quoted(std::cout, e.what());
        std::cout << "}\n";
        return 3;
    }
}
