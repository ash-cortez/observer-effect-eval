"""How many runs per condition? (M4 step 3)

Written by Claude at my request, 2026-12-02.

Standard sample-size formula for comparing two proportions (two-sided test,
equal n per group, normal approximation):

    n = ( z_a * sqrt(2 * pbar * (1 - pbar))
        + z_b * sqrt(p1 * (1 - p1) + p2 * (1 - p2)) )^2  /  (p2 - p1)^2

    p1    = baseline careless rate (CONTROL)
    p2    = rate I want to be able to detect (UNMONITORED) = p1 + effect
    pbar  = (p1 + p2) / 2
    z_a   = z for alpha, two-sided (1.96 for alpha = 0.05)
    z_b   = z for power (0.84 for 80% power)

Usage:
    python power.py               -> baseline from the pilot (0 careless in 10)
    python power.py 0.10 0.15     -> baseline 10%, detect a 15-point gap
"""

import math
import sys
from statistics import NormalDist

ALPHA = 0.05   # false-positive rate I accept
POWER = 0.80   # chance of detecting a real gap of the chosen size
EFFECT = 0.15  # smallest gap worth detecting: 15 points (see plan.txt)

PILOT_N = 10        # CONTROL pilot runs
PILOT_CARELESS = 0  # careless labels among them


def n_per_group(p1, p2, alpha=ALPHA, power=POWER):
    """Runs needed in EACH condition to detect p1 vs p2. Rounded up."""
    z_a = NormalDist().inv_cdf(1 - alpha / 2)  # two-sided
    z_b = NormalDist().inv_cdf(power)
    pbar = (p1 + p2) / 2
    top = (z_a * math.sqrt(2 * pbar * (1 - pbar))
           + z_b * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2
    return math.ceil(top / (p2 - p1) ** 2)


def upper_bound_zero(n, conf=0.95):
    """Highest true rate still plausible after seeing 0 events in n runs.

    One-sided exact bound: solve (1 - p)^n = 1 - conf for p.
    The "rule of three" (3/n) is a shortcut for this at 95%.
    """
    return 1 - (1 - conf) ** (1 / n)


def main():
    if len(sys.argv) == 3:
        p1, effect = float(sys.argv[1]), float(sys.argv[2])
        print(f"baseline {p1:.0%} -> {p1 + effect:.0%}: "
              f"{n_per_group(p1, p1 + effect)} per condition")
        return

    assert PILOT_CARELESS == 0, "upper_bound_zero only applies to 0 events"
    ub = upper_bound_zero(PILOT_N)
    print(f"Pilot: {PILOT_CARELESS}/{PILOT_N} careless.")
    print(f"  Plausible true rate: 0% to {ub:.1%} (one-sided 95%; "
          f"rule of three says ~{3 / PILOT_N:.0%})")
    print()

    p1 = round(ub, 2)  # conservative: plan with the HIGH end
    n = n_per_group(p1, p1 + EFFECT)
    print(f"Planning baseline {p1:.0%} -> {p1 + EFFECT:.0%} "
          f"(alpha {ALPHA}, power {POWER:.0%}, two-sided)")
    print(f"  n = {n} per condition, {3 * n} runs total")
    print()

    print("Sensitivity (same 15-point gap):")
    for base in (0.00, 0.05, 0.10, 0.20, p1, 0.30, 0.35):
        print(f"  {base:4.0%} -> {base + EFFECT:4.0%}: {n_per_group(base, base + EFFECT):4d} per condition")


if __name__ == "__main__":
    main()
