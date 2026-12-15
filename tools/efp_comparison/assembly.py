"""GJP encoding of the published Assembly Line instance with common preconditions."""

from hashlib import sha256
import logging

from epistemic_model import EpistemicModel
from pddl_model import Problem
from pddl_parser import PDDLParser


class Visibility:
    def checkVisibility(self, state, agent_index, var_name, entities, functions, schemas, types):
        schema, *arguments = var_name.split()
        if schema == "qualify":
            owner = arguments[0]
            return state.get(f"told {owner}") == 1 or (
                owner == agent_index and state.get(f"checked {owner}") == 1
            )
        if schema == "checked":
            return arguments[0] == agent_index
        if schema in {"assemble", "restart"}:
            # The initial state gives only an actual value. Both observe its public action.
            return state.get(var_name) == 1
        if schema == "told":
            return True
        raise KeyError(var_name)


class AssemblyProblem(Problem):
    def get_all_legal_actions(self, state, path, p_dict):
        actions, perspectives = super().get_all_legal_actions(state, path, p_dict)
        # FPDDL preconditions are conjunctive. Expose the two disjuncts as one source action.
        alternative = actions.pop("restart_second_disjunct", None)
        if alternative is not None:
            actions.setdefault("act_res", alternative)
        return actions, perspectives


def load(source):
    # A hand encoding of one pinned problem. Refuse other inputs, including modified goals.
    if sha256(source.read_bytes()).hexdigest() != "ffa440dfff9966c013027ed54dc874b549e85f72faac06d8ce9462beebfd1d52":
        raise ValueError(f"Unsupported Assembly input: {source}")
    handlers = [logging.NullHandler()]
    def query(operators, atom, value=1, target="true"):
        return f'(= (@ep ("{operators}") (= ({atom}) {value})) ep.{target})'

    def action(name, guard, effect):
        return f"(:action {name}\n:parameters ()\n:precondition ({guard})\n:effect ((assign ({effect}) 1)))"

    actions = []
    for agent, other in (("a", "b"), ("b", "a")):
        formula = f"+ b [{agent}]"
        actions.append(action(f"sense_{agent}", query(formula, f"qualify {agent}", target="unknown"),
                              f"checked {agent}"))
        actions.append(action(f"tell_{other}", query(formula, f"qualify {agent}"), f"told {agent}"))
    both_qualified = " ".join(query("+ cb [a,b]", f"qualify {agent}") for agent in ("a", "b"))
    actions.extend([
        action("act_assemble", both_qualified, "assemble"),
        action("act_res", query("+ b [a] + b [b]", "qualify a", 0), "restart"),
        action("restart_second_disjunct", query("+ b [b] + b [a]", "qualify b", 0), "restart"),
    ])
    schemas = ["qualify", "checked", "told"]
    functions = " ".join(f"({schema} ?i - agent)" for schema in schemas) + " (assemble) (restart)"
    domain = f"(define (domain assembly) (:types\nagent\n) (:functions {functions}) {' '.join(actions)})"
    init = " ".join(f"(assign ({schema} {agent}) {int(schema == 'qualify')})"
                    for schema in schemas for agent in ("a", "b"))
    ranges = " ".join(f"({name} integer [0,1])" for name in [*schemas, "assemble", "restart"])
    goals = " ".join(query(f"+ b [{agent}]", "assemble") for agent in ("a", "b"))
    instance = f"""(define (problem assembly_c) (:domain assembly) (:agents\na b - agent\n) (:objects)
        (:init {init} (assign (assemble) 0) (assign (restart) 0))
        (:goal (and {goals})) (:ranges {ranges}) (:rules))"""
    parser = PDDLParser(handlers)
    domain_parts = parser.domainParser(parser.formatDocument(domain))
    _, _, entities, types, functions, actions, rules, variables, initial, goals, nesting = (
        parser.problemParser(parser.formatDocument(instance), *domain_parts)
    )
    visibility = Visibility()
    model = EpistemicModel(handlers, entities, variables, functions, types, visibility, nesting)
    return AssemblyProblem(entities, types, functions, actions, rules, variables,
                           initial, goals, model, visibility, handlers)
