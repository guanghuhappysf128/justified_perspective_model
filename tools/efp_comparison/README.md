# Comparing GJP and EFP on published group-belief tasks

The comparison covers the 17 Collaboration and Communication (CC) and three Coin in the Box files with common-belief goals in the ICAPS 2020 benchmark directory. It includes both published CC filenames ending in `_wrong` and checks the formulas in those files. One additional Assembly Line instance has common belief in the preconditions of `act_assemble` and an individual belief goal for each of two agents. The extension set adds three CC and eight Rich Coin instances from the `deep` repository. The same native EFP binary solves both suites. [EFP inputs](https://github.com/FrancescoFabiano/EFP/tree/53faf4ae2e31c78eae9504e7ea5f8007d84ac486/exp/pre_IJCAI2021/ICAPS20) · [Additional inputs](https://github.com/FrancescoFabiano/deep/tree/9690957984e7df9f86d500390a8a3c6cf01f7d4a/exp/all)

## Run native C++ GJP

### Coin projection summaries

The native solver's `--efp` entry point automatically compiles supported Coin
and Rich Coin goals and action preconditions into incremental state variables.
If a query falls outside the supported fragment, the complete-history evaluator
handles the instance. Pass `--coin-history` to force complete histories and
`--coin-summary` to select automatic mode explicitly. The JSON field
`duplicate_key` reports `world` for compiled Coin instances and `history`
for history evaluation. Both modes read the original EFP actions and goals.

For an ordinary fluent and a chain of individual beliefs, let S contain the
agents in that chain. Initially all ordinary fluents are common in these Coin
inputs. An update reaches every level of the chain exactly when all of S are
in the event's audience. The summary keeps the value from the last such update.
An intermediate oblivious observer loses the current event label, making its
updates invisible at deeper levels.

The static coin outcome begins unknown to each observer. For each prefix S
ending in agent i, keep a bit indicating whether an information event has
ever included all of S and fully informed i. A chain knows the outcome when
every prefix bit holds. These events may occur in different orders because a
GJP observation of an unknown value can retrieve a later concrete parent
value. For terminal common belief in the true outcome, every group member
must have a corresponding full-group bit. This is sufficient for every
shorter prefix and necessary for chains that visit the whole group and end
in that member. Unknown and true remain distinct during goal evaluation.

This compilation accepts positive individual belief chains over Boolean
literals and a terminal common-belief operator for the actual coin outcome.
It also handles the adapter's learned-whether variables and outer negations.
A terminal common query asking whether a learned-whether flag is false can
be compiled if an agent in its group also occurs in the surrounding belief
chain. For this monotone flag subsequent projections can only lose evidence,
and repeating that shared agent retains all evidence in the prefix. Search reads
only the resulting finite state. Equal summary states agree on the compiled
goals and guards and on the summary after every future action. BFS can thus
merge them while retaining shortest-plan guarantees.

```bash
cpp/build/jpm_cpp_solver --efp ../results/efp-deep-source/CoinBox_Rich/Coin_in_the_Box__pl_23.txt --coin-summary --search bfsdc
python3 tools/efp_comparison/extended_native.py ../results/native-long --cpus 2,4 --seconds 3600 --gib 16 --coin-history
python3 tools/efp_comparison/extended_native.py ../results/native-coin-summary-long --cpus 2,4 --seconds 3600 --gib 16 \
    --coin-summary --reference-binary ../results/native-long/jpm_cpp_solver
```

The additional reference replay selects full-history mode on current binaries
and also accepts the archived full-history binary from before this compilation.

The extended harness freezes the executable, pins each case to one logical CPU,
records peak resident memory and enforces wall and address-space limits per
process. Each plan is replayed in fresh GJP and stock EFP processes or matched
to a previous successful EFP replay with exactly the same input checksum and
plan. `--reference-binary` additionally replays each plan with a separate
full-history GJP binary.

### Matched native wall times

With the primary measurements in `../results/gjp-coin-summary-3600s-16g`
and `../results/efp-3600s-16g`, the following commands repeat every jointly
validated file and policy for which stock EFP originally took under ten
seconds. Each planner runs three times with alternating order on one CPU.
Each repeat must reproduce its corresponding cross-validated plan. The
second control runs both binaries through identical Bubblewrap configurations
with GCC 13.3 and optimization level `-O1`.

```bash
python3 tools/efp_comparison/paired_native.py ../results/gjp-efp-paired --cpu 14
cmake -S cpp -B cpp/build-coin-fair-o1 -DCMAKE_BUILD_TYPE=Release '-DCMAKE_CXX_FLAGS_RELEASE=-O1 -DNDEBUG'
cmake --build cpp/build-coin-fair-o1 --target jpm_cpp_solver --parallel 3
python3 tools/efp_comparison/paired_control.py ../results/gjp-efp-paired-control --cpu 14
python3 tools/efp_comparison/paired_report.py ../results/gjp-efp-paired
python3 tools/efp_comparison/paired_report.py ../results/gjp-efp-paired-control
```

To cover every dual-validated EFP result, time the remaining cases separately,
then combine their per-instance medians with the fast control:

```bash
python3 tools/efp_comparison/paired_control.py ../results/gjp-efp-paired-slower --minimum-primary-wall 10
python3 tools/efp_comparison/paired_report.py ../results/gjp-efp-paired-control \
    --extra ../results/gjp-efp-paired-slower --output ../results/gjp-efp-paired-all-shared
```

For Deep, `python3 tools/efp_comparison/paired_deep.py ../results/gjp-deep-paired --cpu 14`
compares the two native Release executables on the jointly validated cases
for which Deep's primary search took at most two seconds. Its primary records
come from `../results/alt-3600s-16g`. The command writes a domain table,
per-instance medians and the trial logs.

From the repository root, build the release executable and use the wall-time
harness for the 32 original inputs. It pairs each C++ search with the archived
Python and EFP BFS timings by source checksum and logical CPU. It replays each
new plan in C++ GJP and stock EFP. The two larger CC cases have separate
extended EFP validation records.

```bash
cmake -S cpp -B cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build cpp/build --parallel
python3 tools/efp_comparison/native.py cpp/build/jpm_cpp_solver ../results/native-bfs-run
python3 tools/efp_comparison/native.py cpp/build/jpm_cpp_solver ../results/native-greedy-run --search greedy
```

## Eight supplementary ICAPS20 fixtures

After building the C++ solver and running `setup_efp.py`, run both BFS and
greedy on the five CB_simple and three NewMA correctness files with the same
per-process limits. Choose an available logical CPU.

```bash
python3 tools/efp_comparison/extra_fixtures.py cpp/build/jpm_cpp_solver ../results/extra-fixtures-reproduction --cpu 6 --seconds 3600 --gib 16
```

Each original plan is replayed in both EFP and C++ GJP. Removing the last
action of each multi-action BFS plan provides a negative control. Two additional
goal variants test whether the oblivious agent learns the outcome of a private
action. The command writes per-search checkpoints, logs, `results.json`
and `observer-controls.json` to the output directory.

## Reproduce the Python GJP and EFP baseline

Use Ubuntu 24.04 x86-64 with Git, G++, Make, Python 3.12 and the JPM Python environment. The setup builds the pinned EFP source and checks hashes for the native inputs. Build tools are unpacked into the sibling `results` directory. Each invocation of EFP runs in a fresh Bubblewrap namespace.

```sh
python3 tools/efp_comparison/setup_efp.py
.venv/bin/python tools/efp_comparison/compare.py ../results/efp-wall-60s --cpus 2,4,6,8,10,12 --seconds 60 --gib 8
.venv/bin/python tools/efp_comparison/repeat.py ../results/efp-wall-60s
.venv/bin/python tools/efp_comparison/report.py ../results/efp-wall-60s
```

Use a fresh results directory when reproducing the study with a different checkout or configuration. Choose CPU IDs from separate physical cores on the host. The default uses one allowed CPU. Both planners run sequentially on the same CPU for a given instance. Other pairs can run on other cores. The first pass alternates planner order across cases. Repeats measure the cases for which both searches returned plans and all four independent replays passed.

### Python baseline timings

Elapsed wall time starts at process launch and ends at process exit. It covers startup, reading the pinned input, building the representation, search, plan output, and teardown. This includes Python startup and adapter work for GJP, and the namespace launcher for EFP. Each search has one CPU, a wall deadline, and the same per-process virtual address space cap. Compilation and both validators run outside the measured search. Store `metadata.json`, `records/` and `logs/` with the report for the precise executable, inputs, environment and outcomes.

GJP uses the Python JPM `bfsdc` implementation. EFP was built with G++ 13.3 and `-O1` for this comparison. It uses its native possibilities representation with breadth-first search and `-check_visited`. Each planner uses its own duplicate detection and action ordering. There is no plan-length cutoff. Both search the complete grounded action set for each included source problem. Header witnesses play no role in search.

### Python baseline encodings and validation

- **CC** reads the original movement rules, public and private observations, static initial constraints and all goals. The adapter enumerates compatible initial valuations of the static facts and records public and private evidence as bit sets. Agents can deduce static facts entailed by their evidence. This initialization is included in the GJP timing.
- **Coin** reads the original executability, conditional effects, full and partial observer rules, and goals. The adapter uses event observations and a per-agent marker for whether that agent has learned the value of the unchanged coin. This lets a partial observer see another agent learn the answer while remaining ignorant of the answer themselves. Rich Coin uses the same adapter.
- **Assembly Line** is a hand encoding tied to the SHA-256 of the original file. Sensing is private, telling is public, and assembly requires common belief in both qualifications. The restart action retains its two alternative nested-belief guards.

Each returned plan is replayed from scratch on the original input with EFP and on its GJP encoding. EFP replay requires an explicit goal message for the **entire action sequence**. The report distinguishes an invalid plan from a validator hitting its resource limit. Agreement shows plan compatibility for the checked sequences. The timing comparison applies to these encodings and solver implementations.
## Deep and PLATO

Run these commands from the JPM repository on the same Ubuntu host as the EFP comparison.
The setup requires a C++20 compiler, CMake, Boost, Python with venv, and the EFP runtime
from `setup_efp.py`. It checks out the exact benchmark release of Deep and the upstream
PLATO theory, builds Deep in Release mode, and installs clingo 5.8.0 in a separate
environment. Pass the desired native GJP executable for independent plan replay.

```bash
python3 tools/efp_comparison/setup_alternates.py
python3 tools/efp_comparison/alternates.py --gjp cpp/build/jpm_cpp_solver --output ../results/deep-long --mode deep-bfs deep-greedy --seconds 3600 --gib 16 --cpu 8
python3 tools/efp_comparison/adjudicate_deep.py ../results/deep-long
python3 tools/efp_comparison/alternates.py --gjp cpp/build/jpm_cpp_solver --output ../results/plato-communication --mode plato --selection communication --seconds 30 --gib 1 --cpu 1
python3 tools/efp_comparison/audit_plato.py --output ../results/plato-input-audit.json
```

Deep uses `-s BFS -c -r` or `-s HFS -u SUBGOALS -c -r`. The optional
`deep-bfs-bisim` and `deep-greedy-bisim` modes also enable fast bisimulation contraction.
Deep's subgoal-count heuristic additionally scores the individual and depth-two beliefs
implied by each common goal. PLATO iterates plan length in a single clingo process with
the frumpy configuration. Its timed invocation starts with the upstream EFP exporter
(`-generate_asp`). Each result records the original goal list, source hash, plan, wall
time, resource outcome and separate validation results. Published PLATO's common-belief
reachability can accept a spurious plan for Assembly-C, so report cross-validated
coverage explicitly and use the communication cohort for independent performance comparisons.

For disagreements on a returned Deep plan, `adjudicate_deep.py` replays the exact
sequence through Deep's native execution mode and through the original EFP binary
with `-st KRIPKE_OPT`. It writes `adjudication.json` alongside the original
records, with separate counts for default EFP agreement and acceptance by GJP
plus either EFP representation. The aggregate keys preserve the suite, source
checksum, search policy and plan checksum. The default disagreement remains
visible even when the optimized Kripke replay accepts the plan.
## Full ICAPS20 coverage and long runs

The expanded comparison reads every original file in the ICAPS20 archive and the 11 distinct Deep additions selected for the group comparison. This includes Grapevine, both Selective Communication directories, and eight additional fixtures. The C++ communication adapter reads actual action guards, simultaneous effects, initial knowledge, conditions on listeners, and signed nested goals. Source comments are only used in the separate header-plan audit.

After provisioning the pinned inputs and executables, run the commands below from the JPM repository. Use a fresh output directory when the executable or resource budget changes. The expanded workers reuse validated identical plans on the same source and verifier build. Validation takes place outside the measured search time.

```bash
python3 tools/efp_comparison/all_domains.py ../results/all-domain-audit --audit --cpu 0
python3 tools/efp_comparison/all_domains.py ../results/all-domain-3600s-16g --cpu 2 --engine gjp --seconds 3600 --gib 16 --skip-families CB_simple correctness
python3 tools/efp_comparison/all_domains.py ../results/all-domain-3600s-16g --cpu 2 --engine efp --seconds 3600 --gib 16 --skip-families CB_simple correctness
python3 tools/efp_comparison/suite_report.py
python3 tools/efp_comparison/verify_release.py --binary cpp/build/jpm_cpp_solver
```

The commands above run the additional benchmark files. The 32 primary files and eight auxiliary fixtures use separate recorded campaigns. The combined report retains search exhaustion, resource failures, replay rejection, and missing measurements. The [combined results](../../../results/planner-comparison/report.md) link each instance to its search and replay record.

To regenerate the wall-time figure from the repeated controls, use a Python environment with Matplotlib and run `python tools/efp_comparison/plot_matched.py` before `suite_report.py`.
