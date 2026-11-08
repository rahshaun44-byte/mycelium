#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════════
  QUANTUMFLEX EXPERIMENTAL OPTIMIZATION: GOLDEN RATIO QUARANTINED HYPOTHESES
═════════════════════════════════════════════════════════════════════════
CRITICAL INVARIANT:
The Golden Ratio (phi = (1 + sqrt(5)) / 2) is STRICTLY QUARANTINED as an
experimental optimization hypothesis. It has ZERO authority over truth evaluation
and is prohibited from participating in the core Equation of Truth y = f(x - h) + k.

Hypotheses tested here:
- H-PHI-1: Kiefer's Golden Section Search achieves optimal 1D unimodal parameter
           bracketing with minimal function evaluations compared to uniform grid.
- H-PHI-2: Low-discrepancy Weyl-sequences based on 1/phi provide lower clustering
           in quasi-random test scheduling than pseudorandom generators.
"""

import math
from typing import Callable, List, Tuple, Dict, Any

PHI = (1.0 + math.sqrt(5.0)) / 2.0
INV_PHI = 1.0 / PHI
INV_PHI2 = 1.0 / (PHI * PHI)


class GoldenSectionSearch:
    """
    Kiefer (1953) Golden-Section Search for 1D unimodal optimization.
    Quarantined strictly inside optimization routines; zero epistemic authority.
    """

    def __init__(self, tol: float = 1e-5, max_iter: int = 100):
        self.tol = tol
        self.max_iter = max_iter

    def minimize(
        self,
        func: Callable[[float], float],
        a: float,
        b: float
    ) -> Tuple[float, float, int]:
        """
        Finds local minimum of unimodal function f on interval [a, b].
        Returns (x_min, f_min, num_evaluations).
        """
        c = b - INV_PHI * (b - a)
        d = a + INV_PHI * (b - a)
        fc = func(c)
        fd = func(d)
        n_eval = 2

        for i in range(self.max_iter):
            if abs(b - a) < self.tol:
                break
            if fc < fd:
                b = d
                d = c
                fd = fc
                c = b - INV_PHI * (b - a)
                fc = func(c)
            else:
                a = c
                c = d
                fc = fd
                d = a + INV_PHI * (b - a)
                fd = func(d)
            n_eval += 1

        x_opt = (a + b) / 2.0
        return x_opt, func(x_opt), n_eval + 1


class QuasiRandomScheduler:
    """
    Additive recurrence mod 1 using fractional part of n/phi (Weyl sequence)
    for low-discrepancy test interval distribution.
    """

    def __init__(self, seed: float = 0.5):
        self.current = seed

    def next_sample(self) -> float:
        """Generates next sample in [0.0, 1.0)."""
        self.current = (self.current + INV_PHI) % 1.0
        return self.current

    def generate_sequence(self, count: int) -> List[float]:
        return [self.next_sample() for _ in range(count)]

