"""Nelson run rules over a monitoring sequence, judged exactly.

The eight Nelson rules are the standard special-cause tests for
a Shewhart chart: a point beyond three sigma, a run on one side
of the centre line, a trend, alternation, and the zone tests
(two of three in zone A, four of five in zone B or beyond,
fifteen in zone C, eight beyond zone C on both sides). Zone
membership is decided by comparing the subgroup mean -- an exact
fraction, sum over count -- against centre plus or minus whole
multiples of the frozen sigma of the mean, so a point sitting
exactly on a zone boundary is classified the same way every
time: boundaries belong to the inner zone, and a point exactly
on the centre line breaks a run.

Only the newest point is judged; earlier points were judged
when they arrived. Each firing rule is returned once with its
side, so the caller can store one signal row per rule.
"""

from __future__ import annotations

from fractions import Fraction

RULES = (
    "rule1_beyond_3sigma",
    "rule2_run_9",
    "rule3_trend_6",
    "rule4_alternating_14",
    "rule5_two_of_three_zone_a",
    "rule6_four_of_five_zone_b",
    "rule7_fifteen_zone_c",
    "rule8_eight_beyond_zone_c",
)


def _side(deviation: Fraction) -> str:
    if deviation > 0:
        return "upper"
    if deviation < 0:
        return "lower"
    return ""


def _zone(deviation: Fraction, sigma_mean: int) -> int:
    """Zone of a deviation: 0 in C, 1 in B, 2 in A, 3 beyond limits."""
    magnitude = abs(deviation)
    if magnitude > 3 * sigma_mean:
        return 3
    if magnitude > 2 * sigma_mean:
        return 2
    if magnitude > sigma_mean:
        return 1
    return 0


def evaluate_rules(
    means: list[Fraction], center_milli: int, sigma_mean_milli: int
) -> list[tuple[str, str]]:
    """Rules fired by the last mean in ``means`` (oldest first)."""
    if not means or sigma_mean_milli <= 0:
        return []
    deviations = [mean - center_milli for mean in means]
    zones = [_zone(deviation, sigma_mean_milli) for deviation in deviations]
    sides = [_side(deviation) for deviation in deviations]
    fired: list[tuple[str, str]] = []

    if zones[-1] == 3:
        fired.append(("rule1_beyond_3sigma", sides[-1]))

    if len(deviations) >= 9:
        window = sides[-9:]
        if window[0] and all(side == window[0] for side in window):
            fired.append(("rule2_run_9", window[0]))

    if len(means) >= 6:
        trend = means[-6:]
        steps = [trend[i + 1] - trend[i] for i in range(5)]
        if all(step > 0 for step in steps):
            fired.append(("rule3_trend_6", "upper"))
        elif all(step < 0 for step in steps):
            fired.append(("rule3_trend_6", "lower"))

    if len(means) >= 14:
        alternating = means[-14:]
        steps = [alternating[i + 1] - alternating[i] for i in range(13)]
        if all(step != 0 for step in steps) and all(
            (steps[i] > 0) != (steps[i + 1] > 0) for i in range(12)
        ):
            fired.append(("rule4_alternating_14", ""))

    if len(deviations) >= 3:
        for side in ("upper", "lower"):
            hits = sum(
                1
                for zone, point_side in zip(zones[-3:], sides[-3:], strict=True)
                if zone >= 2 and point_side == side
            )
            if hits >= 2 and sides[-1] == side and zones[-1] >= 2:
                fired.append(("rule5_two_of_three_zone_a", side))

    if len(deviations) >= 5:
        for side in ("upper", "lower"):
            hits = sum(
                1
                for zone, point_side in zip(zones[-5:], sides[-5:], strict=True)
                if zone >= 1 and point_side == side
            )
            if hits >= 4 and sides[-1] == side and zones[-1] >= 1:
                fired.append(("rule6_four_of_five_zone_b", side))

    if len(deviations) >= 15 and all(zone == 0 for zone in zones[-15:]):
        fired.append(("rule7_fifteen_zone_c", ""))

    if len(deviations) >= 8:
        window_zones = zones[-8:]
        window_sides = sides[-8:]
        if all(zone >= 1 for zone in window_zones) and set(window_sides) == {
            "upper",
            "lower",
        }:
            fired.append(("rule8_eight_beyond_zone_c", ""))

    return fired


def p_chart_signals(
    points: list[tuple[int, int]], baseline_defects: int, baseline_inspected: int
) -> list[tuple[str, str]]:
    """Signals for the newest p-chart point, judged exactly.

    ``points`` are ``(defects, inspected)`` monitoring subgroups,
    oldest first. The centre line is the exact baseline fraction;
    the three-sigma test compares squares, so no float decides
    whether a point is beyond its (sample-size dependent) limit.
    A run of nine on one side of the centre line is the second
    test; zone rules need a constant sigma and do not apply.
    """
    if not points or baseline_inspected <= 0:
        return []
    center = Fraction(baseline_defects, baseline_inspected)
    fired: list[tuple[str, str]] = []
    defects, inspected = points[-1]
    proportion = Fraction(defects, inspected)
    deviation = proportion - center
    variance = center * (1 - center) / inspected
    if deviation != 0 and deviation * deviation > 9 * variance:
        fired.append(("rule1_beyond_3sigma", _side(deviation)))
    if len(points) >= 9:
        sides = [_side(Fraction(d, n) - center) for d, n in points[-9:]]
        if sides[0] and all(side == sides[0] for side in sides):
            fired.append(("rule2_run_9", sides[0]))
    return fired
