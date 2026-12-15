# Group Justified Perspective planner

The native C++20 planner reads the paper's F-PDDL files and the original EFP
comparison files directly. Parsing, grounding, perspective construction,
group evaluation, search and plan replay run in one executable. The group
belief semantics follow the GJP manuscript at `774248d`. The Python
implementation extends `package` at `e1317f52` and serves as a reference for
the archived SoCS 2026 plans and regression checks.

## Build and run the C++ planner

From this repository on Linux or WSL, build a release executable and run the tests.

```bash
cmake -S cpp -B cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build --parallel
ctest --test-dir cpp/build --output-on-failure

cpp/build/jpm_cpp_solver -d benchmarks/group_number/domain.pddl \
    -p benchmarks/group_number/problem_n5.pddl --search greedy --timeout 60
cpp/build/jpm_cpp_solver -d benchmarks/group_number/domain.pddl \
    -p benchmarks/group_number/problem_n5.pddl \
    --replay "single_peek a" "return a" "subtraction1 c" "single_peek b"
cpp/build/jpm_cpp_solver --efp ../results/efp-source/Coin_In_The_Box/Coin_in_the_Box__pl_5.txt \
    --search bfsdc --memory-mib 8192
```

Group search supports breadth-first search (`bfs`), breadth-first search with
duplicate checking (`bfsdc`, the default), and greedy best-first search ranked
by the count of unsatisfied goals (`greedy`). Greedy uses FIFO order within
each goal count. BFS yields shortest unit-cost plans. The solver writes JSON
to standard output. `--replay` consumes the remaining action arguments, while
`--plan-actions` accepts a single comma-separated string. An empty replay
checks the initial state. A resource or depth limit is reported separately
from exhaustion.

The native planner also accepts the individual JPM benchmark F-PDDL domains
with their registered C++ observers, or grounded individual JSON through
`--task`. Run `cpp/build/jpm_cpp_solver --help` for the available individual
search algorithms. New domain-specific visibility functions are registered
in C++. The EFP adapter implements the Coin, Rich Coin, Collaboration and
Communication, and Assembly encodings used in the comparison.

Adding an `eb`, `db`, or `cb` query to an F-PDDL goal or action selects the
group engine automatically. Adapted domains can use an existing registered
visibility function with the group engine's integer and enumeration fragment.
Pooling requires each observer to return the parent value of every visible
variable. Gossip's computed call-history observations and individual nesting
bounds belong to the individual engine.

### Duplicate checking

The group engine interns complete state vectors and pairs of prefix-history
ID and state ID. It compares the complete keys when hashes collide. Each
distinct history receives an integer ID, so the visited table uses one bit
per ID up to its highest entry. Histories also share cached projections and
common-belief fixed points. State vectors, histories and caches require
additional memory beyond the visited bitmap.

The group F-PDDL adapters for Number, Grapevine and Coin retain distinct histories that end in the same
physical state. An observer can remember something different on each path.
The native group loaders allow an immediate repetition of the identical
complete state to be skipped during duplicate-checked search. Replay retains
every action. In the supported CC encoding the current positions and the public
and private evidence masks determine later beliefs. Its visited bitmap can
therefore use the complete state ID across different paths.

The native EFP loader compiles supported Coin and Rich Coin goals and action
preconditions to finite summaries of past observations. The current state,
including these summaries, determines future executability and goal truth.
The visited bitmap then uses the complete state ID. Inputs outside this
fragment automatically use the history evaluator. Use `--coin-history` with
`--efp` to select full histories explicitly. The JSON `duplicate_key` field
reports `world` or `history` for each input.

### Reproduce the EFP wall-time comparison

With the original comparison inputs, EFP runtime and historical baseline
records in `../results`, run the harness once per search configuration.
Python launches and times the executables and checks their output.

```bash
python3 tools/efp_comparison/native.py cpp/build/jpm_cpp_solver ../results/native-bfs-run
python3 tools/efp_comparison/native.py cpp/build/jpm_cpp_solver ../results/native-greedy-run --search greedy
```

With the Python reference environment below, run these checks to compare the
paper's plan lengths and truth values, the original EFP witnesses, and the
individual F-PDDL and JSON entry points.

```bash
python tests/check_cpp_group_fpddl.py cpp/build/jpm_cpp_solver --search-reference ../results/group-bfsdc.json
python tests/check_cpp_efp.py cpp/build/jpm_cpp_solver
python tests/check_cpp_individual_fpddl.py cpp/build/jpm_cpp_solver --all
```

## Python reference setup

From the repository root on Linux or WSL, use Python 3.12 or newer. The
following versions were used for the regression runs.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install numpy==2.4.4 psutil==7.2.2 pytz==2026.1.post1
export PYTHONHASHSEED=0
```

## Replay Number with the Python reference

Replay the four actions in Example 3 against the archived N5 goal.

```bash
python jp/instance_runner.py \
  -d benchmarks/group_number/domain.pddl \
  -p benchmarks/group_number/problem_n5.pddl \
  -e benchmarks/group_number/group_number.py \
  --plan_actions "single_peek a,return a,subtraction1 c,single_peek b"
