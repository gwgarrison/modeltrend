"""Decode the tiny real-GRIB fixtures in spec/fixtures/grib/."""

from pathlib import Path

import numpy as np
import pytest

from pipeline.decode import StepMessages, read_messages, to_spec_units
from pipeline.regrid import SPEC_GRIDS, LambertRegridder
from pipeline.run import Deriver
from pipeline.sources import MODELS

GRIB = Path(__file__).resolve().parents[2] / "spec" / "fixtures" / "grib"


def step(name: str, fhr: int) -> StepMessages:
    return StepMessages(read_messages(GRIB / name), fhr)


def test_gfs_duplicate_running_total_is_accepted():
    sm = step("gfs_f006.grib2", 6)
    assert sum(m.short_name == "tp" for m in sm.msgs) == 2
    tp = sm.running_total("tp")
    assert (tp.start, tp.end, tp.step_type) == (0, 6, "accum")


def test_gfs_duplicates_that_disagree_are_rejected():
    sm = step("gfs_f006.grib2", 6)
    dupes = [m for m in sm.msgs if m.short_name == "tp"]
    dupes[1].values = dupes[1].values + 1.0
    with pytest.raises(ValueError):
        sm.running_total("tp")


def test_gfs_running_total_not_bucket():
    sm = step("gfs_f009.grib2", 9)
    assert {(m.start, m.end) for m in sm.msgs if m.short_name == "tp"} == {(0, 9), (6, 9)}
    assert sm.running_total("tp").start == 0
    cs = sm.bucket_average("csnow")
    assert (cs.start, cs.end) == (6, 9)


def test_gfs_day_labelled_total_decodes_in_hours():
    sm = step("gfs_f120.grib2", 120)  # idx says "0-5 day acc"
    tp = sm.running_total("tp")
    assert (tp.start, tp.end) == (0, 120)
    assert np.nanmax(to_spec_units(tp)) > 0


def test_gfs_units():
    sm = step("gfs_f006.grib2", 6)
    t = sm.instant("2t", 2)
    np.testing.assert_allclose(to_spec_units(t), t.values - 273.15)
    z = to_spec_units(sm.instant("gh", 500))
    assert 500 < np.nanmean(z) < 600  # dam
    assert sm.instant("refc").units == "dB"
    g = sm.msgs[0].grid
    assert g["gridType"] == "regular_ll" and g["Ni"] == 6 and g["Nj"] == 5


def test_missing_message_raises_keyerror():
    with pytest.raises(KeyError):
        step("gfs_f120.grib2", 120).instant("2t", 2)


def test_ecmwf_metres_to_mm_and_dam():
    sm = step("ecmwf_f150.grib2", 150)
    tp = sm.running_total("tp")
    assert tp.units == "m"
    np.testing.assert_allclose(to_spec_units(tp), tp.values * 1000)
    sf = sm.running_total("sf")
    np.testing.assert_allclose(to_spec_units(sf), sf.values * 1000)
    assert 500 < np.nanmean(to_spec_units(sm.instant("gh", 500))) < 600


def test_hrrr_lambert_geometry():
    sm = step("hrrr_f002.grib2", 2)
    tp = sm.running_total("tp")
    assert (tp.start, tp.end) == (0, 2)  # not the 1-2 h bucket
    g = tp.grid
    assert g["gridType"] == "lambert" and (g["Nx"], g["Ny"]) == (6, 5)
    rg = LambertRegridder(g, SPEC_GRIDS["hrrr"])
    fi, fj = rg.fractional_index(g["longitudeOfFirstGridPointInDegrees"] - 360,
                                 g["latitudeOfFirstGridPointInDegrees"])
    assert abs(fi) < 1e-6 and abs(fj) < 1e-6


def test_gfs_deriver_on_real_messages():
    d = Deriver(MODELS["gfs"])
    d.regrid = lambda v: v  # fixtures are tiny crops; skip the spec-grid crop
    f6, s6 = d(step("gfs_f006.grib2", 6), None)
    assert set(f6) == {"t2m", "z500", "refc", "gust"}  # no period fields without a previous step
    f9_sm = step("gfs_f009.grib2", 9)
    # gfs_f009 fixture only carries 2t/tp/csnow; borrow the f006 instants so the deriver can run
    f9_sm.msgs += [m for m in step("gfs_f006.grib2", 6).msgs if m.short_name in ("gh", "refc", "gust")]
    for m in f9_sm.msgs:
        if m.step_type == "instant":
            m.start = m.end = 9
    f9, s9 = d(f9_sm, s6)
    np.testing.assert_allclose(f9["apcp"],
                               np.maximum(0, to_spec_units(f9_sm.running_total("tp")) - s6.tp))
    assert np.all((f9["snow10"] >= 0) & (f9["snow10"] <= f9["apcp"] + 1e-9))
    assert s9.cs_bucket == 6


def _ecmwf_step(fhr: int, tp_m: np.ndarray, sf_m: np.ndarray) -> StepMessages:
    from pipeline.decode import Msg
    z = np.zeros(tp_m.shape)
    msgs = [Msg("2t", "heightAboveGround", 2, "instant", fhr, fhr, "K", z + 273.15, {}),
            Msg("gh", "isobaricInhPa", 500, "instant", fhr, fhr, "gpm", z + 5500, {}),
            Msg("tp", "surface", 0, "accum", 0, fhr, "m", tp_m, {}),
            Msg("sf", "surface", 0, "accum", 0, fhr, "m of water equivalent", sf_m, {})]
    return StepMessages(msgs, fhr)


def test_deriver_writes_monotone_totals_since_init():
    """Spec v3 §5: accum fields = running sum of clamped periods; never decrease."""
    d = Deriver(MODELS["ecmwf"])
    d.regrid = lambda v: v
    # running totals in metres; the 3rd step dips slightly (packing noise) at one point
    tp = [np.array([[0.0, 0.0, np.nan]]), np.array([[0.002, 0.0, np.nan]]),
          np.array([[0.0019999, 0.001, np.nan]]), np.array([[0.005, 0.001, np.nan]])]
    sf = [t * 0.5 for t in tp]
    out, state, acc = [], None, []
    for k, fhr in enumerate((0, 3, 6, 9)):
        fields, state = d(_ecmwf_step(fhr, tp[k], sf[k]), state)
        out.append(fields)
    assert "apcp" not in out[0] and "snow10" not in out[0]  # no file at steps[0] (spec §1)
    a = [o["apcp"] for o in out[1:]]
    np.testing.assert_allclose(a[0][0, :2], [2.0, 0.0])
    np.testing.assert_allclose(a[1][0, :2], [2.0, 1.0])  # dip clamped: total holds at 2.0
    np.testing.assert_allclose(a[2][0, :2], [5.0, 1.0], atol=1e-3)  # +0.0001 from the clamped dip
    assert all(np.isnan(x[0, 2]) for x in a)
    assert all((b[0, :2] >= p[0, :2]).all() for p, b in zip(a, a[1:]))
    np.testing.assert_allclose(out[3]["snow10"][0, :2], [2.5, 0.5], atol=1e-3)
