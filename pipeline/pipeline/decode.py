"""GRIB2 -> numpy, in spec units (spec §4).

Messages are identified by their GRIB keys (shortName, level, stepType, start/end
step), never by .idx text, so "0-5 day acc" vs "0-120 hour acc" labels and
duplicate messages don't matter here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import eccodes
import numpy as np

_GRID_KEYS = {
    "regular_ll": ("Ni", "Nj", "latitudeOfFirstGridPointInDegrees", "longitudeOfFirstGridPointInDegrees",
                   "latitudeOfLastGridPointInDegrees", "iDirectionIncrementInDegrees",
                   "jDirectionIncrementInDegrees", "jScansPositively", "iScansNegatively"),
    "lambert": ("Nx", "Ny", "LaDInDegrees", "LoVInDegrees", "Latin1InDegrees", "Latin2InDegrees",
                "DxInMetres", "DyInMetres", "latitudeOfFirstGridPointInDegrees",
                "longitudeOfFirstGridPointInDegrees", "jScansPositively", "iScansNegatively",
                "shapeOfTheEarth", "radius"),
}


@dataclass
class Msg:
    short_name: str
    type_of_level: str
    level: int
    step_type: str  # instant | accum | avg
    start: int      # hours
    end: int        # hours
    units: str
    values: np.ndarray  # (rows, cols) in file scan order, float64, NaN = missing
    grid: dict = field(repr=False)

    @property
    def key(self) -> tuple:
        return (self.short_name, self.level, self.step_type, self.start, self.end)


def read_messages(path: Path) -> list[Msg]:
    out: list[Msg] = []
    with open(path, "rb") as fh:
        while (gid := eccodes.codes_grib_new_from_file(fh)) is not None:
            try:
                eccodes.codes_set_string(gid, "stepUnits", "h")
                grid_type = eccodes.codes_get(gid, "gridType")
                if grid_type not in _GRID_KEYS:
                    raise ValueError(f"unsupported gridType {grid_type}")
                grid = {"gridType": grid_type, **{k: eccodes.codes_get(gid, k) for k in _GRID_KEYS[grid_type]}}
                if grid.get("iScansNegatively"):
                    raise ValueError("iScansNegatively=1 not supported")
                eccodes.codes_set_double(gid, "missingValue", 9.999e20)
                vals = eccodes.codes_get_values(gid).astype(np.float64)
                vals[vals == 9.999e20] = np.nan
                ni, nj = (grid["Ni"], grid["Nj"]) if grid_type == "regular_ll" else (grid["Nx"], grid["Ny"])
                out.append(Msg(
                    short_name=eccodes.codes_get(gid, "shortName"),
                    type_of_level=eccodes.codes_get(gid, "typeOfLevel"),
                    level=int(eccodes.codes_get(gid, "level")),
                    step_type=eccodes.codes_get(gid, "stepType"),
                    start=int(eccodes.codes_get(gid, "startStep")),
                    end=int(eccodes.codes_get(gid, "endStep")),
                    units=eccodes.codes_get(gid, "units"),
                    values=vals.reshape(nj, ni),
                    grid=grid,
                ))
            finally:
                eccodes.codes_release(gid)
    return out


def to_spec_units(m: Msg) -> np.ndarray:
    """Convert to the canonical units of spec §4 based on the message's own units."""
    v = m.values
    u = m.units
    if m.short_name == "2t":
        assert u == "K", u
        return v - 273.15
    if m.short_name == "gh":
        assert u in ("gpm", "m"), u
        return v / 10.0  # m -> dam
    if m.short_name in ("tp", "sf"):
        if u == "kg m**-2":
            return v  # 1 kg/m² of water = 1 mm
        if u in ("m", "m of water equivalent"):
            return v * 1000.0
        raise ValueError(f"unexpected units {u!r} for {m.short_name}")
    if m.short_name == "refc":
        assert u in ("dB", "dBZ"), u
        return v
    if m.short_name == "gust":
        assert u == "m s**-1", u
        return v
    if m.short_name == "csnow":
        return v  # 0/1 categorical, or a 0..1 fraction when stepType=avg
    raise ValueError(f"no unit rule for {m.short_name}")


class StepMessages:
    """The messages of one forecast step, with strict lookups."""

    def __init__(self, msgs: list[Msg], fhr: int):
        self.fhr = fhr
        self.msgs = msgs

    def _find(self, pred, what: str) -> Msg:
        hits = [m for m in self.msgs if pred(m)]
        if not hits:
            have = sorted({m.key for m in self.msgs})
            raise KeyError(f"f{self.fhr:03d}: no {what}; have {have}")
        first = hits[0]
        for other in hits[1:]:  # GFS f001-f006 carry the 0-t total twice; they must agree
            if not np.array_equal(first.values, other.values, equal_nan=True):
                raise ValueError(f"f{self.fhr:03d}: {len(hits)} different messages match {what}")
        return first

    def instant(self, short_name: str, level: int | None = None) -> Msg:
        return self._find(lambda m: m.short_name == short_name and m.step_type == "instant"
                          and (level is None or m.level == level) and m.end == self.fhr,
                          f"instant {short_name}{'' if level is None else f'@{level}'}")

    def running_total(self, short_name: str) -> Msg:
        """Accumulation from init (0) to this step."""
        return self._find(lambda m: m.short_name == short_name and m.step_type == "accum"
                          and m.start == 0 and m.end == self.fhr, f"{short_name} 0-{self.fhr}h accum")

    def bucket_average(self, short_name: str) -> Msg:
        return self._find(lambda m: m.short_name == short_name and m.step_type == "avg"
                          and m.end == self.fhr and m.start < self.fhr, f"{short_name} avg ending {self.fhr}h")
