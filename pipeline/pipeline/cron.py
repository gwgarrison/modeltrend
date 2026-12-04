"""Scheduled job: bring every model up to date in the store, within a time budget.

    uv run python -m pipeline.cron --store b2               # GitHub Actions
    uv run python -m pipeline.cron --out ./out --budget 10  # same thing against a local folder

For each model it processes the newest available cycle plus any recent cycle the manifest
lists as incomplete (resume). Work stops before starting a new forecast step once the
budget is spent; the next run picks up where this one stopped.

Exit codes: 0 ok; 1 a model failed; 2 data is stale (newest run older than the threshold).
GitHub emails the repo owner when a scheduled run fails, which is the stale-data alert.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

import pandas as pd

from . import writer
from .run import process_run
from .sources import MAX_FHR, MODELS, ModelSpec, latest_run
from .store import S3Store, Store, open_store

log = logging.getLogger("pipeline.cron")

ORDER = ("hrrr", "gfs", "ecmwf")                      # HRRR first: shortest, most time-sensitive
RESUME_WINDOW = pd.Timedelta(hours=24)
STALE_AFTER = {"gfs": pd.Timedelta(hours=12), "hrrr": pd.Timedelta(hours=12),
               "ecmwf": pd.Timedelta(hours=18)}


def _ts(run: str) -> pd.Timestamp:
    return pd.Timestamp(pd.to_datetime(run, format="%Y%m%d%H"))


def cycles_to_process(spec: ModelSpec, runs: list[dict], newest: pd.Timestamp | None,
                      now: pd.Timestamp) -> list[pd.Timestamp]:
    """Oldest first: incomplete recent runs (resume), then the newest cycle if not complete."""
    complete = {r["run"] for r in runs if r["complete"]}
    out = {_ts(r["run"]) for r in runs
           if not r["complete"] and now - _ts(r["run"]) <= RESUME_WINDOW}
    if newest is not None and f"{newest:%Y%m%d%H}" not in complete:
        out.add(newest)
    return sorted(out)


def stale_models(manifest: dict, now: pd.Timestamp, models=ORDER) -> list[str]:
    stale = []
    for model in models:
        limit = STALE_AFTER[model]
        runs = manifest["models"].get(model, {}).get("runs", [])
        if not runs or now - _ts(runs[0]["run"]) > limit:
            stale.append(model)
    return stale


def run_all(store: Store, budget_s: float, models=ORDER, now: pd.Timestamp | None = None,
            newest_fn=latest_run, process_fn=process_run) -> int:
    t0 = time.monotonic()
    deadline = t0 + budget_s
    failed = []
    for name in models:
        spec = MODELS[name]
        if time.monotonic() > deadline:
            log.info("budget spent; skipping %s", name)
            continue
        now_ = now or pd.Timestamp.now("UTC").tz_localize(None)
        try:
            runs = writer.load_manifest(store)["models"].get(name, {}).get("runs", [])
            try:
                newest = newest_fn(spec)
            except RuntimeError as e:  # nothing found upstream in the lookback window
                log.warning("%s: %s", name, e)
                newest = None
            todo = cycles_to_process(spec, runs, newest, now_)
            log.info("%s: newest upstream %s; to process %s", name,
                     None if newest is None else f"{newest:%Y%m%d%H}", [f"{c:%Y%m%d%H}" for c in todo])
            for init in todo:
                if time.monotonic() > deadline:
                    break
                process_fn(spec, init, store, MAX_FHR, deadline=deadline)
        except Exception:
            log.exception("%s failed", name)
            failed.append(name)

    stale = stale_models(writer.load_manifest(store), now or pd.Timestamp.now("UTC").tz_localize(None), models)
    stats = f" bucket requests {store.stats}" if isinstance(store, S3Store) else ""
    log.info("done in %.0f s%s", time.monotonic() - t0, stats)
    if failed:
        log.error("failed: %s", failed)
        return 1
    if stale:
        log.error("STALE data for %s (newest run older than %s)", stale, {m: str(STALE_AFTER[m]) for m in stale})
        return 2
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", default="local", choices=["local", "b2"])
    p.add_argument("--out", default="./out", help="local output folder (with --store local)")
    p.add_argument("--budget", type=float, default=40, help="minutes of work before stopping")
    p.add_argument("--models", default=",".join(ORDER))
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("herbie", "urllib3", "cfgrib", "botocore", "boto3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    store = open_store(a.store, a.out)
    before = writer.load_manifest(store).get("generated_at")
    rc = run_all(store, a.budget * 60, models=tuple(a.models.split(",")))
    published = writer.load_manifest(store).get("generated_at") != before
    if os.environ.get("GITHUB_OUTPUT"):  # lets the workflow verify only when something changed
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"published={'true' if published else 'false'}\n")
    sys.exit(rc)


if __name__ == "__main__":
    main()
