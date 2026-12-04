import numpy as np
import pytest

from pipeline.regrid import SPEC_GRIDS, LambertRegridder, LatLonCropper, target_lonlat

HRRR_LIKE = {
    "gridType": "lambert", "LaDInDegrees": 38.5, "LoVInDegrees": 262.5,
    "Latin1InDegrees": 38.5, "Latin2InDegrees": 38.5, "jScansPositively": 1, "iScansNegatively": 0,
    "shapeOfTheEarth": 6, "radius": 6371229,
}


def _lambert(nx, ny, dx, lat0, lon0):
    return {**HRRR_LIKE, "Nx": nx, "Ny": ny, "DxInMetres": dx, "DyInMetres": dx,
            "latitudeOfFirstGridPointInDegrees": lat0, "longitudeOfFirstGridPointInDegrees": lon0}


def test_lambert_bilinear_is_exact_for_linear_field():
    # Coarse 30 km grid with the real HRRR SW corner, big enough to cover most of CONUS
    grid = _lambert(nx=180, ny=106, dx=30000.0, lat0=21.138123, lon0=237.280472)
    rg = LambertRegridder(grid, SPEC_GRIDS["hrrr"])
    j, i = np.mgrid[0:grid["Ny"], 0:grid["Nx"]]
    native = 3.0 * i - 2.0 * j + 7.0  # linear in native (x, y)
    out = rg(native)
    tlon, tlat = target_lonlat(SPEC_GRIDS["hrrr"])
    fi, fj = rg.fractional_index(*np.meshgrid(tlon, tlat))
    expected = 3.0 * fi - 2.0 * fj + 7.0
    ok = ~np.isnan(out)
    assert ok.mean() > 0.5
    np.testing.assert_allclose(out[ok], expected[ok], atol=1e-9)
    # NaN exactly where the target falls outside the native grid
    inside = (fi >= 0) & (fi <= grid["Nx"] - 1) & (fj >= 0) & (fj <= grid["Ny"] - 1)
    np.testing.assert_array_equal(ok, inside)


def test_lambert_corner_maps_to_index_zero():
    grid = _lambert(nx=10, ny=10, dx=3000.0, lat0=21.138123, lon0=237.280472)
    rg = LambertRegridder(grid, SPEC_GRIDS["hrrr"])
    fi, fj = rg.fractional_index(237.280472 - 360, 21.138123)
    assert abs(fi) < 1e-6 and abs(fj) < 1e-6


def test_lambert_rejects_unknown_earth():
    with pytest.raises(ValueError):
        LambertRegridder({**_lambert(10, 10, 3000.0, 21.0, 237.0), "shapeOfTheEarth": 2}, SPEC_GRIDS["hrrr"])


@pytest.mark.parametrize("lon_first", [0.0, 180.0])  # GFS starts at 0°E, ECMWF at 180°
def test_latlon_crop_orientation_and_wrap(lon_first):
    grid = {"gridType": "regular_ll", "Ni": 1440, "Nj": 721, "iDirectionIncrementInDegrees": 0.25,
            "jDirectionIncrementInDegrees": 0.25, "latitudeOfFirstGridPointInDegrees": 90.0,
            "longitudeOfFirstGridPointInDegrees": lon_first, "latitudeOfLastGridPointInDegrees": -90.0,
            "jScansPositively": 0, "iScansNegatively": 0}
    lon = (lon_first + np.arange(1440) * 0.25 + 180) % 360 - 180
    lat = 90 - np.arange(721) * 0.25
    native = lat[:, None] * 1000 + lon[None, :]
    out = LatLonCropper(grid, SPEC_GRIDS["gfs"])(native)
    assert out.shape == (117, 241)
    assert out[0, 0] == 51 * 1000 - 126        # row 0 = north, col 0 = west
    assert out[-1, -1] == 22 * 1000 - 66
    assert out[0, -1] == 51 * 1000 - 66


def test_latlon_crop_rejects_misaligned_grid():
    grid = {"gridType": "regular_ll", "Ni": 3600, "Nj": 1801, "iDirectionIncrementInDegrees": 0.1,
            "jDirectionIncrementInDegrees": 0.1, "latitudeOfFirstGridPointInDegrees": 90.0,
            "longitudeOfFirstGridPointInDegrees": 0.05, "latitudeOfLastGridPointInDegrees": -90.0,
            "jScansPositively": 0, "iScansNegatively": 0}
    with pytest.raises(ValueError):
        LatLonCropper(grid, SPEC_GRIDS["gfs"])
