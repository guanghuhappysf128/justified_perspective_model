#include "jpm/search_algorithm.hpp"

#include "jpm/search_option_utils.hpp"
#include "jpm/search_support.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace {

class Cabs final : public SearchAlgorithm {
public:
    const std::string &name() const override {
        static const std::string value = "cabs";
        return value;
    }

    SearchResult search(Task &task, const SearchOptions &options) const override {
        const int initial_beam_size =
            read_int_option(options.search_options, "initial_beam_size", 1, 1);
        const int max_beam_size =
            read_int_option(options.search_options, "max_beam_size", 64, initial_beam_size);
        const bool keep_all_layers =
            read_bool_option(options.search_options, "keep_all_layers", false);

        SearchStats stats;
        stats.generated = 0;

        auto start = std::chrono::steady_clock::now();
        int beam_size = initial_beam_size;
        std::vector<std::string> best_actions;
        std::optional<ActionCost> best_cost;

        while (beam_size <= max_beam_size) {
            const double elapsed_seconds =
                std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
            const int remaining_seconds =
                static_cast<int>(static_cast<double>(options.timeout_seconds) - elapsed_seconds);
            if (remaining_seconds <= 0) {
                if (best_cost) {
                    return make_result(
                        true,
                        "SUCC",
                        best_actions,
                        static_cast<int>(best_actions.size()),
                        stats,
                        name(),
                        best_cost);
                }
                return make_result(false, "TIMEOUT", {}, 0, stats, name());
            }

            const int runs_remaining =
                static_cast<int>(std::log2(static_cast<double>(max_beam_size) / beam_size)) + 1;
            const int run_time_limit = std::max(1, remaining_seconds / runs_remaining);

            SearchOptions beam_options = options;
            beam_options.algorithm = "beamsearch";
            beam_options.timeout_seconds = run_time_limit;
            beam_options.search_options["beam_size"] = json::Value{static_cast<double>(beam_size)};
            beam_options.search_options["keep_all_layers"] = json::Value{keep_all_layers};

            std::unique_ptr<SearchAlgorithm> solver = make_search_algorithm("beamsearch");
            SearchResult solver_result = solver->search(task, beam_options);

            stats.expanded += solver_result.expanded;
            stats.goal_checked += solver_result.goal_checked;
            stats.generated += solver_result.generated;
            stats.pruned_by_unknown += solver_result.pruned_by_unknown;
            stats.pruned_by_visited += solver_result.pruned_by_visited;

            if (solver_result.running == "SUCC") {
                if (!best_cost || solver_result.plan_cost.value() < *best_cost) {
                    best_actions = std::move(solver_result.plan);
                    best_cost = solver_result.plan_cost;
                }
            } else if (solver_result.running == "TIMEOUT") {
                beam_size *= 2;
                continue;
            }

            beam_size *= 2;
        }

        if (best_cost) {
            return make_result(
                true,
                "SUCC",
                best_actions,
                static_cast<int>(best_actions.size()),
                stats,
                name(),
                best_cost);
        }

        return make_result(false, "UNSOLVED", {}, 0, stats, name());
    }
};

std::unique_ptr<SearchAlgorithm> make_cabs() {
    return std::make_unique<Cabs>();
}

const SearchAlgorithmRegistration registration("cabs", make_cabs);

}  // namespace
