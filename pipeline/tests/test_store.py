"""Store contract (local folder and S3 via moto), publish ordering, retention, cron logic."""

import json

import boto3
import numpy as np
import pandas as pd
import pytest
from moto import mock_aws

from pipeline import cron, writer
from pipeline.store import GRID_CACHE_CONTROL, MANIFEST_CACHE_CONTROL, LocalStore, S3Store

GRID = {"lon_min": 0.0, "lat_max": 3.0, "dlon": 1.0, "dlat": 1.0, "nx": 4, "ny": 3}
FIELDS = {"t2m": {"units": "°C", "kind": "instant"}, "apcp": {"units": "mm", "kind": "accum"}}


@pytest.fixture
def s3(monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")  # never a real account
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="test-bucket")
        yield S3Store("test-bucket", client)


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path, s3):
    return LocalStore(tmp_path) if request.param == "local" else s3


def test_put_get_remove(store):
    assert store.get("v3/x/f.bin") is None
    store.put("v3/x/f.bin", b"abc", "application/octet-stream", GRID_CACHE_CONTROL)
    assert store.get("v3/x/f.bin") == b"abc"
    store.remove_run("v3/x", ["v3/x/f.bin"])
    assert store.get("v3/x/f.bin") is None


def test_s3_headers_and_manifest_cached(s3):
    writer.write_manifest_atomic(s3, {"format_version": 3})
    head = s3.client.head_object(Bucket="test-bucket", Key="v3/manifest.json")
    assert head["CacheControl"] == MANIFEST_CACHE_CONTROL and head["ContentType"] == "application/json"
    writer.write_grid(s3, "gfs", "2026120100", "t2m", 0, np.zeros((3, 4)))
    head = s3.client.head_object(Bucket="test-bucket", Key="v3/gfs/2026120100/t2m/f000.bin")
    assert head["CacheControl"] == GRID_CACHE_CONTROL
    gets = s3.stats["get"]
    for _ in range(3):
        writer.load_manifest(s3)
    assert s3.stats["get"] == gets  # manifest served from memory after a write: no downloads
    assert s3.exists("anything") is None  # never spends a request on existence



class FlakyClient:
    """Stands in for the boto3 client: put_object drops the connection `failures` times."""
    def __init__(self, failures):
        self.failures = failures
        self.puts = []

    def put_object(self, **kw):
        from botocore.exceptions import ConnectionClosedError
        if self.failures:
            self.failures -= 1
            raise ConnectionClosedError(endpoint_url="https://b2.example/bucket/key")
        self.puts.append(kw["Key"])


def test_s3_put_retries_dropped_connections():
    slept = []
    store = S3Store("b", FlakyClient(failures=2), retry_delays=(2, 5, 15), sleep=slept.append)
    store.put("v3/gfs/2026121418/snow10/f012.bin", b"abc", "application/octet-stream", GRID_CACHE_CONTROL)
    assert store.client.puts == ["v3/gfs/2026121418/snow10/f012.bin"]
    assert slept == [2, 5] and store.stats["put"] == 1 and store.stats["retry"] == 2


def test_s3_put_gives_up_after_last_retry():
    from botocore.exceptions import ConnectionClosedError
    slept = []
    store = S3Store("b", FlakyClient(failures=3), retry_delays=(2, 5), sleep=slept.append)
    with pytest.raises(ConnectionClosedError):
        store.put("v3/x/f.bin", b"abc", "application/octet-stream", GRID_CACHE_CONTROL)
    assert slept == [2, 5] and store.stats["put"] == 0



def test_b2_client_gives_up_connecting_quickly(monkeypatch):
    from pipeline.store import B2_CONNECT_TIMEOUT_S
    for k, v in {"B2_ENDPOINT": "https://s3.example.invalid", "B2_KEY_ID": "id",
                 "B2_APP_KEY": "key", "B2_BUCKET": "bucket"}.items():
        monkeypatch.setenv(k, v)  # never a real account
    cfg = S3Store.from_env().client.meta.config
    assert cfg.connect_timeout == B2_CONNECT_TIMEOUT_S == 10
    assert cfg.read_timeout == 60


class Recorder(LocalStore):
    """Local store that records the order of operations."""
    def __init__(self, root):
        super().__init__(root)
        self.ops = []

    def put(self, key, data, content_type="", cache_control=""):
        self.ops.append(("put", key))
        super().put(key, data, content_type, cache_control)

    def remove_run(self, prefix, keys):
        self.ops.append(("remove", prefix, tuple(keys)))
        super().remove_run(prefix, keys)


