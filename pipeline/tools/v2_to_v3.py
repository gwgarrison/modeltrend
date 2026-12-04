"""One-off: convert a spec v2 output folder to spec v3 without re-downloading.

    uv run python tools/v2_to_v3.py ./out               # writes ./out/v3 next to ./out/v2
    uv run python tools/v2_to_v3.py ./out --delete-v2   # ...then deletes ./out/v2 if verify passes

v2 period files (apcp, snow10) become v3 totals since init: a float64 running sum of the
decoded Float16 periods, rounded once to Float16 (spec v3 §5). The v2 periods are already
>= 0, so the totals never decrease. Instant fields are hard-linked (same bytes in both
specs). The v3 manifest is written last.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import verify, writer  # noqa: E402


def convert(out: Path) -> dict:
    src = out / "v2"
    m2 = json.loads((src / "manifest.json").read_text())
    if m2["format_version"] != 2:
        raise SystemExit(f"{src}: format_version {m2['format_version']}, expected 2")
    if (out / writer.PREFIX).exists():
        raise SystemExit(f"{out / writer.PREFIX} already exists; remove it first")

    fields = {f: {**meta, "kind": "accum" if meta["kind"] == "period" else meta["kind"]}
              for f, meta in m2["fields"].items()}
    m3 = {"format_version": writer.FORMAT_VERSION, "generated_at": None,
          "grids": m2["grids"], "fields": fields, "models": {}}

    for model, mm in m2["models"].items():
        g = m2["grids"][model]
        runs = []
        for r in mm["runs"]:
            run, steps = r["run"], r["steps"]
            for f, meta in m2["fields"].items():
                if model not in meta["models"]:
                    continue
                if meta["kind"] == "instant":
                    for s in steps:
                        dst = writer.grid_path(out, model, run, f, s)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        os.link(src / model / run / f / f"f{s:03d}.bin", dst)
                else:
                    acc = np.zeros((g["ny"], g["nx"]))
                    for s in steps[1:]:
                        p = (src / model / run / f / f"f{s:03d}.bin").read_bytes()
                        acc = acc + writer.decode_grid(p, g["nx"], g["ny"]).astype(np.float64)
                        writer.write_grid(out, model, run, f, s, acc)
            runs.append({"run": run, "complete": r["complete"], "steps": steps})
            print(f"{model} {run}: {len(steps)} steps")
        m3["models"][model] = {"runs": runs}

    m3["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    writer.write_manifest_atomic(out, m3)  # last
    return m3


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out")
    p.add_argument("--delete-v2", action="store_true", help="delete out/v2 after a clean verify")
    a = p.parse_args(argv)
    out = Path(a.out)
    convert(out)
    if a.delete_v2:
        verify.ROOT = writer.PREFIX
        if verify.check(out):
            raise SystemExit("verify failed; v2 kept")
        shutil.rmtree(out / "v2")
        print(f"deleted {out / 'v2'}")


if __name__ == "__main__":
    main()
