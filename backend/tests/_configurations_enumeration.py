"""Every way a small plant with configurations can run, tried one by one: the reference for the solve (not collected: leading underscore).

Written from the statement of the feature, not from the equations of the module. A state is the configuration the plant is in, ``off``, or a transition
under way; the walk moves hour by hour along the stated transitions. For each path the dispatch is a small linear program of its own.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.optimize import linprog

OFF = "off"


@dataclass
class Case:
    """One plant, one load served by it or by a backstop of the price ``backstop`` (currency/MWh)."""

    modes: dict[str, dict[str, Any]]
    moves: dict[tuple[str, str], dict[str, float]]
    load: list[float]
    gas: float
    backstop: float
    start: str | None = None
    vom: float = 0.0
    #: Upward reserve the plant must hold (MW), and what a missing MW costs.
    reserve: float = 0.0
    short: float = 0.0
    paths: int = field(default=0)


def _paths(case: Case) -> list[list[tuple[str, tuple[str, str] | None]]]:
    """All paths: per hour ``(state, transition that begins in it)``; the state of a transition under way is ``"a>b"``."""
    out: list[list[tuple[str, tuple[str, str] | None]]] = []
    size = len(case.load)

    def stay(mode: str) -> int:
        return max(int(case.modes[mode].get("up", 0)), 1) if mode != OFF else 1

    def away(mode: str) -> int:
        return max(int(case.modes[mode].get("down", 0)), 1) if mode != OFF else 1

    def walk(t: int, path: list, where: str, since: int, left: dict[str, int], busy: tuple[tuple[str, str], int] | None) -> None:
        if t == size:
            out.append(list(path))
            return
        if busy is not None:
            move, until = busy
            if t < until:
                walk(t + 1, [*path, (f"{move[0]}>{move[1]}", None)], where, since, left, busy)
                return
            if t - left.get(move[1], -10**6) < away(move[1]):
                return
            walk(t + 1, [*path, (move[1], None)], move[1], t, left, None)
            return
        walk(t + 1, [*path, (where, None)], where, since, left, None)
        if t - since < stay(where):
            return
        for move, given in case.moves.items():
            if move[0] != where:
                continue
            gone = {**left, where: t}
            hours = int(math.ceil(given.get("hours", 0)))
            if hours:
                walk(t + 1, [*path, (f"{move[0]}>{move[1]}", move)], where, since, gone, (move, t + hours))
            elif t - gone.get(move[1], -10**6) >= away(move[1]):
                walk(t + 1, [*path, (move[1], move)], move[1], t, gone, None)

    for first in [case.start] if case.start else [OFF, *case.modes]:
        walk(0, [], first, -(10**6), {}, None)
    return out


def _line(mode: dict[str, Any]) -> tuple[float, float]:
    low, high = mode["min"], mode["max"]
    if "eta_min" not in mode:
        return 0.0, 1.0 / mode["eta"]
    slope = (high / mode["eta"] - low / mode["eta_min"]) / (high - low)
    return high / mode["eta"] - slope * high, slope


def _output_in(case: Case, move: tuple[str, str]) -> float:
    given = case.moves[move]
    if "output" in given:
        return given["output"]
    return 0.0 if OFF in move else min(case.modes[x]["min"] for x in move)


def _cost(case: Case, path: list[tuple[str, tuple[str, str] | None]]) -> tuple[float, np.ndarray] | None:
    size = len(path)
    low, high, price, fixed, held = np.zeros(size), np.zeros(size), np.zeros(size), 0.0, np.zeros(size)
    for t, (state, begins) in enumerate(path):
        if begins:
            given = case.moves[begins]
            fixed += given.get("cost", 0.0) + given.get("fuel", 0.0) * case.gas          # the whole fuel, also of one cut by the end: see the tests
        if state in case.modes:
            mode = case.modes[state]
            none, slope = _line(mode)
            low[t], high[t], held[t] = mode["min"], mode["max"], mode["max"]
            price[t] = slope * case.gas + mode.get("vom", case.vom)
            fixed += none * case.gas
        elif state != OFF:
            move = tuple(state.split(">"))
            of = case.modes[move[0] if move[0] != OFF else move[1]]
            none, slope = _line(of)
            q = _output_in(case, move)  # type: ignore[arg-type]
            low[t] = high[t] = q
            per = (none + slope * of["min"]) / of["min"] if of["min"] else slope
            price[t] = per * case.gas + of.get("vom", case.vom)
    # output g, reserve r, shortfall s
    A, b = [], []
    for t in range(size):
        A.append(np.concatenate([np.eye(size)[t], np.eye(size)[t]]))
        b.append(held[t] if held[t] else high[t])
    for t in range(1, size):
        now, before = path[t][0], path[t - 1][0]
        begins = path[t][1]
        ended = tuple(before.split(">")) if ">" in before and now != before else None
        free = any(m is not None and OFF in m for m in (begins, ended))
        source = now if now in case.modes else now.split(">")[0] if ">" in now else None
        if source is None or source == OFF or "ramp" not in case.modes[source]:
            continue
        ramp = case.modes[source]["ramp"]
        start = any(m is not None and m[0] == OFF for m in (begins, ended))
        stop = any(m is not None and m[1] == OFF for m in (begins, ended))
        step = np.eye(size)[t] - np.eye(size)[t - 1]
        if not (free and start):
            A.append(np.concatenate([step, np.zeros(size)]))
            b.append(ramp)
        if not (free and stop):
            A.append(np.concatenate([-step, np.zeros(size)]))
            b.append(ramp)
    load = np.array(case.load)
    cost = np.concatenate([price - case.backstop, np.full(size, -case.short)])
    bounds = [(lo, min(hi, L)) for lo, hi, L in zip(low, high, load)] + [(0, min(case.reserve, h)) for h in held]
    if any(lo > hi + 1e-9 for lo, hi in bounds):
        return None
    found = linprog(cost, A_ub=np.array(A), b_ub=np.array(b), bounds=bounds, method="highs")
    if not found.success:
        return None
    return found.fun + fixed + case.backstop * load.sum() + case.short * case.reserve * size, found.x[:size]


def best(case: Case) -> tuple[float, list[str], np.ndarray]:
    """``(lowest cost, the path that has it, its output)``."""
    paths = _paths(case)
    case.paths = len(paths)
    found = [(got[0], [s for s, _ in p], got[1]) for p in paths if (got := _cost(case, p)) is not None]
    return min(found, key=lambda x: x[0])
