"""Ground the published EFP Collaboration and Communication instances for JPM.

Positions are initially common and change by publicly observed conditional
effects. The remaining facts are static. Every information event in these
files is either fully public or observed by one agent, with everyone else
oblivious. Store the compatible initial valuations of the static facts for
public evidence and for each agent's private evidence separately. Intersecting
these sets also captures deductions from the original initial constraints.
Only the owner can observe a private set. Iterated JPM projections therefore
retain private evidence only while projecting through that same agent. The
planner itself evaluates individual beliefs, nested ignorance and common belief.

This adapter checks those domain restrictions rather than assuming that this
construction applies to arbitrary EFP actions or initial epistemic states.
"""

from dataclasses import dataclass, field
from functools import lru_cache
from itertools import product
from pathlib import Path
import re

import jp  # Initialize the repository's native jp module search path.
from epistemic_model import EpistemicModel
from pddl_model import Problem
from util import (Condition, ConditionOperatorType, ConditionType, Entity,
                  EntityType, EP_formula, EPFType, Ternary)


def _expr(source):
    """Parse the ground propositional/epistemic language used in the CC files."""
    text = re.sub(r"\s+", "", source)
    depth = 0
    operators = {}
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth < 0:
                raise ValueError(f"Unbalanced formula {source!r}")
        elif not depth and ch in ",|":
            operators[ch] = i
    if depth:
        raise ValueError(f"Unbalanced formula {source!r}")
    for op in "|,":
        if op in operators:
            i = operators[op]
            return op, _expr(text[:i]), _expr(text[i+1:])
    if text.startswith("(") and text.endswith(")"):
        return _expr(text[1:-1])
    if text.startswith("-"):
        return "-", _expr(text[1:])
    if m := re.fullmatch(r"B\((\w+),(.+)\)", text):
        return "B", (m[1],), _expr(m[2])
    if m := re.fullmatch(r"C\(\[([\w,]+)\],(.+)\)", text):
        return "C", tuple(m[1].split(",")), _expr(m[2])
    if re.fullmatch(r"\w+", text):
        return "atom", text
    raise ValueError(f"Unsupported CC formula {source!r}")


def _parts(e):
    if e[0] == ",":
        yield from _parts(e[1])
        yield from _parts(e[2])
    else:
        yield e


def _literal(e):
    if e[0] == "atom":
        return e[1], True
    if e[0] == "-" and e[1][0] == "atom":
        return e[1][1], False
    raise ValueError(f"Expected one ground literal, got {e!r}")


def _holds(e, state):
    match e:
        case ("atom", name):
            return state[name]
        case ("-", sub):
            return not _holds(sub, state)
        case (",", left, right):
            return _holds(left, state) and _holds(right, state)
        case ("|", left, right):
            return _holds(left, state) or _holds(right, state)
    raise ValueError(f"Expected propositional initial constraint, got {e!r}")


def _condition(e, fluents, agents):
    steps = []
    while e[0] in {"B", "C"}:
        mode, group, e = e
        if not group or not set(group) <= agents:
            raise ValueError(f"Undeclared agents in {group!r}")
        steps.append(f"+ {'b' if mode == 'B' else 'cb'} [{','.join(group)}]")
    if e[0] == ",":
        # EFP's (-B(i,p),-B(i,-p)) is exactly lack of a definite value.
        pair = list(_parts(e))
        if len(pair) != 2 or not all(x[0] == "-" and x[1][0] == "B" for x in pair):
            raise ValueError(f"Unsupported embedded conjunction {e!r}")
        first, second = (x[1] for x in pair)
        var, val = _literal(first[2])
        if first[1] != second[1] or _literal(second[2]) != (var, not val):
            raise ValueError(f"Ignorance requires complementary beliefs {e!r}")
        if not set(first[1]) <= agents:
            raise ValueError(f"Undeclared agent in {first!r}")
        steps.append(f"$ b [{first[1][0]}]")
    else:
        var, val = _literal(e)
    if var not in fluents:
        raise ValueError(f"Undeclared fluent {var!r}")
    atom = Condition()
    atom.condition_type = ConditionType.ONTIC
    atom.condition_operator = ConditionOperatorType.EQUAL
    atom.condition_variable, atom.target_value = var, val
    if not steps:
        return atom
    result = Condition()
    result.condition_type = ConditionType.EP
    result.condition_operator = ConditionOperatorType.EQUAL
    result.target_value = Ternary.TRUE
    result.condition_formula = formula = EP_formula()
    formula.epf_type, formula.ep_query, formula.ep_varphi = EPFType.EP, " ".join(steps), atom
    return result


