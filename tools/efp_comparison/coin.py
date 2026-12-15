"""Ground ICAPS20 Coin and CoinBox_Rich tasks for the JPM group-belief solver.

Audience membership is computed in the pre-action world, as in EFP's update
model. Participants see who participated. Partial observers of a peek see who
learned the answer, but do not see the answer itself. In these tasks the coin
never changes and all agents are initially ignorant of its value, so an
explicit learned-whether bit records the distinction for nested ignorance
goals. This is a Coin-specific observation encoding, not a general mA parser.
"""

from dataclasses import dataclass, field
from pathlib import Path
import re

from epistemic_model import EpistemicModel
from pddl_model import Problem
from util import (
    Condition, ConditionOperatorType, ConditionType, Entity, EntityType,
    EP_formula, EPFType, Ternary,
)


def _literal(text):
    text = text.strip().strip("()").strip()
    match = re.fullmatch(r"(-?)(\w+)", text)
    if not match:
        raise ValueError(f"Unsupported Coin literal {text!r}")
    return match[2], not bool(match[1])


def _atom(variable, value):
    condition = Condition()
    condition.condition_type = ConditionType.ONTIC
    condition.condition_operator = ConditionOperatorType.EQUAL
    condition.condition_variable = variable
    condition.target_value = value
    return condition


def _ep(prefix, variable, value=True, positive=True):
    condition = Condition()
    condition.condition_type = ConditionType.EP
    condition.condition_operator = (ConditionOperatorType.EQUAL if positive
                                    else ConditionOperatorType.NOT_EQUAL)
    condition.target_value = Ternary.TRUE
    condition.condition_formula = formula = EP_formula()
    formula.epf_type = EPFType.EP
    formula.ep_query = prefix
    formula.ep_varphi = _atom(variable, value)
    return condition


def _goal(text):
    # Collapse optional parentheses around the negated atom.
    expr = re.sub(r"\s+", "", text).replace("(-tail)", "-tail")
    if match := re.fullmatch(r"C\(\[([\w,]+)\],(\w+)\)", expr):
        return _ep(f"+ cb [{match[1]}]", match[2])
    if match := re.fullmatch(r"B\((\w+),B\((\w+),(\w+)\)\)", expr):
        return _ep(f"+ b [{match[1]}] + b [{match[2]}]", match[3])
    if match := re.fullmatch(r"B\((\w+),\(\(-B\((\w+),tail\)\),\(-B\(\2,-tail\)\)\)\)", expr):
        return _ep(f"+ b [{match[1]}]", f"learned_{match[2]}", False)
    if match := re.fullmatch(r"\(-B\((\w+),\(B\((\w+),tail\)\|B\(\2,-tail\)\)\)\)", expr):
        return _ep(f"+ b [{match[1]}]", f"learned_{match[2]}", positive=False)
    if match := re.fullmatch(r"B\((\w+),(-?\w+)\)", expr):
        return _ep(f"+ b [{match[1]}]", *_literal(match[2]))
    return _atom(*_literal(expr))


@dataclass
class GroundAction:
    name: str
    ontic: list = field(default_factory=list)
    epistemic: dict = field(default_factory=dict)
    effects: list = field(default_factory=list)
    observes: dict = field(default_factory=dict)
    aware: dict = field(default_factory=dict)
    information: str | None = None
    has_executability: bool = False

    def require(self, text):
        # The source has a conjunction of literals and individual beliefs.
        # Commas inside B(i, literal) are not conjunction separators.
        for term in re.split(r",(?![^()]*\))", text):
            term = term.strip()
            belief = re.fullmatch(r"B\((\w+)\s*,\s*(-?\w+)\)", term)
            if belief:
                self.epistemic[term] = _ep(f"+ b [{belief[1]}]", *_literal(belief[2]))
            else:
                self.ontic.append(_literal(term))


@dataclass(frozen=True)
class Event:
    name: str
    full: frozenset
    partial: frozenset
    updated: frozenset
    information: str | None


def _audience(conditions, state):
    return frozenset(agent for agent, guard in conditions.items()
                     if guard is None or state[guard[0]] == guard[1])


class CoinVisibility:
    def __init__(self, public):
        self.public = public

    def checkVisibility(self, state, agent, variable, *_):
        event = state["event"]
        if event == "initial":
            return variable in self.public or variable == "event" or variable.startswith("learned_")
        if not isinstance(event, Event):
            return False
        full = agent in event.full
        if not full and agent not in event.partial:
            return False
        return (variable == "event" or variable in event.updated
                or (full and variable == event.information))


