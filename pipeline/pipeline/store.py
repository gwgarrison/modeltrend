"""Where spec files live: a local folder (dev, tests) or an S3-compatible bucket (Backblaze B2).

Keys are spec paths relative to the base URL, e.g. ``v3/gfs/2026120400/t2m/f006.bin``.

The B2 free tier caps *downloads* (2,500/day, shared with every phone) but not uploads or
deletes, so `S3Store` never lists and never checks existence; its only reads are the
manifest (once, then cached) and the totals needed to resume a run.
"""

from __future__ import annotations

import fcntl
import os
import shutil
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Iterator, Protocol

GRID_CACHE_CONTROL = "public, max-age=31536000, immutable"  # grids never change (spec §1)
MANIFEST_CACHE_CONTROL = "public, max-age=60"                # spec §1: ≈ 60 s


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

    def __init__(self, bucket: str, client):
        self.bucket = bucket
        self.client = client
        self._manifests: dict[str, bytes | None] = {}
        self.stats = {"put": 0, "get": 0, "delete": 0}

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
                          # B2 rejects the newer default checksum headers on some calls
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"))
        return cls(os.environ["B2_BUCKET"], client)

    def put(self, key: str, data: bytes, content_type: str, cache_control: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data,
                               ContentType=content_type, CacheControl=cache_control)
        self.stats["put"] += 1
        if key.endswith("manifest.json"):
            self._manifests[key] = data

    def get(self, key: str) -> bytes | None:
        if key.endswith("manifest.json") and key in self._manifests:
            return self._manifests[key]
        self.stats["get"] += 1
        try:
            data = self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.client.exceptions.NoSuchKey:
            data = None
        if key.endswith("manifest.json"):
            self._manifests[key] = data
        return data

    def exists(self, key: str) -> bool | None:
        return None  # a HEAD counts against the daily download cap

    def remove_run(self, prefix: str, keys: list[str]) -> None:
        for i in range(0, len(keys), 1000):  # DeleteObjects takes up to 1000 keys
            chunk = keys[i:i + 1000]
            self.client.delete_objects(Bucket=self.bucket,
                                       Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True})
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
