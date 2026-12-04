"""Pipeline CLI: one model, one or more runs -> spec-format grids + manifest.

    uv run python -m pipeline.run --model gfs --run latest --out ./out [--max-fhr 12]
    uv run python -m pipeline.run --model hrrr --backfill 6 --out ./out
    uv run python -m pipeline.run --model ecmwf --run 2026120112 --out ./out
    uv run python -m pipeline.run --model gfs --store b2      # bucket from B2_* env vars
"""

from __future__ import annotations

import argparse
import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import deaccum, writer
from .store import LocalStore, Store, open_store
from .decode import StepMessages, to_spec_units
from .regrid import SPEC_GRIDS, make_regridder
from .sources import FIELD_META, MAX_FHR, MODELS, ModelSpec, fetch_step, latest_run

log = logging.getLogger("pipeline")

PREFETCH = 8          # steps downloaded ahead of the one being processed
PUBLISH_EVERY = 12    # publish a partial manifest entry every N steps ("arriving…")


@dataclass
class State:
    """What de-accumulation needs from the previous step (all on the spec grid)."""
    fhr: int
    tp: np.ndarray                 # running total precip, mm
    sf: np.ndarray | None = None   # ECMWF running snowfall SWE, mm
    cs: np.ndarray | None = None   # GFS: CSNOW bucket average; HRRR: instant CSNOW
    cs_bucket: int | None = None   # GFS: bucket start hour of `cs`
    acc: dict[str, np.ndarray] | None = None  # spec accum fields (apcp, snow10): totals since init


ACCUM = tuple(f for f, meta in FIELD_META.items() if meta["kind"] == "accum")


class Deriver:
    """Turns one step's decoded messages into spec fields, carrying de-accumulation state.

    Model running totals are de-accumulated into step-to-step periods (clamped >= 0),
    which are then summed in float64 into the spec's accum fields (spec §5), so the
    stored totals never decrease.
    """

    def __init__(self, spec: ModelSpec):
        self.spec = spec
        self.regrid = None

    def grid(self, msg) -> np.ndarray:
        if self.regrid is None:
            self.regrid = make_regridder(msg.grid, self.spec.name)
        return self.regrid(to_spec_units(msg)).astype(np.float64)

    def __call__(self, sm: StepMessages, prev: State | None) -> tuple[dict[str, np.ndarray], State]:
        m, t = self.spec.name, sm.fhr
        out: dict[str, np.ndarray] = {
            "t2m": self.grid(sm.instant("2t", 2)),
            "z500": self.grid(sm.instant("gh", 500)),
        }
        if m in ("gfs", "hrrr"):
            out["refc"] = self.grid(sm.instant("refc"))
            out["gust"] = self.grid(sm.instant("gust"))

        # GFS has no APCP at f000; HRRR/ECMWF publish a 0-0 total. Either way it's zero.
        tp = self.grid(sm.running_total("tp")) if (t > 0 or m != "gfs") else np.zeros(out["t2m"].shape)
        state = State(fhr=t, tp=tp)
        what = f"{m} f{t:03d}"
        period: dict[str, np.ndarray] = {}
        if prev is not None:
            period["apcp"] = deaccum.period_from_running(tp, prev.tp, f"{what} apcp")

        if m == "gfs":
            if t > 0:
                avg = sm.bucket_average("csnow")
                state.cs, state.cs_bucket = self.grid(avg), avg.start
            if prev is not None:
                frac = deaccum.csnow_period_fraction(state.cs, state.cs_bucket, t,
                                                     prev.cs, prev.cs_bucket, prev.fhr)
                period["snow10"] = deaccum.snow10_from_precip(period["apcp"], frac)
        elif m == "hrrr":
            state.cs = self.grid(sm.instant("csnow"))
            if prev is not None:
                frac = deaccum.endpoint_snow_fraction(prev.cs, state.cs)
                period["snow10"] = deaccum.snow10_from_precip(period["apcp"], frac)
        elif m == "ecmwf":
            state.sf = self.grid(sm.running_total("sf"))
            if prev is not None:
                period["snow10"] = deaccum.snow10_from_swe_mm(state.sf, prev.sf, f"{what} snow10")

        if prev is None:
            state.acc = {f: np.zeros(tp.shape) for f in ACCUM}  # spec §5: acc[steps[0]] = 0, no file
        else:
            state.acc = {f: prev.acc[f] + period[f] for f in ACCUM}
            out.update(state.acc)

        assert set(out) == set(self.spec.fields) - ({"apcp", "snow10"} if prev is None else set()), out.keys()
        return out, state


def _entry(run: str, steps: list[int], expected: list[int]) -> writer.RunEntry:
    return writer.RunEntry(run=run, complete=steps == expected, steps=steps)


def _files_present(out: Store, spec: ModelSpec, run: str, steps: list[int]) -> bool:
    """Local folders only: a bucket trusts its manifest (grids are always uploaded before the
    manifest that lists them) because each existence check costs a download request."""
    if not isinstance(out, LocalStore):
        return True
    for k, s in enumerate(steps):
        for f in spec.fields:
            if FIELD_META[f]["kind"] == "accum" and k == 0:
                continue
            if not out.exists(writer.grid_key(spec.name, run, f, s)):
                return False
    return True


