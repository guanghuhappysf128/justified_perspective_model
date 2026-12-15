"""Belief over complete histories, shared within one batch of conditions."""

from util import Ternary, compareTernary, eq_ternay_dict


# Ternary's enum declaration order is different from its semantic order.
_RANK = {Ternary.FALSE: 0, Ternary.UNKNOWN: 1, Ternary.TRUE: 2}


class GroupEvaluation:
    """Intern complete histories. An ID is meaningful only in this evaluation."""

    def __init__(self, model, history):
        self.model = model
        history = model.complete(history)
        self.variables = tuple(history[0])
        self.histories = []
        self._ids = {}
        self._projections = {}
        self._closures = {}
        self.root = self._intern(history)

    def _intern(self, history):
        key = tuple(tuple(s[v] for v in self.variables) for s in history)
        if key not in self._ids:
            self._ids[key] = len(self.histories)
            self.histories.append(history)
        return self._ids[key]

    def project(self, parent, members):
        """One projection with the union of the members' observations."""
        key = parent, members
        if key not in self._projections:
            history = self.model.project(self.histories[parent], members)
            self._projections[key] = self._intern(history)
        return self._projections[key]

    def uniform(self, parent, members):
        return frozenset(self.project(parent, (i,)) for i in members)

    def common(self, parent, members):
        """Count the last round, when the input and output sets are equal."""
        key = parent, members
        stats = self.model.common_stats
        if key not in self._closures:
            current = frozenset([parent])
            seen = set()
            rounds = 0
            while True:
                self.model.poll_limits()
                seen.add(current)
                following = frozenset(
                    p for h in current for p in self.uniform(h, members)
                )
                rounds += 1
                if following == current:
                    break
                if following in seen:
                    raise ValueError("Common belief cycles under these observation rules")
                current = following
            self._closures[key] = current, rounds
            stats["computations"] += 1

        histories, rounds = self._closures[key]
        stats["calls"] += 1
        stats["rounds_total"] += rounds
        stats["rounds_max"] = max(rounds, stats["rounds_max"])
        stats["size_total"] += len(histories)
        stats["size_max"] = max(len(histories), stats["size_max"])
        return histories

    def evaluate(self, steps, condition):
        def visit(index, parent):
            if index == len(steps):
                return self.model.atom(self.histories[parent][-1], condition)
            self.model.poll_limits()
            sign, operator, members = steps[index]
            if operator in ("b", "db"):
                result = visit(index + 1, self.project(parent, members))
            else:
                if operator == "eb":
                    children = self.uniform(parent, members)
                elif operator == "cb":
                    children = self.common(parent, members)
                else:
                    raise ValueError(f"Unsupported group belief prefix: {operator}")
                result = min((visit(index + 1, h) for h in children), key=_RANK.get)
            return compareTernary(eq_ternay_dict[sign], result)

        return visit(0, self.root)
