"""Accumulated-from-init -> period amounts (spec §5), and 10:1 snow (spec §4).

All functions are pure numpy so they can be tested on synthetic arrays.
"""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)

NEG_TOLERANCE_MM = 0.5  # negatives smaller than this are packing noise; clamp silently


def period_from_running(a_t: np.ndarray, a_prev: np.ndarray, what: str = "") -> np.ndarray:
    """Period amount = running_total[t] - running_total[t_prev], tiny negatives clamped to 0."""
    p = np.asarray(a_t, dtype=np.float64) - np.asarray(a_prev, dtype=np.float64)
    with np.errstate(invalid="ignore"):
        big_neg = p < -NEG_TOLERANCE_MM
        if big_neg.any():
            log.warning("%s: %d points below -%.1f (min %.3f); clamping to 0",
                        what, int(big_neg.sum()), NEG_TOLERANCE_MM, float(np.nanmin(p)))
        return np.where(p < 0, 0.0, p)


def csnow_period_fraction(avg_t: np.ndarray, bucket_start_t: int, t: int,
                          avg_prev: np.ndarray | None, bucket_start_prev: int | None, t_prev: int) -> np.ndarray:
    """Mean categorical-snow fraction over (t_prev, t] from GFS bucket averages.

    GFS publishes CSNOW as an average over [bucket_start, t] ("6-9 hour ave"), with
    buckets resetting every 6 h. Two cases:
      - the bucket starts at t_prev: the bucket average *is* the period average;
      - t_prev is inside the same bucket: de-average,
          (avg[b,t]*(t-b) - avg[b,t_prev]*(t_prev-b)) / (t - t_prev).
    """
    b = bucket_start_t
    if not (b <= t_prev < t):
        raise ValueError(f"bucket {b}-{t} does not cover period {t_prev}-{t}")
    if b == t_prev:
        frac = np.asarray(avg_t, dtype=np.float64)
    else:
        if avg_prev is None or bucket_start_prev != b:
            raise ValueError(f"previous step {t_prev} is in bucket {bucket_start_prev}, expected {b}")
        frac = (np.asarray(avg_t, np.float64) * (t - b)
                - np.asarray(avg_prev, np.float64) * (t_prev - b)) / (t - t_prev)
    return np.clip(frac, 0.0, 1.0)


def endpoint_snow_fraction(cs_prev: np.ndarray, cs_t: np.ndarray) -> np.ndarray:
    """HRRR: CSNOW is instantaneous only; use the mean of the period's two endpoints."""
    return np.clip((np.asarray(cs_prev, np.float64) + np.asarray(cs_t, np.float64)) / 2.0, 0.0, 1.0)


def snow10_from_precip(apcp_mm: np.ndarray, snow_fraction: np.ndarray) -> np.ndarray:
    """10:1 snow in cm from liquid precip in mm: 1 mm liquid -> 10 mm snow = 1 cm."""
    return np.asarray(apcp_mm, np.float64) * np.asarray(snow_fraction, np.float64)


def snow10_from_swe_mm(sf_t_mm: np.ndarray, sf_prev_mm: np.ndarray, what: str = "") -> np.ndarray:
    """ECMWF: `sf` snowfall water equivalent (decoded to mm), accumulated from init.

    10:1 -> cm of snow = mm of SWE, so the period SWE in mm *is* snow10 in cm.
    """
    return period_from_running(sf_t_mm, sf_prev_mm, what)
