import numpy as np
import pytest

from pipeline import deaccum


def test_period_from_running_and_clamp():
    a_prev = np.array([0.0, 5.0, 5.0, np.nan])
    a_t = np.array([1.0, 5.0, 4.9, 2.0])
    p = deaccum.period_from_running(a_t, a_prev)
    np.testing.assert_allclose(p[:3], [1.0, 0.0, 0.0])
    assert np.isnan(p[3])


def test_big_negative_warns_and_clamps(caplog):
    p = deaccum.period_from_running(np.array([1.0]), np.array([3.0]), "x")
    assert p[0] == 0.0
    assert "below" in caplog.text


def test_window_sum_equals_running_difference():
    """Summing periods over [ws, v] == A(v) - A(ws): the property the app relies on (spec §5)."""
    rng = np.random.default_rng(0)
    steps = list(range(0, 121)) + list(range(123, 169, 3))
    running = np.cumsum(np.r_[0, rng.gamma(0.3, 1.0, len(steps) - 1)])
    periods = {steps[k]: deaccum.period_from_running(running[k], running[k - 1]) for k in range(1, len(steps))}
    ws, v = 18, 141
    total = sum(p for s, p in periods.items() if ws < s <= v)
    np.testing.assert_allclose(total, running[steps.index(v)] - running[steps.index(ws)])


def _gfs_bucket_start(t: int) -> int:
    return 6 * ((t - 1) // 6)


def _gfs_bucket_averages(hourly_frac: np.ndarray, steps: list[int]) -> dict[int, float]:
    """Build what GFS publishes: average of the true hourly fraction over [bucket_start, t]."""
    return {t: hourly_frac[_gfs_bucket_start(t):t].mean() for t in steps if t > 0}


@pytest.mark.parametrize("steps", [list(range(0, 13)),                       # hourly incl. 6 h reset
                                   list(range(114, 121)) + [123, 126, 129, 132]])  # 3-hourly after f120
def test_csnow_deaverage_recovers_true_period_mean(steps):
    rng = np.random.default_rng(1)
    hourly = rng.random(200)
    avgs = _gfs_bucket_averages(hourly, steps)
    for tp, t in zip(steps, steps[1:]):
        b = _gfs_bucket_start(t)
        got = deaccum.csnow_period_fraction(
            avgs[t], b, t, avgs.get(tp), _gfs_bucket_start(tp) if tp > 0 else None, tp)
        np.testing.assert_allclose(got, hourly[tp:t].mean(), rtol=1e-12)


def test_csnow_fraction_clamped_and_inconsistent_bucket_rejected():
    # rounding in published averages can push de-averaged values slightly outside [0, 1]
    got = deaccum.csnow_period_fraction(np.array([0.0]), 0, 3, np.array([0.01]), 0, 2)
    assert got[0] == 0.0
    with pytest.raises(ValueError):
        deaccum.csnow_period_fraction(np.array([0.5]), 6, 9, np.array([0.5]), 0, 5)  # period crosses reset
    with pytest.raises(ValueError):
        deaccum.csnow_period_fraction(np.array([0.5]), 6, 9, np.array([0.5]), 0, 7)  # wrong prev bucket


def test_snow10():
    np.testing.assert_allclose(deaccum.snow10_from_precip(np.array([10.0, 4.0]), np.array([1.0, 0.5])), [10.0, 2.0])
    np.testing.assert_allclose(deaccum.endpoint_snow_fraction(np.array([0, 1, 1]), np.array([0, 0, 1])), [0, .5, 1])
    # ECMWF: 2 mm -> 5 mm SWE running total = 3 mm SWE in the period = 3 cm at 10:1
    np.testing.assert_allclose(deaccum.snow10_from_swe_mm(np.array([5.0]), np.array([2.0])), [3.0])
