"""One-off: upload a local spec folder to the bucket (grids first, manifest last).

    B2_ENDPOINT=… B2_KEY_ID=… B2_APP_KEY=… B2_BUCKET=… uv run python tools/sync_to_store.py ./out

Only grids listed in the local manifest are uploaded (spec §1 presence rule), so stray
files never reach the bucket. Grids already in the bucket are skipped, so a rerun resumes
after a dropped connection. Seeds the bucket so the app has data before the first
scheduled runs finish.
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import writer  # noqa: E402
from pipeline.store import GRID_CACHE_CONTROL, LocalStore, S3Store, Store  # noqa: E402


def sync(src: LocalStore, dst: Store, workers: int = 6) -> int:
    m = writer.load_manifest(src)
    keys = [k for model, mm in m["models"].items() for r in mm["runs"] for k in writer.run_keys(m, model, r)]
    if isinstance(dst, S3Store):
        have = dst.list_keys(f"{writer.PREFIX}/")
        print(f"{len(have & set(keys))} of {len(keys)} grids already in the bucket")
        keys = [k for k in keys if k not in have]

    def upload(key: str) -> None:
        data = src.get(key)
        if data is None:
            raise FileNotFoundError(f"{key} is listed in the manifest but missing locally")
        for attempt in range(5):  # B2 occasionally drops connections under load
            try:
                dst.put(key, data, "application/octet-stream", GRID_CACHE_CONTROL)
                return
            except Exception:  # noqa: BLE001 - retried, then re-raised
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for k, _ in enumerate(ex.map(upload, keys), 1):
            if k % 500 == 0:
                print(f"  {k}/{len(keys)} grids ({time.time() - t0:.0f} s)")
    writer.write_manifest_atomic(dst, m)  # last: the bucket never lists a grid it doesn't have
    print(f"uploaded {len(keys)} grids + manifest in {time.time() - t0:.0f} s")
    return len(keys)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("src", help="local folder containing v3/")
    a = p.parse_args(argv)
    sync(LocalStore(a.src), S3Store.from_env())


if __name__ == "__main__":
    main()