@dataclass
class GroundAction:
    name: str
    guard: tuple | None = None
    audience: set = field(default_factory=set)
    effects: list = field(default_factory=list)
    information: tuple | None = None
    preconditions: dict = field(default_factory=dict)


PUBLIC = "@public"


def _private(agent):
    return f"@private:{agent}"


class CCObserver:
    def __init__(self, public_fluents, compatible, universe):
        self.public_fluents = tuple(public_fluents)
        self.compatible = compatible
        self.universe = universe
        # Scope the cache to this input.
        self.entailed = lru_cache(maxsize=4096)(self._entailed)

    def _entailed(self, mask):
        return tuple(var for var, compatible in self.compatible.items()
                     if mask & compatible == mask)

    def get1o(self, state, agent):
        own = _private(agent)
        public, private = state[PUBLIC], state[own]
        if not isinstance(public, int):
            raise ValueError("CC public evidence must remain common throughout projection")
        # An oblivious agent's view of another's private history is the
        # pre-event history. In that view there is no extra private evidence.
        mask = public & (private if isinstance(private, int) else self.universe)
        names = (*self.public_fluents, PUBLIC, own, *self.entailed(mask))
        return {var: state[var] for var in names}


class CCProblem(Problem):
    def __init__(self, source, agents, actions, initial, goals, observer):
        entities = {agent: Entity(agent, EntityType.AGENT) for agent in agents}
        initial.update({PUBLIC: observer.universe, **{_private(a): observer.universe for a in agents}})
        functions = dict.fromkeys(initial)
        model = EpistemicModel([], entities, functions, {}, {}, observer)
        super().__init__(entities, {}, {}, {}, {}, functions, initial, goals, model, observer, handlers=[])
        self.ground_actions = actions
        self.domain_path = self.problem_path = str(source)
        self.domain_name, self.problem_name = source.parent.name, source.stem
        self.conditions = {key: value for action in actions.values()
                           for key, value in action.preconditions.items()}
        self.initial_world_count = observer.universe.bit_count()

    def get_all_legal_actions(self, state, path, p_dict):
        truth, p_dict = self.check_conditions(self.conditions, path, p_dict)
        return {k: a for k, a in self.ground_actions.items()
                if all(truth[p] for p in a.preconditions)}, p_dict

    def generate_successor(self, state, action, previous_path):
        changes = {}
        for (variable, value), guard in action.effects:
            if state[guard[0]] == guard[1]:
                if variable in changes and changes[variable] != value:
                    raise ValueError(f"Conflicting effects in {action.name!r}")
                changes[variable] = value
        if action.information:
            kind, variable = action.information
            if kind == "announces" and not state[variable]:
                raise ValueError(f"False announcement in {action.name!r}")
            key = (PUBLIC if len(action.audience) == len(self.entities)
                   else _private(next(iter(action.audience))))
            changes[key] = state[key] & self.external.compatible[variable]
        return {**state, **changes}


