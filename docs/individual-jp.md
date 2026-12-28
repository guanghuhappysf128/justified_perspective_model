# Individual justified perspectives in Python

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
from one in which B never peeked. Search pruning is a separate question.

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

The search runner still selects `EpistemicModel`, the original prefix-based
implementation. To replay a fixed plan with the revised evaluator, pass the
new model as the `epistemic_model` argument of `Problem`.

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