class CoinProblem(Problem):
    def __init__(self, source, agents, initial, public, goals, actions):
        entities = {i: Entity(i, EntityType.AGENT) for i in agents}
        initial.update({f"learned_{i}": False for i in agents})
        initial["event"] = "initial"
        functions = dict.fromkeys(initial)
        external = CoinVisibility(public)
        model = EpistemicModel([], entities, functions, {}, {}, external, None)
        super().__init__(entities, {}, {}, {}, {}, functions, initial, goals, model, external, handlers=[])
        self.ground_actions = actions
        self.problem_path = self.domain_path = str(source)
        self.problem_name = source.stem
        self.domain_name = source.parent.name

    def get_all_legal_actions(self, state, path, p_dict):
        candidates = [a for a in self.ground_actions.values()
                      if all(state[var] == value for var, value in a.ontic)]
        needed = {key: cond for a in candidates for key, cond in a.epistemic.items()}
        results, p_dict = self.check_conditions(needed, path, p_dict)
        legal = {a.name: a for a in candidates if all(results[key] for key in a.epistemic)}
        return legal, p_dict

    def generate_successor(self, state, action, previous_path):
        full = _audience(action.observes, state)
        partial = _audience(action.aware, state) - full
        changes = {var: value for var, value, guard in action.effects
                   if guard is None or state[guard[0]] == guard[1]}
        if action.information is not None:
            changes.update({f"learned_{i}": True for i in full})
        event = Event(action.name, full, partial, frozenset(changes), action.information)
        return {**state, **changes, "event": event}


def load(source: Path) -> Problem:
    """Read the original ground EFP declarations. Plan comments are discarded."""
    source = Path(source)
    content = re.sub(r"%[^\n]*", "", source.read_text())
    fluents, agents, actions, initial, public, goals = set(), [], {}, {}, {}, {}
    for statement in content.split(";"):
        statement = " ".join(statement.split())
        if not statement:
            continue
        word, _, rest = statement.partition(" ")
        if word == "fluent":
            fluents.update(x.strip() for x in rest.split(","))
        elif word == "agent":
            agents.extend(x.strip() for x in rest.split(","))
        elif word == "action":
            for name in (x.strip() for x in rest.split(",")):
                actions[name] = GroundAction(name)
        elif word == "executable":
            name, _, requires = rest.partition(" if ")
            action = actions[name]
            if action.has_executability:
                raise ValueError(f"Multiple executability clauses for {name}")
            action.has_executability = True
            if requires:
                action.require(requires)
        elif word == "initially":
            if match := re.fullmatch(r"C\(\[([\w,]+)\]\s*,\s*(-?\w+)\)", rest):
                if set(match[1].split(",")) != set(agents):
                    raise ValueError("Coin initialization requires common initial literals over all agents")
                var, value = _literal(match[2])
                public[var] = value
            else:
                initial.update(_literal(x) for x in rest.split(","))
        elif word == "goal":
            goals[rest] = _goal(rest)
        elif match := re.fullmatch(r"(\w+) (observes|aware_of) (\w+)(?: if (.+))?", statement):
            agent, kind, name, guard = match.groups()
            observers = actions[name].observes if kind == "observes" else actions[name].aware
            observers[agent] = _literal(guard) if guard else None
        elif match := re.fullmatch(r"(\w+) causes (\S+)(?: if (.+))?", statement):
            name, effect, guard = match.groups()
            actions[name].effects.append((*_literal(effect), _literal(guard) if guard else None))
        elif match := re.fullmatch(r"(\w+) (determines|announces) (tail)", statement):
            actions[match[1]].information = match[3]
        else:
            raise ValueError(f"Unsupported EFP Coin declaration: {statement}")
    if set(initial) != fluents or any(initial[key] != value for key, value in public.items()):
        raise ValueError("Incomplete or inconsistent initial Coin valuation")
    if set(public) != fluents - {"tail"}:
        raise ValueError("Expected exactly one initially uncertain fluent, tail")
    if not goals or not actions or any(not action.has_executability for action in actions.values()):
        raise ValueError("Incomplete EFP Coin domain or goal")
    return CoinProblem(source, agents, initial, public, goals, actions)
