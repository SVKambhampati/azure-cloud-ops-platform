"""Grid-search the adaptive detectors on TUNING seeds only (0-19); detection_eval reports on 1000+.

Both adaptive detectors get the same search budget so the comparison is fair.

    PYTHONPATH=functions python -m benchmarks.tune_detector
"""
import itertools
import json
from multiprocessing import Pool

from cloudops.evaluate import evaluate
from cloudops.simulator import METRICS

TUNE_SEEDS = range(20)
GRIDS = {
    "SeasonalCUSUM": {"z_spike": [5, 6, 8], "cusum_k": [1.0, 1.5, 2.0], "cusum_h": [30, 50, 80]},
    "EWMAZScore": {"z": [3, 4, 5], "alpha": [0.005, 0.02, 0.05], "consecutive": [1, 2, 3]},
}


def trial(job):
    det, combo = job
    params = {m: combo for m in METRICS}
    return det, combo, evaluate(TUNE_SEEDS, [det], {det: params})[det]


if __name__ == "__main__":
    jobs = [(d, dict(zip(g, v))) for d, g in GRIDS.items() for v in itertools.product(*g.values())]
    with Pool() as pool:
        results = pool.map(trial, jobs)
    for det in GRIDS:
        # Best F1; ties broken by faster mean detection.
        rows = sorted((r for r in results if r[0] == det), key=lambda r: (-r[2]["f1"], r[2]["mttd_s"] or 1e9))
        for _, combo, r in rows[:3]:
            print(det, combo, {k: r[k] for k in ("f1", "precision", "recall", "mttd_s")})
        print("best", det, json.dumps(rows[0][1]))
