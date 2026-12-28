#include "jpm/search_algorithm.hpp"

#include <memory>
#include <string>

namespace {

class Greedy final : public PrioritySearchAlgorithm {
public:
    const std::string &name() const override {
        static const std::string value = "greedy";
        return value;
    }

    bool duplicate_check() const override {
        return true;
    }

    bool unknown_pruning() const override {
        return true;
    }

    bool reopen_cheaper() const override { return false; }

    ActionCost primary_priority(int h, ActionCost) const override {
        return h;
    }

    int secondary_priority(int, int depth) const override {
        return depth;
    }
};

std::unique_ptr<SearchAlgorithm> make_greedy() {
    return std::make_unique<Greedy>();
}

const SearchAlgorithmRegistration registration("greedy", make_greedy);

}  // namespace