def _publish_run(store, run, steps=(0, 1)):
    for k, s in enumerate(steps):
        writer.write_grid(store, "gfs", run, "t2m", s, np.zeros((3, 4)))
        if k:
            writer.write_grid(store, "gfs", run, "apcp", s, np.zeros((3, 4)))
    return writer.publish_run(store, "gfs", GRID, FIELDS, writer.RunEntry(run, True, list(steps)))


def test_grids_before_manifest_and_retention_after(tmp_path):
    rec = Recorder(tmp_path)
    for d in range(1, 8):  # 7 runs: the first is evicted on the 7th publish
        _publish_run(rec, f"202612{d:02d}00")
    last = rec.ops[rec.ops.index(("put", "v3/gfs/2026120700/t2m/f000.bin")):]
    kinds = [op[0] if op[0] == "remove" or not op[1].endswith("manifest.json") else "manifest" for op in last]
    assert kinds == ["put"] * 3 + ["manifest", "remove"]  # t2m f000, t2m f001, apcp f001
    removed = last[-1]
    assert removed[1] == "v3/gfs/2026120100"
    # keys come from the manifest: no apcp at steps[0] (spec §1)
    assert set(removed[2]) == {"v3/gfs/2026120100/t2m/f000.bin", "v3/gfs/2026120100/t2m/f001.bin",
                               "v3/gfs/2026120100/apcp/f001.bin"}


def test_retention_on_s3_deletes_exact_keys(s3):
    for d in range(1, 8):
        _publish_run(s3, f"202612{d:02d}00")
    keys = {o["Key"] for o in s3.client.list_objects_v2(Bucket="test-bucket")["Contents"]}
    assert not any("2026120100" in k for k in keys)
    assert "v3/gfs/2026120700/apcp/f001.bin" in keys
    assert json.loads(s3.get("v3/manifest.json"))["models"]["gfs"]["runs"][-1]["run"] == "2026120200"


# ---------- cron ----------

def ts(s):
    return pd.Timestamp(pd.to_datetime(s, format="%Y%m%d%H"))


def test_cycles_newest_plus_incomplete_recent():
    runs = [{"run": "2026120412", "complete": False}, {"run": "2026120406", "complete": True},
            {"run": "2026120318", "complete": False},   # 24 h+ old at "now": not resumed
            {"run": "2026120400", "complete": False}]
    now = ts("2026120420")
    got = cron.cycles_to_process(cron.MODELS["gfs"], runs, ts("2026120418"), now)
    assert got == [ts("2026120400"), ts("2026120412"), ts("2026120418")]
    # newest upstream already complete -> nothing new
    done = [{"run": "2026120418", "complete": True}]
    assert cron.cycles_to_process(cron.MODELS["gfs"], done, ts("2026120418"), now) == []


def test_run_all_budget_failures_and_staleness(tmp_path):
    store = LocalStore(tmp_path)
    calls = []

    def fake_process(spec, init, out, max_fhr, deadline=None):
        calls.append((spec.name, init, deadline is not None))
        if spec.name == "ecmwf":
            raise RuntimeError("boom")
        entry = writer.RunEntry(f"{init:%Y%m%d%H}", True, [0])
        writer.write_grid(out, spec.name, entry.run, "t2m", 0, np.zeros((3, 4)))
        writer.publish_run(out, spec.name, GRID, {"t2m": FIELDS["t2m"]}, entry)

    now = ts("2026120420")
    rc = cron.run_all(store, 60, now=now, newest_fn=lambda spec: ts("2026120418"), process_fn=fake_process)
    assert rc == 1  # ecmwf failed
    assert [c[0] for c in calls] == ["hrrr", "gfs", "ecmwf"] and all(c[2] for c in calls)
    # a day later with nothing new upstream: everything stale
    rc = cron.run_all(store, 60, now=ts("2026120600"), newest_fn=lambda spec: ts("2026120418"),
                      process_fn=lambda *a, **k: None, models=("gfs",))
    assert rc == 2
    # zero budget: no model is processed
    calls.clear()
    cron.run_all(store, -1, now=now, newest_fn=lambda spec: ts("2026120500"), process_fn=fake_process)
    assert calls == []
