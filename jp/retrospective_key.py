"""Finite observation summaries for duplicate detection under individual JP.

See docs/individual-jp.md for the continuation argument. No action names,
timestamps, or fixed history window enter the key.
"""

from itertools import groupby

from util import make_hashable, special_value, str_replace_last


def public_sighting_key(perspectives):
    """Record blind sightings that can be resolved by a future first observation.

    With public visibility cues a variable in a pure belief row is either
    unknown throughout or concrete throughout. A concrete row already implies
    a sighting. For an unknown row we need to distinguish 'never' from 'blind'.
    """
    seen = set()
    for key, row in perspectives.items():
        operators = key.split()[::2]
        if len(operators) < 2 or operators[-1] != "f":
            continue
        if "o" in operators:
            # Knowledge/seeing can insert missing values into a belief input.
            return retrospective_history_key(perspectives)
        observations = perspectives[str_replace_last(key, "f ", "o ")]
        for v, value in row[-1].items():
            if value is special_value.HAVENT_SEEN and any(
                    o[v] is not special_value.UNSEEN for o in reversed(observations)):
                seen.add((key, v))
    return frozenset(seen)


def _orders(symbols):
    """At each position, order distinct symbols by their last occurrence so far."""
    recent = {}
    result = []
    for symbol in symbols:
        recent.pop(symbol, None)
        recent[symbol] = None
        result.append(tuple(recent))
    return result


def observation_profile(observations, depth):
    """Summarise a word of observations for up to depth nested projections.

    A final cell needs only the last-occurrence order. To evaluate a whole
    intermediate row, a cell also needs the first-occurrence order from that
    point onward. Turn those two orders into the input symbols of the next
    level. Use local integer ranks to avoid recursively copying nested tuples.
    """
    symbols = [s for s, _ in groupby(map(make_hashable, observations))]
    layers = []
    for level in range(depth):
        # The alphabet in most-recent-first order is itself the final summary.
        alphabet = tuple(dict.fromkeys(reversed(symbols)))
        layers.append(alphabet)
        if level + 1 == depth or len(alphabet) == len(symbols):
            # Without repeats the alphabet already recovers the entire word.
            break
        rank = {s: i for i, s in enumerate(alphabet)}
        indices = [rank[s] for s in symbols]
        past = _orders(indices)
        future = _orders(reversed(indices))
        symbols = list(zip(past, reversed(future)))
    return tuple(layers)


def retrospective_history_key(perspectives):
    """Extra information needed alongside the latest world and perspective cells.

    Cache keys consist of pairs like 'f [a] o [b] f [c] '. Pointwise
    observations do not add a hindsight level. Share each observation profile
    across all queries below it, keeping the greatest required depth.
    """
    required = {}
    for key in perspectives:
        steps = key.split()
        remaining = steps[::2].count("f")
        for i in range(0, len(steps), 2):
            if remaining < 2:
                break
            if steps[i] != "f":
                continue
            prefix = " ".join(steps[:i + 2]) + " "
            observation = " ".join(steps[:i] + ["o", steps[i + 1]]) + " "
            if observation not in perspectives:
                # The nesting base masks this entire branch at all horizons.
                break
            if special_value.HAVENT_SEEN in perspectives[prefix][-1].values():
                required[observation] = max(remaining, required.get(observation, 0))
                break
            # With concrete final memory for every variable, no old gap
            # remains open. This projection can only append new cells.
            remaining -= 1
    return frozenset((key, depth, observation_profile(perspectives[key], depth))
                     for key, depth in required.items())


def prefix_history_key(perspectives):
    """Retain latent retrieval information for the original prefix evaluator.

    An unknown nested belief can mean no sighting, or a sighting whose value
    the parent could not supply. Only the latter can use a later parent value.
    A new blind sighting can also retrieve the last concrete parent value.
    """
    latent = set()
    for key, row in perspectives.items():
        steps = key.split()
        if len(steps) < 4 or steps[-2] != "f":
            continue
        parent = " ".join(steps[:-2]) + " "
        observation = parent + "o " + steps[-1] + " "
        if observation not in perspectives:
            continue  # masked by the nesting base
        inputs = perspectives[parent]
        observed = perspectives[observation]
        for v, value in row[-1].items():
            if inputs[-1][v] is not special_value.HAVENT_SEEN:
                continue  # the latest parent value is already in the key
            seen = value is not special_value.HAVENT_SEEN or any(
                o[v] is not special_value.UNSEEN for o in reversed(observed))
            previous = next((s[v] for s in reversed(inputs)
                             if s[v] is not special_value.HAVENT_SEEN), special_value.HAVENT_SEEN)
            if seen or previous is not special_value.HAVENT_SEEN:
                latent.add((key, v, seen, make_hashable(previous)))
    return frozenset(latent)
