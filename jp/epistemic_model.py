"""Evaluation of scalar perspectives and ternary epistemic conditions."""

import logging

from group_belief import GroupEvaluation
from util import (
    ConditionOperatorType, EPFType, GLOBAL_PERSPECTIVE_INDEX, GROUP_BELIEF,
    NestingUpdate, Ternary, USSequence, bool2Ternary_dict, compareTernary,
    eq_ternay_dict, evaluation, inNestingBase, parse_ep_query, parse_jp_query,
    setup_logger, special_value, str_replace_last,
)

UNSEEN = special_value.UNSEEN
UNKNOWN = special_value.HAVENT_SEEN


class EpistemicModel:
    def __init__(self, handlers, entities, functions, function_schemas, types,
                 external, nesting_base=None):
        self.logger = setup_logger("epistemic_model", handlers, logger_level=logging.DEBUG)
        self.entities = entities
        self.functions = functions
        self.function_schemas = function_schemas
        self.types = types
        self.external = external
        self.nesting_base = nesting_base
        self.common_stats = dict(calls=0, computations=0, rounds_total=0,
                                 rounds_max=0, size_total=0, size_max=0)
        self.ep_results = None  # requested only by plan replay
        self.check_limits = None
        self._poll_count = 0
        self._custom_observer = getattr(external, "get1o", None)

    def poll_limits(self):
        if self.check_limits is not None:
            self._poll_count += 1
            if self._poll_count % 64 == 1:
                self.check_limits()

    def epistemicConditionsHandler(self, epistemic_condition_dict, path, p_dict):
        history = [state for state, _ in path]
        group_eval = None
        results = {}
        for key, condition in epistemic_condition_dict.items():
            formula = condition.condition_formula
            op = condition.condition_operator
            target = condition.target_value
            if formula.epf_type == EPFType.EP:
                steps = parse_ep_query(formula.ep_query)
                if any(prefix in GROUP_BELIEF for _, prefix, _ in steps):
                    if self.nesting_base is not None:
                        raise ValueError("Group beliefs require unbounded reasoning")
                    if group_eval is None:
                        group_eval = GroupEvaluation(self, history)
                    value = group_eval.evaluate(steps, formula.ep_varphi)
                else:
                    value = self._individual(steps, formula.ep_varphi, history,
                                             GLOBAL_PERSPECTIVE_INDEX, self.nesting_base, p_dict)
                if self.ep_results is not None:
                    self.ep_results[key] = value
                if op == ConditionOperatorType.EQUAL:
                    results[key] = value == target
                elif op == ConditionOperatorType.NOT_EQUAL:
                    results[key] = value != target
                else:
                    raise ValueError("An @ep result must be compared with = or !=")
            elif formula.epf_type == EPFType.JP:
                if target is None:
                    target = history[-1][condition.target_variable]
                value = self._read_jp(formula, history, p_dict)
                results[key] = evaluation(self.logger, op, value, target) == Ternary.TRUE
            else:
                raise ValueError(f"Unsupported condition {formula}")
        return results, p_dict

    def epistemicEffectHandler(self, epistemic_effect_dict, path, p_dict):
        history = [state for state, _ in path]
        before = {}
        results = {}
        for key, formula in epistemic_effect_dict.items():
            if formula.epf_type != EPFType.JP:
                raise ValueError("Only scalar @jp values may be assigned")
            # A provisional successor masks targets of pending assignments.
            # A relay of that very value reads the speaker's pre-action belief.
            if history[-1][formula.ep_variable] is UNSEEN:
                results[key] = self._read_jp(formula, history[:-1], before)
            else:
                results[key] = self._read_jp(formula, history, p_dict)
        return results, p_dict

    def _read_jp(self, formula, history, cache):
        perspective = self.generate_ps_from_jp_query(
            formula.ep_query, GLOBAL_PERSPECTIVE_INDEX, history, self.nesting_base, cache
        )
        return perspective[-1][formula.ep_variable]

    def generate_ps_from_jp_query(self, jp_str, parent_prefix, state_sequence,
                                  nesting_base, input_ps):
        for _, op, (agent,) in parse_jp_query(jp_str):
            state_sequence, parent_prefix, nesting_base = self._view(
                op, agent, state_sequence, parent_prefix, nesting_base, input_ps
            )
        return state_sequence

    def atom(self, state, condition):
        right = (state[condition.target_variable] if condition.target_variable is not None
                 else condition.target_value)
        return evaluation(self.logger, condition.condition_operator,
                          state[condition.condition_variable], right)

    def eval_eq(self, eq_query_str, condition, parent_prefix, state_sequence, nesting_base, input_ps):
        """Evaluate a single signed query, without the outer PDDL comparison."""
        steps = parse_ep_query(eq_query_str)
        if any(op in GROUP_BELIEF for _, op, _ in steps):
            if nesting_base is not None:
                raise ValueError("Group beliefs require unbounded reasoning")
            return GroupEvaluation(self, state_sequence).evaluate(steps, condition)
        return self._individual(steps, condition, state_sequence, parent_prefix, nesting_base, input_ps)

    def _individual(self, steps, condition, history, prefix, nesting_base, cache):
        sign, op, (agent,) = steps[0]
        perspective, key, base = self._view(op, agent, history, prefix, nesting_base, cache)
        if len(steps) > 1:
            value = self._individual(steps[1:], condition, perspective, key, base, cache)
            if op == "s":
                value = bool2Ternary_dict[value != Ternary.UNKNOWN]
        elif op == "s":
            value = bool2Ternary_dict[perspective[-1][condition.condition_variable] is not UNSEEN]
        else:
            value = self.atom(perspective[-1], condition)
        return compareTernary(eq_ternay_dict[sign], value)

    def _view(self, op, agent, history, prefix, nesting_base, cache):
        excluded = nesting_base is not None and not inNestingBase(agent, nesting_base)
        next_base = None if nesting_base is None else NestingUpdate(agent, nesting_base)
        key = prefix + ("f" if op == "b" else "o") + f" [{agent}] "
        if key not in cache:
            parent = self.complete(history) if op == "b" else history
            if excluded:
                cache[key] = self.complete(USSequence(parent)) if op == "b" else USSequence(parent)
            elif op == "b" and parent is not history:
                # Partial observations must be completed before taking belief.
                # Leave the raw observation entry available to individual k/s.
                cache[key] = self.project(parent, (agent,))
            else:
                observations, obs_key = self.generate_os(agent, prefix, parent, cache)
                if op == "b":
                    self.generate_ps(obs_key, observations, parent, cache)
        return cache[key], key, next_base

    def generate_os(self, agent_index, parent_prefix, ps, input_ps):
        key = parent_prefix + f"o [{agent_index}] "
        if key not in input_ps:
            input_ps[key] = [self.get1o(state, agent_index) for state in ps]
        return input_ps[key], key

    def generate_ps(self, os_key_str, os, parent_ps, input_ps):
        key = str_replace_last(os_key_str, "o ", "f ")
        if key not in input_ps:
            agent = os_key_str.rsplit("[", 1)[1].split("]", 1)[0]
            input_ps[key] = self.project(parent_ps, (agent,), observations=os)
        return input_ps[key], key

    def complete(self, history):
        """Complete each partial state with bottom, retaining variable names."""
        if not history:
            raise ValueError("A perspective must contain at least the initial state")
        names = history[0].keys()
        if (names >= self.functions.keys()
                and all(s.keys() == names and UNSEEN not in s.values() for s in history)):
            return history
        variables = dict.fromkeys(self.functions)
        for state in history:
            variables.update(dict.fromkeys(state))
        return [{v: UNKNOWN if s.get(v, UNSEEN) is UNSEEN else s[v] for v in variables}
                for s in history]

    def _visible(self, state, agent, var):
        if self._custom_observer is not None:
            return self._custom_observer(state, agent).get(var, UNSEEN) is not UNSEEN
        return self.external.checkVisibility(
            state, agent, var, self.entities, self.functions, self.function_schemas, self.types
        )

    def get1o(self, parent_state, agt_id):
        if self._custom_observer is not None:
            return self._custom_observer(parent_state, agt_id)
        return {v: value if self._visible(parent_state, agt_id, v) else UNSEEN
                for v, value in parent_state.items()}

    def project(self, history, members, observations=None):
        """Apply the JP function to a complete history for one pooled observer.

        last holds the latest concrete parent value. Retrieval at a new
        observation starts there. If that prefix was entirely unknown, the
        first concrete value afterwards fills the gap, starting at that
        timestep only. A variable never observed has no entry in memory.
        """
        last = {}
        memory = {}
        result = []
        for t, state in enumerate(history):
            self.poll_limits()
            views = ([observations[t]] if observations is not None
                     else [self.get1o(state, i) for i in members])
            if len(views) == 1:
                observed = views[0]
            else:
                observed = {}
                for view in views:
                    for v, value in view.items():
                        if value is not UNSEEN:
                            if value != state[v]:
                                raise ValueError("Pooled observations must agree with the parent state")
                            observed[v] = value

            local = {}
            for v, actual in state.items():
                if actual is not UNKNOWN:
                    last[v] = actual
                seen = observed.get(v, UNSEEN)
                if seen is not UNSEEN:
                    if seen is not UNKNOWN:
                        # Some single-agent domain observers also compute values.
                        local[v] = memory[v] = seen
                        continue
                    memory[v] = last.get(v, UNKNOWN)
                elif memory.get(v) is UNKNOWN:
                    memory[v] = last.get(v, UNKNOWN)

                candidate = memory.get(v, UNKNOWN)
                if candidate is not UNKNOWN and candidate != actual:
                    # Test one substitution in the parent state. A rejected
                    # value stays in the retrieval history for later steps.
                    hypothetical = dict(state)
                    hypothetical[v] = candidate
                    if any(self._visible(hypothetical, i, v) for i in members):
                        candidate = UNKNOWN
                local[v] = candidate
            result.append(local)
        return result
        
