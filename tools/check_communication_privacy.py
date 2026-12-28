"""Replay Grapevine and Corridor messages with JPM and compare complete observations."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jp"))

from epistemic_model import EpistemicModel
from individual_belief import IndividualBeliefModel
from instance_runner import load_module_from_path
from pddl_model import Problem
from pddl_parser import PDDLParser
from util import format_JPstr2PerspectiveKey, special_value


def load_problem(problem_path: Path, model_class=EpistemicModel) -> Problem:
    folder = problem_path.parent
    external = load_module_from_path(folder / f"{folder.name}.py").ExternalFunction([])
    parsed = PDDLParser([]).run(folder / "domain.pddl", problem_path)
    _, _, entities, types, schemas, actions, rules, functions, initial, goals, nesting = parsed
    jp = model_class([], entities, functions, schemas, types, external, nesting)
    return Problem(entities, types, schemas, actions, rules, functions, initial, goals,
                   jp, external, handlers=[])


def step(problem, path, name):
    state = path[-1][0]
    legal, _ = problem.get_all_legal_actions(state, path, {})
    if name == "quiet as":
        assert set(legal) == {name}, legal.keys()
    successor = problem.generate_successor(state, legal[name], path)
    assert successor is not None, name
    path.append((successor, name))


def belief_value(jp, path, query, field):
    cache = {}
    jp.generate_ps_from_jp_query(query, "", [s for s, _ in path], jp.nesting_base, cache)
    return cache[format_JPstr2PerspectiveKey(query)][-1][field]


def check_grapevine(problem):
    jp = problem.epistemic_model
    path = [(problem.initial_state, "")]

    def belief(query):
        return belief_value(jp, path, query, "shared_value as")

    def announce(action, listener, outsider, message):
        step(problem, path, action)
        step(problem, path, "quiet as")
        states = [s for s, _ in path[-3:]]
        outside = [jp.get1o(s, outsider) for s in states]
        assert outside[0] == outside[1] == outside[2], (action, outsider)
        inside = [jp.get1o(s, listener) for s in states]
        room = states[0][f"agent_loc {listener}"]
        channel = f"channel as r{room}"
        assert [obs[channel] for obs in inside] == [0, 1, 0], action
        unseen = special_value.UNSEEN
        assert [obs["shared_value as"] for obs in inside] == [unseen, message, unseen], action
        assert belief(f"b [{listener}]") == message, action

    step(problem, path, "move_right c")
    announce("sharing_own_secret a as", "b", "c", "t")
    step(problem, path, "move_left c")
    assert belief("b [c]") == special_value.HAVENT_SEEN  # Arriving after quiet.
    step(problem, path, "move_right c")
    announce("lying_own_secret a as", "b", "c", "f")
    assert belief("b [c]") == special_value.HAVENT_SEEN
    step(problem, path, "move_right b")
    announce("sharing_others_secret b as", "c", "a", "f")
    step(problem, path, "move_left b")
    announce("sharing_own_secret a as", "b", "c", "t")
    # C heard B's relay but missed the correction in the other room.
    assert belief("b [c]") == belief("b [c] b [b]") == "f"

    # A must remember that room 1 went quiet before leaving it. Otherwise
    # A can mistakenly attribute the next room 2 announcement to B as well.
    step(problem, path, "move_right a")
    announce("sharing_others_secret b as", "d", "a", "t")
    announce("lying_own_secret a as", "c", "b", "f")
    assert belief("b [a] b [b]") == "t"


def check_corridor(problem):
    jp = problem.epistemic_model
    path = [(problem.initial_state, "")]
    agents = problem.types["agent"].entity_index_list

    def check_silence():
        for agent in agents:
            obs = jp.get1o(path[-1][0], agent)
            assert obs["shared_loc s"] == obs["shared_value s"] == special_value.UNSEEN

    def shout(action, message):
        before = path[-1][0]
        step(problem, path, action)
        after = path[-1][0]
        for agent in agents:
            obs = jp.get1o(after, agent)
            if abs(before[f"agent_loc {agent}"] - before["agent_loc a"]) <= 1:
                assert obs["shared_loc s"] == before["agent_loc a"]
                assert obs["shared_value s"] == message
            else:
                assert obs == jp.get1o(before, agent), (action, agent)

    check_silence()
    step(problem, path, "move_right a")
    step(problem, path, "sense a s")
    step(problem, path, "move_left a")
    shout("shout_truth a s", "t")  # B is adjacent and C is out of range.
    assert belief_value(jp, path, "b [c]", "shared_value s") == special_value.HAVENT_SEEN
    for _ in range(3):
        step(problem, path, "move_right a")
        check_silence()
    shout("shout_lie a s", "f")  # C is adjacent and B remembers the earlier truth.
    assert belief_value(jp, path, "b [b]", "shared_value s") == "t"
    assert belief_value(jp, path, "b [c]", "shared_value s") == "f"
    shout("shout_truth a s", "t")
    step(problem, path, "move_left a")
    check_silence()
    step(problem, path, "move_left a")
    shout("shout_lie a s", "f")
    step(problem, path, "sense a s")
    check_silence()
    assert belief_value(jp, path, "b [b]", "shared_value s") == "f"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--individual-jp", action="store_true",
                        help="replay with retrospective individual belief")
    model_class = IndividualBeliefModel if parser.parse_args().individual_jp else EpistemicModel
    for folder, check in (
        (ROOT / "benchmarks/grapevine", check_grapevine),
        (ROOT / "converted_from_epddl/grapevine", check_grapevine),
        (ROOT / "benchmarks/corridor", check_corridor),
        (ROOT / "benchmarks/new_corridor", check_corridor),
    ):
        problems = sorted(set(folder.glob("*.pddl")) - {folder / "domain.pddl"})
        assert problems, folder
        for problem_path in problems:
            check(load_problem(problem_path, model_class))
            print("PASS", problem_path.relative_to(ROOT))