```

Agent `a` remembers 2 and `b` observes 1. The pooled perspective gives 1.
Common belief of `n < 3` holds over three distinct histories. To search for a
plan, replace `--plan_actions` and its value with `-s bfsdc --max-depth 4`.
Use `--plan_actions=` to check the initial state. The CLI writes a log and a
JSON result under `output/` by default. Select another directory with `-o`.

## Group queries

Use the same syntax in goals and action preconditions. Each signed layer in
the quoted string applies to the layers to its right and the final comparison.

```lisp
(= (@ep ("+ eb [a,b]") (< (num c) 3)) ep.true)
(= (@ep ("+ db [a,b]") (= (num c) 2)) ep.false)
(= (@ep ("+ b [a] + cb [a,b]") (= (num c) 2)) ep.true)
```

- `eb` evaluates the inner formula over the members' individual perspectives.
- `db` pools observations at each timestamp and builds one perspective.
- `cb` repeatedly projects the current set of histories until it is unchanged.

Uniform and common belief take the minimum in the order FALSE < UNKNOWN < TRUE.
Each layer applies its sign after evaluating the inner formula. `+` preserves
the result, `!` negates it while preserving UNKNOWN, and `$` tests for UNKNOWN.
At the outer comparison, `!= ep.true` accepts both FALSE and UNKNOWN.

Groups are nonempty sets of agents. Parameters may occur in a precondition,
for example `+ eb [?i,b]`. Individual and group belief can be nested.
Group knowledge, group seeing, group queries mixed with knowledge or seeing,
bounded group reasoning, and scalar group `@jp` queries are unsupported.
An individual `@jp` still returns a scalar. A pending assignment that reads
its own masked value uses the speaker's pre-action perspective.

Group domains specify deterministic, state-based visibility. A visible variable
contributes its parent value. If that value is unknown, the observation still
counts. At each timestep, retrieval is limited to the history so far. If a
remembered value differs from the current value and would be visible if
substituted, the resulting perspective records UNKNOWN for that variable.

## Benchmarks and verification

```bash
python -m unittest discover -s tests -v
python tools/check_benchmark_regressions.py --suite all
python tools/check_group_benchmarks.py
python tools/check_group_benchmarks.py --search --case N5 --case N5_table
python tools/check_group_benchmarks.py --search --algorithm bfsdc \
    --timeout-seconds 600 --memory-gb 4 --json-out output/group-bfsdc.json
python tools/measure_group_belief.py --repeats 21 --json-out output/group-evaluation.json
```

The replay checker covers 17 archived goals and six variants of the printed
table. Each variant has two checks. The archived plan must be legal and miss
the printed goal. A separately constructed plan must satisfy that goal.
The archive checksum, original filenames, plans and historical metrics are in
the two `socs2026.json` files in `benchmarks/group_number` and
`benchmarks/group_grapevine`.

The last two columns give shortest plan lengths found by `bfsdc` in the
ported domains. Each plan passed replay.

| Cases | Archived goal | Printed goal | Archived steps | Printed steps |
|---|---|---|---:|---:|
| N5 | Common belief of `n < 3` | Common belief of `n < 2` | 4 | 5 |
| N6 | `b` believes the group commonly believes 2, and `a` believes it commonly believes 1 | The roles are reversed | 4 | 4 |
| G4, G8, G9 | The second query must be UNKNOWN | The second query must be FALSE | 4 | 5 |
| G5 | The second query must be UNKNOWN | The second query must be FALSE | 6 | 7 |

Number enforces its declared range of 0 through 4. Group Grapevine retains
all four secrets and restricts announcements to `a`'s secret, as in the
archived action filter. A move or utterance clears the previous announcement
without an extra `quiet` action.

## Interpreting results

With `--search`, the checker runs a new search and replays the returned plan
on a fresh problem. The default depth limit is the length of the known plan.
Use `--max-depth` to override it. A depth limit, timeout or memory limit gives
an incomplete search. Replay reports legality and signed goal values, with a
separate validity flag that is null for an interrupted run.

For the Python reference, `bfs` is unpruned. `bfsdc` merges equal successors of
the same history. Starting from one initial state, this preserves every
distinct state sequence, including sequences that revisit a physical state.
Both modes select a shortest plan on generation under unit action costs.
Neither prunes on UNKNOWN goals. This conservative policy can require
substantial memory and time on long paths. Node counts and runtimes depend
on the policy and action order and can differ from the archived results.

`common_calls` counts requests, including nested queries and cache hits.
`common_computations` counts fixed points actually computed.
`common_average` and `common_max` count projection rounds, including the
final equality check. `common_size_average` and `common_size_max` refer to
distinct complete histories at convergence. Averages are over requests.
`epistemic_calls` counts condition or effect batches. Its average time is
in milliseconds, and `search_time` is in seconds.

The timing tool uses a synthetic Number history with two variables and four
agents. It varies the subgroup and trace prefix independently, evaluates one
query with fresh caches per sample, and excludes parsing and search time.
The JSON includes the trace, all samples and the median in milliseconds.

## Other guides

- [EFP group-belief encodings and wall-time comparison](tools/efp_comparison/README.md)
- [EPDDL conversion and plan validation](EPDDL_TO_FPDDL_WORKFLOW.md)
- [Converted benchmark status](converted_from_epddl/README.md)
