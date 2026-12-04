import json
import zlib

import numpy as np
import pytest

from pipeline import writer

GRID = {"lon_min": 0.0, "lat_max": 3.0, "dlon": 1.0, "dlat": 1.0, "nx": 4, "ny": 3}
FIELDS = {"t2m": {"units": "°C", "kind": "instant"}}


def test_roundtrip_with_nan():
    a = np.array([[1.5, -2.25, np.nan, 0.0], [10, 20, 30, 40], [-0.5, 1e-3, 500.25, 6]], dtype=np.float32)
    out = writer.decode_grid(writer.encode_grid(a), 4, 3)
    assert out.dtype == np.dtype("<f2")
    np.testing.assert_array_equal(np.isnan(out), np.isnan(a))
    np.testing.assert_allclose(out[~np.isnan(out)], a[~np.isnan(a)].astype(np.float16))


def test_encoding_is_raw_deflate_not_zlib():
    data = writer.encode_grid(np.ones((3, 4)))
    assert data[:1] != b"\x78"  # no zlib header
    with pytest.raises(zlib.error):
        zlib.decompress(data)  # header-expecting decoder rejects it
    # and plain zlib.compress output is NOT valid raw DEFLATE
    with pytest.raises(zlib.error):
        zlib.decompress(zlib.compress(b"\x00" * 24), wbits=-15)


def test_size_check():
    data = writer.encode_grid(np.ones((3, 4)))
    with pytest.raises(ValueError):
        writer.decode_grid(data, 5, 3)


def test_overflow_rejected():
    with pytest.raises(ValueError):
        writer.encode_grid(np.array([[70000.0]]))


def test_write_grid_is_immutable(tmp_path):
    assert writer.write_grid(tmp_path, "gfs", "2026120100", "t2m", 0, np.zeros((3, 4)))
    p = writer.grid_path(tmp_path, "gfs", "2026120100", "t2m", 0)
    assert p.as_posix().endswith("v3/gfs/2026120100/t2m/f000.bin")
    before = p.read_bytes()
    assert not writer.write_grid(tmp_path, "gfs", "2026120100", "t2m", 0, np.ones((3, 4)))
    assert p.read_bytes() == before


def _publish(tmp_path, run, complete=True):
    entry = writer.RunEntry(run=run, complete=complete, steps=[0])
    writer.write_grid(tmp_path, "gfs", run, "t2m", 0, np.zeros((3, 4)))
    return writer.publish_run(tmp_path, "gfs", GRID, FIELDS, entry)


def test_manifest_sort_cap_and_retention(tmp_path):
    runs = [f"202612{d:02d}00" for d in range(1, 9)]
    for r in runs:
        _publish(tmp_path, r)
    m = json.loads(writer.manifest_path(tmp_path).read_text())
    kept = [r["run"] for r in m["models"]["gfs"]["runs"]]
    assert kept == sorted(runs, reverse=True)[:6]
    assert m["format_version"] == 3 and "period_hours" not in m["models"]["gfs"]["runs"][0] and m["fields"]["t2m"]["models"] == ["gfs"]
    for r in runs[:2]:
        assert not (tmp_path / "v3" / "gfs" / r).exists()
    for r in runs[2:]:
        assert (tmp_path / "v3" / "gfs" / r).exists()
    assert not list((tmp_path / "v3").glob(".manifest.json.tmp"))


def test_republish_replaces_entry(tmp_path):
    _publish(tmp_path, "2026120100", complete=False)
    _publish(tmp_path, "2026120100", complete=True)
    runs = writer.load_manifest(tmp_path)["models"]["gfs"]["runs"]
    assert len(runs) == 1 and runs[0]["complete"] is True


def test_older_run_than_kept_window_is_evicted_immediately(tmp_path):
    for d in range(2, 8):
        _publish(tmp_path, f"202612{d:02d}00")
    evicted = _publish(tmp_path, "2026120100")
    assert evicted == ["2026120100"]
    assert not (tmp_path / "v3" / "gfs" / "2026120100").exists()
