#pragma once
#include "jpm/evaluator.hpp"

void retain_retrospective_history(const Task& task, EvalContext& context);
std::string duplicate_key(const std::vector<int>& global_state, const EvalContext& context);

// Grounded action queries are fixed during search, including those hidden by
// an inapplicable ontic precondition. Collect each view only once per search.
class DuplicateKey {
public:
    explicit DuplicateKey(const Task& task);
    std::string operator()(const StateSequence& path, EvalContext& context) const;

private:
    const Task& task;
    std::vector<const EpFormula*> queries;
};
