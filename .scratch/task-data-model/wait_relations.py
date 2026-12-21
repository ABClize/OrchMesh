"""Offline check of wait_for_tasks admission. Run with Python 3.12, no database.

A root owns the top-level branches in each fixture. It always settles last
and is omitted. Visible target sets exclude self and ancestors per tool guidance.
Input consists only of live tasks and current unresolved task waits. Treat
external inputs as available eventually, with no future pauses or forced stops.
A valid pre-change state has at least one legal order of settlement.
"""

from collections import Counter
from graphlib import CycleError, TopologicalSorter
from itertools import combinations, permutations, product
from typing import NamedTuple


class Wait(NamedTuple):
    mode: str
    targets: frozenset[str]

    def ready(self, done: set[str]) -> bool:
        if self.mode == "any":
            return not self.targets.isdisjoint(done)
        return self.targets <= done


def before_caller(waits: dict[str, list[Wait]], caller: str) -> set[str]:
    """Which tasks can settle while the caller is held back?"""
    done: set[str] = set()
    while True:
        ready = {
            task
            for task, calls in waits.items()
            if task != caller and task not in done and all(w.ready(done) for w in calls)
        }
        if not ready:
            return done
        done.update(ready)


def conservative(waits: dict[str, list[Wait]]) -> bool:
    """Reproduce flattening of active dependencies in platform/pauses.py."""
    graph = {t: {d for w in calls for d in w.targets} for t, calls in waits.items()}
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        return False
    return True


def valid_order(waits, order):
    """Independent reference, compare positions in a proposed settlement order."""
    position = {t: i for i, t in enumerate(order)}
    for t, calls in waits.items():
        for mode, targets in calls:
            when = min if mode == "any" else max
            if when(position[d] for d in targets) >= position[t]:
                return False
    return True


def options(parent, caller):
    allowed = set(parent)
    t = caller
    while t:
        allowed.remove(t)
        t = parent[t]
    for size in range(1, len(allowed) + 1):
        for targets in combinations(sorted(allowed), size):
            yield Wait("all", frozenset(targets))
            if size > 1:  # same predicate for either mode on a singleton
                yield Wait("any", frozenset(targets))


def check(parent):
    """One existing wait per peer at most. Up to two new calls from one task."""
    stats = Counter()
    choices = {t: list(options(parent, t)) for t in parent}
    joins = {
        t: [Wait("all", frozenset([c])) for c, p in parent.items() if t == p]
        for t in parent
    }
    orders = [p for p in permutations(parent) if valid_order(joins, p)]
    for actor in parent:
        peers = [p for p in parent if p != actor]
        for prior in product(*([None, *choices[t]] for t in peers)):
            waits = {t: calls.copy() for t, calls in joins.items()}
            for peer, call in zip(peers, prior, strict=True):
                if call:
                    waits[peer].append(call)
            legal = [p for p in orders if valid_order(waits, p)]
            if not legal:
                continue
            stats["valid_bases"] += 1
            current = conservative(waits)
            possible = before_caller(waits, actor)
            assert waits[actor] == joins[actor]
            assert all(j.ready(possible) for j in joins[actor])
            # Compare each (call_id, mode, targets) independently. The actor
            # is the only source of new edges. Every admissible call can be
            # satisfied by the same prefix before that actor settles.
            for count in (1, 2):
                for calls in combinations(choices[actor], count):
                    proposed = {**waits, actor: [*joins[actor], *calls]}
                    expected = any(valid_order(proposed, p) for p in legal)
                    accepted = all(w.ready(possible) for w in calls)
                    assert accepted == expected, (parent, waits, actor, calls)
                    stats["checked"] += 1
                    if current:
                        stats["from_dag"] += 1
                        flat = conservative(proposed)
                        assert not flat or expected
                        if expected:
                            stats["possible_from_dag"] += 1
                            stats["false_rejections"] += not flat
    return stats


if __name__ == "__main__":
    total = Counter()
    for tree in (
        {"A": "", "B": "", "C": "", "D": ""},
        {"A": "", "B": "", "C": "A", "D": "B"},
        {"A": "", "B": "", "C": "A", "D": "C"},
    ):
        result = check(tree)
        print(tree, dict(result))
        total.update(result)
    print("Total", dict(total))
