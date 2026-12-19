"""Where spec files live: a local folder (dev, tests) or an S3-compatible bucket (Backblaze B2).

Keys are spec paths relative to the base URL, e.g. ``v3/gfs/2026120400/t2m/f006.bin``.

The B2 free tier caps *downloads* (2,500/day, shared with every phone) but not uploads or
deletes, so `S3Store` never lists and never checks existence; its only reads are the
manifest (once, then cached) and the totals needed to resume a run.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Callable, Iterator, Protocol, TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")

GRID_CACHE_CONTROL = "public, max-age=31536000, immutable"  # grids never change (spec §1)
MANIFEST_CACHE_CONTROL = "public, max-age=60"                # spec §1: ≈ 60 s

# B2 now and then drops a connection mid-request ("Connection was closed before we received a
# valid response"). botocore retries, but its 5 attempts all land within about a second, so a
# hiccup of a few seconds still failed a whole model (scheduled runs on Dec 6, 7 and 14, 2026).
# Every bucket call here is idempotent (same key, same bytes; deletes of exact keys), so S3Store
# retries connection-level errors again on a slower clock: about 50 s in all before giving up.
RETRY_DELAYS_S = (2, 5, 15, 30)
B2_CONNECT_TIMEOUT_S = 10
B2_READ_TIMEOUT_S = 60  # botocore's default; grids are small, so a stalled read is a dead connection


class Store(Protocol):
    def put(self, key: str, data: bytes, content_type: str, cache_control: str) -> None: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool | None:
        """True/False where it's free to know; None where checking would cost a request."""
    def remove_run(self, prefix: str, keys: list[str]) -> None:
        """Delete one run: everything under `prefix` (local) or exactly `keys` (bucket)."""
    def lock(self): ...


class LocalStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)

    def path(self, key: str) -> Path:
        return self.root / key

    def put(self, key: str, data: bytes, content_type: str = "", cache_control: str = "") -> None:
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)  # atomic: readers see the old or the new file, never half of one

    def get(self, key: str) -> bytes | None:
        p = self.path(key)
        return p.read_bytes() if p.exists() else None

    def exists(self, key: str) -> bool | None:
        return self.path(key).exists()

    def remove_run(self, prefix: str, keys: list[str]) -> None:
        shutil.rmtree(self.root / prefix, ignore_errors=True)

    @contextmanager
    def lock(self) -> Iterator[None]:
        lock = self.root / ".lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def __repr__(self) -> str:
        return f"LocalStore({self.root})"


class S3Store:
    """S3-compatible bucket. Assumes a single writer: the GitHub Actions workflow runs in one
    `concurrency` group, so manifest read-modify-write needs no lock and the manifest can be
    cached in memory after the first read."""

    def __init__(self, bucket: str, client, retry_delays: tuple[float, ...] = RETRY_DELAYS_S,
                 sleep: Callable[[float], None] = time.sleep):
        self.bucket = bucket
        self.client = client
        self.retry_delays = retry_delays
        self._sleep = sleep
        self._manifests: dict[str, bytes | None] = {}
        self.stats = {"put": 0, "get": 0, "delete": 0, "retry": 0}

    def _retrying(self, what: str, call: Callable[[], T]) -> T:
        """Run `call`, retrying dropped connections and timeouts (not HTTP errors such as 403)."""
        from botocore.exceptions import ConnectionError as BotoConnectionError, HTTPClientError

        for delay in (*self.retry_delays, None):
            try:
                return call()
            except (BotoConnectionError, HTTPClientError) as e:
                if delay is None:
                    raise
                self.stats["retry"] += 1
                log.warning("%s: %s; retrying in %g s", what, type(e).__name__, delay)
                self._sleep(delay)
        raise AssertionError("unreachable")

    @classmethod
    def from_env(cls) -> S3Store:
        import boto3
        from botocore.config import Config

        missing = [v for v in ("B2_ENDPOINT", "B2_KEY_ID", "B2_APP_KEY", "B2_BUCKET") if not os.environ.get(v)]
        if missing:
            raise SystemExit(f"missing environment variables: {', '.join(missing)}")
        client = boto3.client(
            "s3", endpoint_url=os.environ["B2_ENDPOINT"],
            aws_access_key_id=os.environ["B2_KEY_ID"], aws_secret_access_key=os.environ["B2_APP_KEY"],
            config=Config(retries={"max_attempts": 5, "mode": "standard"},
                          # When B2 can't be reached at all, botocore's default 60 s connect timeout
                          # (per address, per attempt, times the retries below) let the first
                          # manifest read hang ~24 min per try; the Dec 17, 2026 run hit the 55 min
                          # job limit and was cancelled with no clear error. 10 s fails in minutes.
                          connect_timeout=B2_CONNECT_TIMEOUT_S, read_timeout=B2_READ_TIMEOUT_S,
                          # B2 rejects the newer default checksum headers on some calls
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"))
        return cls(os.environ["B2_BUCKET"], client)

    def put(self, key: str, data: bytes, content_type: str, cache_control: str) -> None:
        self._retrying(f"put {key}", lambda: self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type, CacheControl=cache_control))
        self.stats["put"] += 1
        if key.endswith("manifest.json"):
            self._manifests[key] = data

    def get(self, key: str) -> bytes | None:
        if key.endswith("manifest.json") and key in self._manifests:
            return self._manifests[key]
        self.stats["get"] += 1
        def fetch() -> bytes | None:
            try:
                return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
            except self.client.exceptions.NoSuchKey:
                return None

        data = self._retrying(f"get {key}", fetch)
        if key.endswith("manifest.json"):
            self._manifests[key] = data
        return data

    def exists(self, key: str) -> bool | None:
        return None  # a HEAD counts against the daily download cap

    def remove_run(self, prefix: str, keys: list[str]) -> None:
        for i in range(0, len(keys), 1000):  # DeleteObjects takes up to 1000 keys
            chunk = keys[i:i + 1000]
            self._retrying(f"delete {len(chunk)} keys under {prefix}", lambda: self.client.delete_objects(
                Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True}))
            self.stats["delete"] += len(chunk)

    def lock(self):
        return nullcontext()

    def list_keys(self, prefix: str) -> set[str]:
        """For one-off tools only (seeding): one class C request per 1,000 keys. The pipeline
        itself never lists."""
        keys: set[str] = set()
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys.update(o["Key"] for o in page.get("Contents", []))
        return keys

    def __repr__(self) -> str:
        return f"S3Store({self.bucket})"


def as_store(out: Store | Path | str) -> Store:
    return LocalStore(out) if isinstance(out, (str, Path)) else out


def open_store(kind: str, out: str | None) -> Store:
    """CLI helper: `--store b2` (env credentials) or a local `--out` folder."""
    if kind == "b2":
        return S3Store.from_env()
    if kind == "local":
        return LocalStore(out or "./out")
    raise SystemExit(f"unknown store {kind!r}")
