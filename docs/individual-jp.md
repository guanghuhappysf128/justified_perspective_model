# Individual justified perspectives

This specification fixes the individual belief variant of Definitions 1–3 of
*The JP model in full*. It uses ordinary composition at every depth. There is
no holder-dependent mark, preservation guard or group operator.

## Inputs and observations

Fix a finite variable set $V$. An input history $h=(s_0,\ldots,s_n)$ assigns
each variable at every timestamp. An assignment may have value $\bot$
(unknown). A global history contains only concrete values. A perspective may
contain unknowns and can itself be the input to another agent.

Let $o_t=O_i(s_t)$ be a partial state. A sighting of $v$ means
$v\in\mathrm{dom}(o_t)$, even if its value is $\bot$. Python uses
`special_value.HAVENT_SEEN` for $\bot$ and `special_value.UNSEEN` for a missing
assignment in a dense observation. They must remain distinct.

Write $x\sqsubseteq y$ when every assignment in $x$ is present in $y$ with
the same value or has value $\bot$ in $x$. In contrast, $\subseteq$ compares
literal assignments. The model assumes the following properties of $O_i$.

1. $O_i(s)\subseteq s$.
2. $O_i(O_i(s))=O_i(s)$.
3. $s\sqsubseteq s'$ implies $O_i(s)\sqsubseteq O_i(s')$.
4. For fixed points $c_0\subsetneq c$ of $O_i$, some
   $u\in\mathrm{dom}(c)\setminus\mathrm{dom}(c_0)$ is visible in
   $c_0\cup\{u=c(u)\}$. This rules out visibility that requires several
   hidden assignments to be added together before any of them is visible.

These are requirements on the domain. A planner cannot infer them from one run.

## Retrieval and the two sweeps

$R(h,t,v)$ returns $s_t(v)$ if the timestamp and assignment exist, and
$\bot$ otherwise. It never searches neighbouring states.

For each variable and each timestamp $t$, let $p$ be the last sighting at or
before $t$ and $q$ the first sighting strictly after $t$. At a non-sighting
$j$, a candidate $e$ is ruled out exactly when

$$
v\in\mathrm{dom}\bigl(O_i(o_j\cup\{v=e\})\bigr).
$$

Only the observation and the proposed assignment enter this test. For each
cell of $f_i(h)$, use the first applicable case below.

1. **Memory.** If $p$ exists and $R(h,p,v)$ is never ruled out in $(p,t]$,
   use it. This includes the current sighting.
2. **Hindsight.** If $q$ exists and $R(h,q,v)$ is never ruled out in $[t,q)$,
   use it. This can fill cells before the first sighting.
3. **Unknown.** Otherwise use $\bot$.

Between consecutive sightings, sweep forward until memory fails, then
backward from the next sighting over the remaining gap until hindsight fails.
A blind sighting supplies $\bot$ as a valid memory. By monotonicity it cannot
be ruled out, so hindsight cannot replace it before the next sighting. A
concrete memory once ruled out cannot return without a later sighting.
Each cell requires at most two counterfactual visibility checks.

## Nesting and the horizon

$B_A B_B \varphi$ evaluates $\varphi$ in the final state of $f_B(f_A(h))$.
Both projections use the **same full horizon**. Extending the history can
revise earlier cells. Reuse cached perspectives only for queries on the same
history and horizon.

In the number example, A peeks at 1 and 9 and also sees the number whenever
it equals 3. B peeks at 3 and 7. Both agents see both peek flags. The actual
number is 2 through time 4, then 3 at time 5 and 4 from time 6 onward.

| Horizon | Perspective of the number at times 5 through the horizon |
| --- | --- |
| 7 | A sees or infers `3 ⊥ ⊥`. B under A has `2 2 ⊥`. |
| 8 | A has `3 ⊥ ⊥ ⊥`. B under A has `2 2 ⊥ ⊥`. |
| 9 | A has `3 4 4 4 4`. B under A has `2 2 4 4 4`. |

At 7, B sees an unknown in A's perspective. At 9, A can retrospectively
assign 4 to time 7. B's earlier memory of 2 still wins at times 5 and 6.

## Guarantees and boundaries

Under properties 1–4, $O_i(f_i(h))=O_i(h)$ pointwise. All sightings are
retained. If a new observation appeared, property 4 would give an individual
assignment making itself visible when added to the original observation.
The consistency test excludes that assignment. Since the sightings and tests
depend only on the observations, $f_i(f_i(h))=f_i(h)$ follows.

