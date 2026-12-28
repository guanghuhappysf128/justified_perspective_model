"""Individual JP with direct retrieval, consistency and retrospective belief.

See docs/individual-jp.md. The planner continues to select EpistemicModel.
"""

from epistemic_model import _EpistemicQueries
from retrospective_key import public_sighting_key, retrospective_history_key
from util import (
    NONE_VALUE, ConditionOperatorType, Ternary, bool2Ternary_dict, special_value,
)


UNKNOWN = special_value.HAVENT_SEEN
ABSENT = special_value.UNSEEN


def retrieve(history, timestamp, variable):
    """Definition 2. A blind sighting never borrows a neighbouring value."""
    if not 0 <= timestamp < len(history):
        return UNKNOWN
    value = history[timestamp].get(variable, ABSENT)
    return UNKNOWN if value is ABSENT else value


def project(history, observations, visible):
    """Compute Definition 3 over a fixed horizon using two sweeps per gap.

    observations contains the literal projections of history for one agent.
    visible(partial_state, variable) tests that agent's visibility of one field.
    """
    size = len(history)
    if len(observations) != size:
        raise ValueError("Expected one observation per state")
    if not size:
        return []

    variables = history[0].keys()
    evidence = []
    for t, (state, observation) in enumerate(zip(history, observations)):
        if state.keys() != variables:
            raise ValueError("JP requires the same variables at every timestamp")
        observed = {v: e for v, e in observation.items() if e is not ABSENT}
        if any(v not in state or retrieve(history, t, v) != e for v, e in observed.items()):
            raise ValueError("An observation must preserve the input assignments")
        evidence.append(observed)

    def ruled_out(t, v, value):
        # Under monotonicity, adding an unknown cannot reveal a hidden variable.
        if value is UNKNOWN:
            return False
        return visible(evidence[t] | {v: value}, v)

    result = [dict.fromkeys(variables, UNKNOWN) for _ in history]
    for v in variables:
        p = -1
        # q == size closes the final gap without inventing a future sighting.
        for q in range(size + 1):
            if q < size and v not in evidence[q]:
                continue
            first_free = p + 1
            if p >= 0:
                past = retrieve(history, p, v)
                while first_free < q and not ruled_out(first_free, v, past):
                    result[first_free][v] = past
                    first_free += 1
            if q < size:
                future = retrieve(history, q, v)
                result[q][v] = future
                # The boundary, not the cell's value, protects a blind memory.
                for t in range(q - 1, first_free - 1, -1):
                    if ruled_out(t, v, future):
                        break
                    result[t][v] = future
            p = q
    return result


class IndividualBeliefModel(_EpistemicQueries):
    """Opt-in Python evaluator for individual beliefs at arbitrary nesting depth."""

    retrieval_function = staticmethod(retrieve)

    def duplicate_history_key(self, perspectives):
        """Only use sighting bits when the domain guarantees public visibility cues."""
        if (self.nesting_base is None
                and getattr(self.external, "public_visibility_cues", False)
                and not hasattr(self.external, "get1o")):
            return public_sighting_key(perspectives)
        return retrospective_history_key(perspectives)

    def __init__(self, handlers, entities, functions, function_schemas, types,
                 external, nesting_base=None):
        super().__init__(handlers, entities, functions, function_schemas, types,
                         external, nesting_base)

    def perspective(self, agent, history):
        """Return the complete row for this horizon, with a fresh query cache."""
        observations, _ = self.generate_os(agent, "", history, {})
        return self._project(agent, history, observations)

    def generate_os(self, agent_index, parent_prefix, ps, input_ps):
        # A dense observation used as an input to a further projection has
        # missing fields. Complete them with unknowns before checking visibility.
        states = [
            {v: UNKNOWN if e is ABSENT else e for v, e in state.items()}
            if ABSENT in state.values() else state
            for state in ps
        ]
        return super().generate_os(agent_index, parent_prefix, states, input_ps)

    def _project(self, agent_index, states, observations):
        if agent_index is None:
            raise ValueError("Individual JP needs an agent for consistency checks")

        def visible(partial_state, variable):
            if hasattr(self.external, "get1o"):
                observed = self.get1o(partial_state, agent_index)
                return observed.get(variable, ABSENT) is not ABSENT
            return self.external.checkVisibility(
                partial_state, agent_index, variable, self.entities,
                self.functions, self.function_schemas, self.types,
            )

        return project(states, observations, visible)

    def _sees(self, observation, variable):
        return observation.get(variable, ABSENT) is not ABSENT

    def _evaluate_belief(self, condition, left, right):
        # The parser represents the literal jp.none by HAVENT_SEEN. A variable
        # whose value is unknown is still an ordinary operand, even on the RHS.
        op = condition.condition_operator
        if condition.target_variable is None and right in (NONE_VALUE, UNKNOWN):
            missing = left in (ABSENT, UNKNOWN)
            if op == ConditionOperatorType.EQUAL:
                return bool2Ternary_dict[missing]
            if op == ConditionOperatorType.NOT_EQUAL:
                return bool2Ternary_dict[not missing]
            raise ValueError("jp.none supports only equality and inequality")
        if left in (UNKNOWN, ABSENT) or right in (UNKNOWN, ABSENT):
            return Ternary.UNKNOWN
        return super()._evaluate_belief(condition, left, right)

    def epistemicEffectHandler(self, epistemic_effect_dict, path, p_dict):
        # Problem.generate_successor appends a provisional state with UNSEEN
        # placeholders for pending JP assignments. A relay must read the
        # speaker's belief before the announcement it is about to produce.
        if path and any(path[-1][0].get(item.ep_variable) is ABSENT
                        for item in epistemic_effect_dict.values()):
            path = path[:-1]
        return super().epistemicEffectHandler(epistemic_effect_dict, path, p_dict)
