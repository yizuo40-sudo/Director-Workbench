"""Frame-accurate MiniMax H3 shot planning helpers."""

from __future__ import annotations

import math


def nearest_h3_frame_count(seconds: float, fps: int = 24) -> int:
    """Return the nearest valid H3 video length (17n + 5 frames)."""
    target = max(5, int(round(float(seconds) * fps)))
    n = max(0, int(round((target - 5) / 17)))
    return 17 * n + 5


def plan_h3_shot_frames(durations: list[int], fps: int = 24,
                        min_seconds: int = 3, max_seconds: int = 8) -> list[int]:
    """Keep each shot on H3's frame lattice while matching the sequence runtime.

    Every segment length is 17n+5 frames. The sum therefore has a fixed residue
    for a given shot count. Choose the nearest feasible total to the requested
    runtime, then distribute frame-lattice increments to minimize per-shot drift.
    """
    if not durations:
        return []
    if any(not min_seconds <= int(value) <= max_seconds for value in durations):
        raise ValueError(f"每段时长需在 {min_seconds}–{max_seconds} 秒之间。")

    low_n = max(0, math.ceil((min_seconds * fps - 5) / 17))
    high_n = max(low_n, math.floor((max_seconds * fps - 5) / 17))
    targets = [(int(value) * fps - 5) / 17 for value in durations]
    choices = [min(high_n, max(low_n, int(round(value)))) for value in targets]

    requested_total = int(round(sum(durations) * fps))
    target_n_sum = int(round((requested_total - 5 * len(durations)) / 17))
    target_n_sum = min(high_n * len(durations), max(low_n * len(durations), target_n_sum))

    while sum(choices) < target_n_sum:
        eligible = [i for i, value in enumerate(choices) if value < high_n]
        if not eligible:
            break
        index = min(eligible, key=lambda i: 2 * (choices[i] - targets[i]) + 1)
        choices[index] += 1
    while sum(choices) > target_n_sum:
        eligible = [i for i, value in enumerate(choices) if value > low_n]
        if not eligible:
            break
        index = min(eligible, key=lambda i: -2 * (choices[i] - targets[i]) + 1)
        choices[index] -= 1

    return [17 * value + 5 for value in choices]