def load(source: Path) -> Problem:
    """Load one original EFP CC file. Comments and published plans are ignored."""
    source = Path(source)
    raw = re.sub(r"%[^\n]*", "", source.read_text(encoding="utf-8-sig"))
    decl = {key: [] for key in ("fluent", "agent", "action")}
    initial, common, goal_text, rules = [], [], [], []
    for text in raw.split(";"):
        statement = " ".join(text.split())
        if not statement:
            continue
        word, _, body = statement.partition(" ")
        if word in decl:
            decl[word].extend(x.strip() for x in body.split(","))
        elif word == "initially":
            e = _expr(body)
            (common if e[0] == "C" else initial).append(e)
        elif word == "goal":
            goal_text.append(body)
        else:
            rules.append(statement)
    # EFP treats declarations as sets. CC_2_4_4 declares at_b4_1 twice.
    if any(not vals or any(not re.fullmatch(r"\w+", v) for v in vals)
           for vals in decl.values()):
        raise ValueError("Invalid CC declarations")
    fluents, agents = set(decl["fluent"]), set(decl["agent"])
    actions = {name: GroundAction(name) for name in decl["action"]}
    for text in rules:
        if m := re.fullmatch(r"executable (\w+) if (.+)", text):
            a = actions[m[1]]
            if a.guard is not None:
                raise ValueError(f"Multiple executability clauses for {a.name!r}")
            a.guard = _expr(m[2])
            a.preconditions = {repr(t): _condition(t, fluents, agents) for t in _parts(a.guard)}
        elif m := re.fullmatch(r"(\w+) causes (.+?) if (.+)", text):
            effect, guard = map(lambda s: _literal(_expr(s)), m.groups()[1:])
            actions[m[1]].effects.append((effect, guard))
        elif m := re.fullmatch(r"(\w+) (determines|announces) (\w+)", text):
            a = actions[m[1]]
            if a.information is not None:
                raise ValueError(f"Multiple information outcomes for {a.name!r}")
            a.information = m[2], m[3]
        elif m := re.fullmatch(r"(\w+) observes (\w+)", text):
            actions[m[2]].audience.add(m[1])
        else:
            raise ValueError(f"Unsupported CC declaration {text!r}")
    dynamic = {effect[0] for a in actions.values() for effect, _ in a.effects}
    for a in actions.values():
        if a.guard is None or not a.audience <= agents or not a.audience:
            raise ValueError(f"Missing executability or invalid audience for {a.name!r}")
        if a.effects:
            if a.audience != agents or a.information is not None:
                raise ValueError(f"CC ontic updates must be purely ontic and public: {a.name}")
            if any(v not in fluents or guard[0] not in dynamic for (v, _), guard in a.effects):
                raise ValueError(f"CC move effects must depend only on public dynamic positions: {a.name}")
        else:
            if not a.information or len(a.audience) not in {1, len(agents)}:
                raise ValueError(f"Unsupported CC information event {a.name!r}")
            kind, var = a.information
            if var not in fluents - dynamic:
                raise ValueError(f"CC observations must concern static facts: {a.name}")
            if kind == "announces" and not any(t[0] == "B" and t[2] == ("atom", var)
                                               for t in _parts(a.guard)):
                raise ValueError(f"CC announcements require belief in their content: {a.name}")
    pointed, public_facts, constraints = {}, {}, []
    for e in initial:
        for term in _parts(e):
            var, val = _literal(term)
            if var not in fluents or pointed.setdefault(var, val) != val:
                raise ValueError(f"Invalid initial assertion {term!r}")
    for _, members, formula in common:
        if set(members) != agents:
            raise ValueError("CC initial constraints must be common to every agent")
        constraints.append(formula)
        for t in _parts(formula):
            if t[0] == "atom" or (t[0] == "-" and t[1][0] == "atom"):
                var, val = _literal(t)
                if var not in fluents or public_facts.setdefault(var, val) != val:
                    raise ValueError(f"Inconsistent common initial literal {t!r}")
                if pointed.setdefault(var, val) != val:
                    raise ValueError(f"Common literal contradicts pointed world {t!r}")
    if set(pointed) != fluents or not dynamic <= public_facts.keys():
        raise ValueError("CC requires a complete pointed valuation and commonly known initial positions")
    if not all(_holds(c, pointed) for c in constraints):
        raise ValueError("The pointed world violates a common initial constraint")
    static = sorted(fluents - dynamic)
    masks = dict.fromkeys(static, 0)
    universe = 0
    for values in product((False, True), repeat=len(static)):
        world = {**pointed, **dict(zip(static, values))}
        if all(_holds(c, world) for c in constraints):
            bit = universe + 1
            universe |= bit
            for var, value in zip(static, values):
                if value == pointed[var]:
                    masks[var] |= bit
    goals = {text: _condition(_expr(text), fluents, agents) for text in goal_text}
    if not goals:
        raise ValueError("Missing CC goals")
    return CCProblem(source, agents, actions, pointed, goals,
                     CCObserver(sorted(dynamic), masks, universe))
