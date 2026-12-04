"""Spec-format output: Float16 + raw DEFLATE grids, and the manifest (spec §1, §2, §6, §7).

All I/O goes through a `Store` (local folder or bucket); a plain Path means a local folder."""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .store import GRID_CACHE_CONTROL, MANIFEST_CACHE_CONTROL, Store, as_store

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


def grid_key(model: str, run: str, field_id: str, fhr: int) -> str:
    return f"{PREFIX}/{model}/{run}/{field_id}/f{fhr:03d}.bin"


def grid_path(out: Path, model: str, run: str, field_id: str, fhr: int) -> Path:
    """Local-folder path of a grid (for LocalStore users and tools)."""
    return Path(out) / grid_key(model, run, field_id, fhr)


def write_grid(out: Store | Path, model: str, run: str, field_id: str, fhr: int, values: np.ndarray) -> bool:
    """Write one grid. Files are immutable: where the store can tell cheaply that it exists,
    nothing is written and False is returned. Buckets skip that check (it would cost a
    download request); the rewrite is byte-identical because encoding is deterministic."""
    store = as_store(out)
    key = grid_key(model, run, field_id, fhr)
    if store.exists(key):
        return False
    store.put(key, encode_grid(values), "application/octet-stream", GRID_CACHE_CONTROL)
    return True


def read_grid(out: Store | Path, grid: dict, model: str, run: str, field_id: str, fhr: int) -> np.ndarray | None:
    data = as_store(out).get(grid_key(model, run, field_id, fhr))
    return None if data is None else decode_grid(data, grid["nx"], grid["ny"])


# ---------- manifest ----------

@dataclass
class RunEntry:
    run: str
    complete: bool
    steps: list[int]

    def to_json(self) -> dict:
        return {"run": self.run, "complete": self.complete, "steps": self.steps}


MANIFEST_KEY = f"{PREFIX}/manifest.json"


def manifest_path(out: Path) -> Path:
    return Path(out) / MANIFEST_KEY


def load_manifest(out: Store | Path) -> dict:
    data = as_store(out).get(MANIFEST_KEY)
    if data is not None:
        m = json.loads(data)
        if m.get("format_version") != FORMAT_VERSION:
            raise ValueError(f"{MANIFEST_KEY} has format_version {m.get('format_version')}, expected {FORMAT_VERSION}")
        return m
    return {"format_version": FORMAT_VERSION, "generated_at": None, "grids": {}, "fields": {}, "models": {}}


def write_manifest_atomic(out: Store | Path, manifest: dict) -> None:
    """One PUT (bucket) or tmp + rename (local): readers never see a partial manifest."""
    data = (json.dumps(manifest, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    as_store(out).put(MANIFEST_KEY, data, "application/json", MANIFEST_CACHE_CONTROL)


def run_keys(manifest: dict, model: str, entry: dict) -> list[str]:
    """Every grid key a manifest run entry implies (spec §1 presence rule)."""
    keys = []
    for fid, meta in manifest["fields"].items():
        if model not in meta["models"]:
            continue
        for k, s in enumerate(entry["steps"]):
            if meta["kind"] == "accum" and k == 0:
                continue
            keys.append(grid_key(model, entry["run"], fid, s))
    return keys


def publish_run(out: Store | Path, model: str, grid: dict, fields: dict[str, dict], entry: RunEntry,
                now: datetime | None = None) -> list[str]:
    """Merge one run into the manifest, publish it, then delete evicted runs (spec §7).

    The caller has already written every grid the entry lists, so the manifest never points
    at a missing file. `fields`: {field_id: {"units", "kind"}} this model provides; the model
    is added to each field's `models` list. Returns the run ids that were evicted.
    """
    store = as_store(out)
    with store.lock():
        m = load_manifest(store)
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
        write_manifest_atomic(store, m)
        # §7: retention only after the new manifest is published
        for r in evicted:
            store.remove_run(f"{PREFIX}/{model}/{r['run']}", run_keys(m, model, r))
        return [r["run"] for r in evicted]


def manifest_run(out: Store | Path, model: str, run: str) -> dict | None:
    m = load_manifest(out)
    for r in m["models"].get(model, {}).get("runs", []):
        if r["run"] == run:
            return r
    return None