def process_run(spec: ModelSpec, init: pd.Timestamp, out: Store | Path, max_fhr: int,
                deadline: float | None = None) -> writer.RunEntry:
    """Process (or resume) one run. `deadline` (time.monotonic) stops before starting a new
    step once passed; what's done is published and the next invocation resumes."""
    out = writer.as_store(out)
    run = f"{init:%Y%m%d%H}"
    expected = spec.steps(init.hour, max_fhr)
    existing = writer.manifest_run(out, spec.name, run)
    done: list[int] = list(existing["steps"]) if existing else []
    if done and (done != expected[:len(done)] or not _files_present(out, spec, run, done)):
        log.warning("%s %s: manifest steps don't match files/expected; reprocessing from f000", spec.name, run)
        done = []
    todo = expected[len(done):]
    derive = Deriver(spec)
    t0 = time.time()
    log.info("%s %s: %d/%d steps done, %d to do", spec.name, run, len(done), len(expected), len(todo))
    if not todo:
        return _entry(run, done, expected)

    state = None
    if done:  # resume: rebuild de-accumulation state at the last written step
        msgs = fetch_step(spec, init, done[-1])
        if msgs is None:
            raise RuntimeError(f"cannot re-fetch f{done[-1]:03d} to resume {run}")
        _, state = derive(StepMessages(msgs, done[-1]), None)
        if done[-1] != done[0]:
            # continue the running sums from what was written (one extra Float16 rounding)
            state.acc = {}
            for f in ACCUM:
                a = writer.read_grid(out, SPEC_GRIDS[spec.name], spec.name, run, f, done[-1])
                if a is None:
                    raise RuntimeError(f"{run} {f} f{done[-1]:03d} listed in the manifest but missing")
                state.acc[f] = a.astype(np.float64)

    since_publish = 0
    with ThreadPoolExecutor(max_workers=PREFETCH) as ex:
        queue = deque((s, ex.submit(fetch_step, spec, init, s)) for s in todo[:PREFETCH])
        nxt = PREFETCH
        while queue:
            if deadline is not None and time.monotonic() > deadline:
                log.info("%s %s: time budget reached; stopping before f%03d", spec.name, run, queue[0][0])
                break
            s, fut = queue.popleft()
            msgs = fut.result()
            if msgs is None:
                log.info("%s %s: f%03d not published yet; stopping here", spec.name, run, s)
                break
            try:
                fields, state = derive(StepMessages(msgs, s), state)
            except KeyError as e:
                log.warning("%s %s: f%03d incomplete (%s); stopping here", spec.name, run, s, e)
                break
            for f, v in fields.items():
                writer.write_grid(out, spec.name, run, f, s, v)
            done.append(s)
            since_publish += 1
            if nxt < len(todo):
                queue.append((todo[nxt], ex.submit(fetch_step, spec, init, todo[nxt])))
                nxt += 1
            log.info("  f%03d ok  (%.0fs)", s, time.time() - t0)
            if since_publish >= PUBLISH_EVERY:
                writer.publish_run(out, spec.name, SPEC_GRIDS[spec.name], spec.field_meta(),
                                   _entry(run, done, expected))
                since_publish = 0
        for _, fut in queue:
            fut.cancel()

    entry = _entry(run, done, expected)
    if done:
        evicted = writer.publish_run(out, spec.name, SPEC_GRIDS[spec.name], spec.field_meta(), entry)
        if evicted:
            log.info("evicted runs: %s", evicted)
    log.info("%s %s: %d/%d steps, complete=%s, %.0fs", spec.name, run, len(done), len(expected),
             entry.complete, time.time() - t0)
    return entry


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", required=True, choices=sorted(MODELS))
    p.add_argument("--run", default="latest", help="'latest' or YYYYMMDDHH")
    p.add_argument("--backfill", type=int, default=0,
                   help="process the N newest cycles ending at --run, oldest first")
    p.add_argument("--max-fhr", type=int, default=MAX_FHR)
    p.add_argument("--out", default="./out", help="local output folder (with --store local)")
    p.add_argument("--store", default="local", choices=["local", "b2"])
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(message)s")
    for noisy in ("herbie", "urllib3", "cfgrib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    spec = MODELS[a.model]
    newest = latest_run(spec) if a.run == "latest" else pd.Timestamp(pd.to_datetime(a.run, format="%Y%m%d%H"))
    if newest.hour not in spec.cycles:
        p.error(f"{a.model} runs used: {spec.cycles}z")
    n = max(1, a.backfill)
    inits = [newest - pd.Timedelta(hours=6 * k) for k in range(n)][::-1]
    out = open_store(a.store, a.out)
    for init in inits:
        process_run(spec, init, out, min(a.max_fhr, MAX_FHR))


if __name__ == "__main__":
    main()