For a single projection of a growing input, hindsight can fill an earlier
unknown while preserving concrete cells. A nested projection can revise a
concrete cell when its parent revises the visibility conditions. Ordinary
ternary belief can disagree with quantification over complete alternatives
when another agent's visibility is private. This variant makes no general
equivalence or soundness claim for that comparison.

Equal final states and equal final perspective values alone do not justify
merging search nodes. For example, B may have peeked and returned while A
did not know a coin's value. A's first peek later distinguishes that history
from one in which B never peeked.

## Duplicate detection

Search compares the current world, the latest cells of all relevant
perspectives, and the evaluator's `duplicate_history_key`. The query cache
includes goals, preconditions and effects, even for actions currently
disabled. The key is local to a run. The same cost and reopening rules apply
as before. The extra information belongs to search and leaves the logical
value of a blind sighting at $\bot$.

### Current benchmark scope

For **Coin and Thief**, the revised evaluator uses one sighting bit for each
unknown variable in each nested belief. During a blind peek, $O_B(f_A)(v)$
already has value `HAVENT_SEEN` (observed unknown). Once B returns, the
current observation becomes `UNSEEN` (absent). Search retains the bit until
the value is resolved. No additional logical value or PDDL effect is needed.

The domain's Python observation class may declare `public_visibility_cues = True`
only when every visibility decision depends solely on agent identity, fixed
parameters and facts that **all agents always observe**. This is a sufficient
condition supplied by the domain author. The planner does not verify it.
Whether an agent controls a variable does not establish this condition.

| Domain | Visibility cues | Revised duplicate check |
| --- | --- | --- |
| Coin | Public peeking flags | Sighting bits |
| Thief | Public posture and agent identity | Sighting bits |
| Corridor and New Corridor | The source location affects its own visibility | Observation history |
| Grapevine | Private room channels determine message visibility | Observation history |

With public cues, later information cannot change who looked or rule out
a previously unseen value. On a global history, a variable in an individual
belief row is therefore either concrete throughout or unknown throughout.
This holds recursively for pure belief chains. When the first missing
observation is finally supplied, hindsight fills that earlier gap with one
value. The bit tells us whether the next agent had a sighting in that gap.
The latest concrete values already record the other memories.

Leave the declaration unset for value-triggered alarms, private cues or
uncertain cases. They retain the existing observation-order summary below.
The same fallback applies to custom `get1o`, restricted nesting and
beliefs applied to knowledge or seeing. Extending the bit method to these
cases is deferred. Neither strategy changes the observation function or
the evaluation of a fixed history.

### Original prefix evaluator

In Coin, $O_B(f_A)$ distinguishes
`UNSEEN` from an observed $\bot$ while B peeks. After B returns,
both paths have `UNSEEN` in the current observation and $\bot$ in
$f_B(f_A)$. The key records whether B has had a sighting in A's perspective.
It also retains the latest available parent value if the current parent
value is unknown. These are the facts the original retrieval can need
later. A concrete memory persists until a new sighting. A blind sighting
can draw on the preceding parent value, or the first later value if there
was none. Without a sighting, neither source supplies a belief.

### Why value-triggered alarms are outside the shortcut

A sighting bit alone fails when hindsight can stop
between two possible peeks. Suppose an alarm reveals 4 to A only when
armed. It is armed and silent at time 2. B peeks once, either at 1 or 3.
At time 4 both agents have returned and A still has no value. A peeks at 5.

| Time | 0 | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- | --- |
| Actual value | 4 | 4 | 2 | 4 | 4 | 4 |
| A's row at 5 | ⊥ | ⊥ | ⊥ | 4 | 4 | 4 |
| B under A, peek at 1 | ⊥ | ⊥ | ⊥ | ⊥ | ⊥ | ⊥ |
| B under A, peek at 3 | 4 | 4 | 4 | 4 | 4 | 4 |

The silent alarm blocks A's hindsight at time 2. In the last row B has no
alarm, so B's first sighting fills the earlier cells too. The two histories
must remain distinct at time 4.

### Why the observation order suffices

Treat each distinct observation state as one symbol. Let $L(w)$ list the
distinct symbols of a sequence $w$ in order of most recent occurrence, and
let $R(w)$ list them in order of first occurrence. For a position $t$, let

