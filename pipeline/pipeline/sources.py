"""Per-model source definitions and Herbie access."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from herbie import Herbie

from .decode import Msg, read_messages

log = logging.getLogger(__name__)

SAVE_DIR = Path("~/.cache/herbie").expanduser()  # never Herbie's default ~/data
MAX_FHR = 168

FIELD_META = {
    "apcp":   {"units": "mm",  "kind": "accum"},
    "snow10": {"units": "cm",  "kind": "accum"},
    "t2m":    {"units": "°C",  "kind": "instant"},
    "refc":   {"units": "dBZ", "kind": "instant"},
    "z500":   {"units": "dam", "kind": "instant"},
    "gust":   {"units": "m/s", "kind": "instant"},
}

# .idx regexes: only choose which byte ranges to download. Decoding identifies
# messages by GRIB keys (decode.StepMessages), not by these strings.
_NCEP_INSTANT = r":(?:TMP:2 m above ground|HGT:500 mb|REFC:entire atmosphere|GUST:surface):"
_NCEP_APCP_TOTAL = r":APCP:surface:0-\d+ (?:hour|day) acc"


@dataclass(frozen=True)
class ModelSpec:
    name: str
    herbie_kw: dict
    priority: tuple[str, ...]
    search: str
    cycles: tuple[int, ...]
    fields: tuple[str, ...]
    extra: dict = field(default_factory=dict)

    def steps(self, init_hour: int, max_fhr: int = MAX_FHR) -> list[int]:
        if self.name == "gfs":
            s = list(range(0, 121)) + list(range(123, 385, 3))
        elif self.name == "ecmwf":
            s = list(range(0, 145, 3)) + (list(range(150, 361, 6)) if init_hour in (0, 12) else [])
        elif self.name == "hrrr":
            s = list(range(0, 49))
        else:
            raise ValueError(self.name)
        return [x for x in s if x <= max_fhr]

    def field_meta(self) -> dict[str, dict]:
        return {f: FIELD_META[f] for f in self.fields}


MODELS: dict[str, ModelSpec] = {
    "gfs": ModelSpec(
        name="gfs",
        herbie_kw={"model": "gfs", "product": "pgrb2.0p25"},
        priority=("aws", "nomads"),
        search=f"{_NCEP_INSTANT}|{_NCEP_APCP_TOTAL}|:CSNOW:surface:\\d+-\\d+ hour ave",
        cycles=(0, 6, 12, 18),
        fields=("apcp", "snow10", "t2m", "refc", "z500", "gust"),
    ),
    "ecmwf": ModelSpec(
        name="ecmwf",
        # 0.25° pinned: Herbie defaults to 0.1° for runs after 2026-10-20 (spec §3 says 0.25°)
        herbie_kw={"model": "ifs", "product": "oper", "resolution": "0p25"},
        priority=("ecmwf", "aws", "azure"),
        search=r":(?:2t|tp|sf):sfc:|:gh:500:pl:",
        cycles=(0, 6, 12, 18),
        fields=("apcp", "snow10", "t2m", "z500"),
    ),
    "hrrr": ModelSpec(
        name="hrrr",
        herbie_kw={"model": "hrrr", "product": "sfc"},
        priority=("aws", "nomads"),
        search=f"{_NCEP_INSTANT}|{_NCEP_APCP_TOTAL}|:CSNOW:surface:(?:anl|\\d+ hour fcst):",
        cycles=(0, 6, 12, 18),  # only the synoptic cycles run to f48
        fields=("apcp", "snow10", "t2m", "refc", "z500", "gust"),
    ),
}


def herbie(spec: ModelSpec, init: pd.Timestamp, fhr: int, priority: list[str] | None = None) -> Herbie:
    return Herbie(init, fxx=fhr, priority=list(priority or spec.priority), save_dir=SAVE_DIR,
                  verbose=False, **spec.herbie_kw)


def step_available(spec: ModelSpec, init: pd.Timestamp, fhr: int) -> bool:
    try:
        H = herbie(spec, init, fhr)
        return H.grib is not None and H.idx is not None
    except Exception:
        return False


# Waits between download attempts. ECMWF's open-data bucket can answer 503 to every request for
# several seconds (scheduled run of Dec 16, 2026: all 8 prefetch workers failed within 12 s with
# the old 2 s and 4 s waits). Longer waits, with jitter so the workers don't retry in lockstep,
# ride out about a minute of that before the model is marked failed.
FETCH_RETRY_DELAYS_S = (5, 15, 45)
# Herbie takes the first source that *lists* the file, so a mirror that lists it but then fails the
# download (ECMWF's AWS copy on Dec 16, 2026, for over 3 minutes) would be retried forever while
# the next source (Azure) never got a turn. After a failed download, that source goes to the back.


def fetch_step(spec: ModelSpec, init: pd.Timestamp, fhr: int,
               delays: tuple[float, ...] = FETCH_RETRY_DELAYS_S, sleep=time.sleep) -> list[Msg] | None:
    """Download only the needed messages for one step and decode them.

    Returns None if the step isn't published (yet). The subset GRIB is deleted
    after decoding so the cache stays small.
    """
    attempts = len(delays) + 1
    order = list(spec.priority)
    for attempt in range(1, attempts + 1):
        path = None
        H = None
        try:
            H = herbie(spec, init, fhr, priority=order)
            if H.grib is None or H.idx is None:
                return None
            path = H.download(spec.search, verbose=False, overwrite=True)
            return read_messages(Path(path))
        except Exception as e:  # network hiccups (e.g. ECMWF S3 503s)
            if attempt == attempts:
                raise
            failed_source = getattr(H, "grib_source", None)
            if failed_source in order and len(order) > 1:
                order.remove(failed_source)
                order.append(failed_source)
            wait = delays[attempt - 1] * random.uniform(0.75, 1.25)
            log.warning("%s %s f%03d attempt %d failed%s: %s; retrying in %.0f s (next: %s)",
                        spec.name, init, fhr, attempt, f" at {failed_source}" if failed_source else "",
                        e, wait, order[0])
            sleep(wait)
        finally:
            if path is not None:
                Path(path).unlink(missing_ok=True)
    return None


def latest_run(spec: ModelSpec, now: pd.Timestamp | None = None, lookback: int = 6) -> pd.Timestamp:
    cycle = (now or pd.Timestamp.now("UTC").tz_localize(None)).floor("6h")
    for _ in range(lookback):
        if cycle.hour in spec.cycles and step_available(spec, cycle, 0):
            return cycle
        cycle -= pd.Timedelta(hours=6)
    raise RuntimeError(f"no {spec.name} run with f000 in the last {lookback} cycles")
