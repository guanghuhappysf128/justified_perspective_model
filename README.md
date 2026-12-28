# Justified Perspective Model

## Installation

1. **Create and activate a virtual environment** (recommended to isolate dependencies):
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
   ```

2. **Install the project dependencies** (`numpy` and `pytz`):
   ```bash
   pip install -e .
   ```

3. **Create a logs directory** (the runner expects this folder to exist for its log files):
   ```bash
   mkdir logs
   ```

## Running an Example

To run the **Coin** example, use the following command:

```bash
python jp/instance_runner.py -d benchmarks/coin/domain.pddl -p benchmarks/coin/problem_01.pddl -e benchmarks/coin/coin.py -s bfsdc
```

### CLI Arguments:
- `-d` or `--domain`: Path to the PDDL domain file
- `-p` or `--problem`: Path to the PDDL problem file
- `-e` or `--external`: Path to the external Python function file associated with the domain

## Individual belief with hindsight

The Python [individual belief model](docs/individual-jp.md) computes a
perspective over an entire history, including nested individual beliefs.
Search and replay use `--jp-model auto` by default. This selects revised JP
except for Gossip, whose observations transform values. Use `--jp-model legacy`
for the original evaluator or `--jp-model revised` to require literal observations.
Use `--plan_actions 'peek b,return b,peek a'` to replay a comma-separated plan.
In the revised model,
Coin and Thief use sighting bits for duplicate detection. See the
[benchmark assumptions](docs/individual-jp.md#current-benchmark-scope)
before enabling this shortcut in another domain.

Run the property tests and replay the communication benchmarks from the repository root.

```bash
python -m unittest discover -s tests
python tools/check_communication_privacy.py --individual-jp
```

## Action costs in Python JPM

In JPM's F-PDDL dialect, each action has an optional `:cost` field. Its value
is a non-negative integer and defaults to 1. All groundings inherit the same cost.

```pddl
(:action wait
    :parameters (?a - agent)
    :precondition ((= (ready ?a) 0))
    :effect ((assign (ready ?a) 1))
    :cost 0
)
```

Search and plan validation report `plan_cost` as the sum of action costs and
`path_length` as the number of actions. A plan with costs 2, 0, 1, 2 has length
4 and cost 5. Every action still contributes a state to the epistemic history.
A valid empty plan costs 0. Failed searches and invalid plans have no cost
(`None` in Python, `null` in JSON).

The BFS variants order nodes by accumulated cost. With unit costs this gives
breadth-first order. A* and `solution_finder` add the heuristic to that cost.
The existing goal-count heuristic can overestimate the remaining cost.
Greedy variants retain their heuristic ordering and report the cost of the
plan they find. Use `--plan_actions` with a comma-separated plan to validate
the full sequence and see its cost.

## Guides

- [EPDDL_TO_FPDDL_WORKFLOW.md](EPDDL_TO_FPDDL_WORKFLOW.md): end-to-end workflow for grounding an EPDDL instance, converting it to F-PDDL, solving it with JPM, translating the plan back, and validating it in `plank`
- [converted_from_epddl/README.md](converted_from_epddl/README.md): current converted-benchmark status table and validation summary