$$
T(w)_t = (L(w_{0:t}), R(w_{t:n})),
$$

where both intervals include $t$. The latest projection needs only $L(w)$.
For each variable, the first sighting in that list gives its memory and the
preceding symbols give exactly the intervening tests. At an earlier cell,
the second list similarly supplies the next sighting and the tests for
hindsight. A current sighting takes priority. Thus the whole projection is
a pointwise function of $T(w)$, including blind sightings.

For $d$ remaining beliefs, retain the last-occurrence lists of $w,T(w),\ldots,
T^{d-1}(w)$. The implementation encodes symbols by their ranks in the
preceding list. Equal lists give the same latest answer after any common
continuation, by induction on $d$.

* For one level, appending observations updates $L$ by moving each new
  symbol to the front.
* On extension, old positions in $T(w)$ keep their left list. Their right
  list appends only previously absent symbols in the order of the extension.
  This relabels equal old symbols identically. New positions have identical
  lists because the two old $L(w)$ lists agree. A pointwise relabelling,
  even one merging symbols, preserves equality of the summaries by removing
  repeats in each ordered list. Apply induction to the next projection.

Consecutive equal symbols may be collapsed because their two lists coincide.
When every symbol is distinct, the last-occurrence list already recovers
the sequence. A fully concrete final projection has no earlier cells open
to hindsight, so the algorithm can continue from the next belief level.
Pointwise observations between beliefs add no extra level.

This is a sufficient test, so it may keep some equivalent histories apart.
For finite state domains and fixed nesting depth there are finitely many
lists at each level. Building them can still cost quadratic time and space
per level in the number of observation changes. The argument assumes the
domain observes states and has no separate history-dependent action sensor.

## Using the Python evaluator

With `jp/` on the Python import path, use the same arguments as the existing
model and supply a domain observation function.

```python
from individual_belief import IndividualBeliefModel

model = IndividualBeliefModel([], entities, functions, schemas, types, external, nesting)
a = model.perspective("a", states)
b_under_a = model.perspective("b", a)
```

The model also accepts the existing `@jp` and `@ep` query interfaces. Give
each new history a fresh cache. A domain's `checkVisibility` must accept
partial states for candidate checks. A custom `get1o` must also work on
partial states and return literal observations. Ordinary comparisons involving
an unknown return ternary unknown, including inequality. The PDDL literal
`jp.none` explicitly tests for missing information.

For a relay such as Grapevine's `sharing_others_secret`, the provisional
successor contains an unassigned message. If an effect reads a pending JP
assignment, the evaluator reads the effects together on the pre-action
history. The completed announcement then enters the history normally.

The Python runners select `IndividualBeliefModel` by default for both search
and replay. With `--jp-model auto`, domains declaring `requires_legacy_jp`
use `EpistemicModel` instead. Both Gossip variants truncate histories in
their observation function and therefore need this exception. Explicit
`--jp-model revised` rejects them. Use `--jp-model legacy` to reproduce
prefix evaluation. The resolved model appears in the result as `jp_model`.
Library callers can pass either model as the `epistemic_model` of `Problem`.

## C++ implementation

`cpp/src/evaluator.cpp` constructs the same observation and perspective rows
as the revised Python evaluator. The two negative IDs in `jpm/task.hpp`
encode absence and observed unknown separately. The planner uses
`cpp/src/retrospective_key.cpp` to add the necessary history to the current
state key, including queries in grounded action preconditions and effects.
The native shortcut is restricted to the registered Coin and Thief visibility
models, pure belief chains and unmasked nesting. Every other literal model
uses the general profile. Custom observers that compute new values such as
Gossip use native legacy evaluation in automatic mode.

## Verification

Run `python -m unittest discover -s tests` from the repository root.
The test suite compares both sweeps with a direct implementation of the
definition on all 22,620 nonempty histories of length at most four for one
display. It has four modes (hidden, peek, alarm and unknown) and three
values (0, 1 and unknown). The tests check observation preservation,
idempotence, first-level growth and the newest state. This is bounded
evidence for the implementation. Each domain still has to satisfy the
observation assumptions.

The examples cover the private alarm, hindsight about a monitor, a Coin
detour and full perspective rows in Corridor and Grapevine. Run
`python tools/check_communication_privacy.py --individual-jp` for the full
communication replay suite. Omit the flag to compare the legacy evaluator.
