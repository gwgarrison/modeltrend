"""Spec-format output: Float16 + raw DEFLATE grids, and the manifest (spec §1, §2, §6, §7)."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

FORMAT_VERSION = 3
PREFIX = f"v{FORMAT_VERSION}"
MAX_RUNS = 6


# ---------- grids ----------

def encode_grid(values: np.ndarray) -> bytes:
    """float array (ny, nx), north->south rows -> raw-DEFLATE Float16 LE bytes."""
    a = np.asarray(values, dtype=np.float32)
    if a.ndim != 2:
        raise ValueError(f"grid must be 2-D, got shape {a.shape}")
    with np.errstate(over="ignore"):
        h = a.astype("<f2")
    overflow = np.isfinite(a) & ~np.isfinite(h)
    if overflow.any():
        raise ValueError(f"{int(overflow.sum())} values overflow Float16 (max |v| {np.nanmax(np.abs(a))})")
    c = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-15)
    return c.compress(h.tobytes()) + c.flush()


def decode_grid(data: bytes, nx: int, ny: int) -> np.ndarray:
    raw = zlib.decompress(data, wbits=-15)
    if len(raw) != nx * ny * 2:
        raise ValueError(f"decompressed {len(raw)} bytes, expected {nx * ny * 2}")
    return np.frombuffer(raw, dtype="<f2").reshape(ny, nx)


def grid_path(out: Path, model: str, run: str, field_id: str, fhr: int) -> Path:
    return Path(out) / PREFIX / model / run / field_id / f"f{fhr:03d}.bin"


def write_grid(out: Path, model: str, run: str, field_id: str, fhr: int, values: np.ndarray) -> bool:
    """Write one grid. Files are immutable: returns False (and writes nothing) if it exists."""
    path = grid_path(out, model, run, field_id, fhr)
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".bin.tmp")
    tmp.write_bytes(encode_grid(values))
    os.replace(tmp, path)
    return True


# ---------- manifest ----------

@dataclass
class RunEntry:
    run: str
    complete: bool
    steps: list[int]

    def to_json(self) -> dict:
        return {"run": self.run, "complete": self.complete, "steps": self.steps}


def manifest_path(out: Path) -> Path:
    return Path(out) / PREFIX / "manifest.json"


def load_manifest(out: Path) -> dict:
    p = manifest_path(out)
    if p.exists():
        m = json.loads(p.read_text())
        if m.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"{p} has format_version {m.get('format_version')}, expected {FORMAT_VERSION}")
        return m
    return {"format_version": FORMAT_VERSION, "generated_at": None, "grids": {}, "fields": {}, "models": {}}


def write_manifest_atomic(out: Path, manifest: dict) -> None:
    p = manifest_path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(".manifest.json.tmp")
    tmp.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


@contextmanager
def manifest_lock(out: Path):
    lock = Path(out) / PREFIX / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def publish_run(out: Path, model: str, grid: dict, fields: dict[str, dict], entry: RunEntry,
                now: datetime | None = None) -> list[str]:
    """Merge one run into the manifest, publish atomically, then delete evicted runs.

    `fields`: {field_id: {"units", "kind"}} this model provides; the model is added to
    each field's `models` list. Returns the run ids that were evicted.
    """
    with manifest_lock(out):
        m = load_manifest(out)
        m["grids"][model] = grid
        for fid, meta in fields.items():
            f = m["fields"].setdefault(fid, {"units": meta["units"], "kind": meta["kind"], "models": []})
            if (f["units"], f["kind"]) != (meta["units"], meta["kind"]):
                raise ValueError(f"field {fid} metadata conflict: {f} vs {meta}")
            if model not in f["models"]:
                f["models"].append(model)
                f["models"].sort(key=["gfs", "ecmwf", "hrrr"].index)
        runs = [r for r in m["models"].setdefault(model, {"runs": []})["runs"] if r["run"] != entry.run]
        runs.append(entry.to_json())
        runs.sort(key=lambda r: r["run"], reverse=True)
        kept, evicted = runs[:MAX_RUNS], runs[MAX_RUNS:]
        m["models"][model]["runs"] = kept
        m["generated_at"] = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_manifest_atomic(out, m)
        # §7: retention only after the new manifest is published
        for r in evicted:
            shutil.rmtree(Path(out) / PREFIX / model / r["run"], ignore_errors=True)
        return [r["run"] for r in evicted]


def manifest_run(out: Path, model: str, run: str) -> dict | None:
    m = load_manifest(out)
    for r in m["models"].get(model, {}).get("runs", []):
        if r["run"] == run:
            return r
    return None
