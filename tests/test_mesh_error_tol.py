"""#170: Triangle4XP can split by measured height error (mesh_error_tol).

The curvature test took the largest curvature anywhere in a triangle's
bounding box times its longest edge squared, a stand-in for how far the
triangle is from the terrain. With mesh_error_tol (an optional last
argument) it measures that: the largest |DEM - plane| over the DEM samples
inside the triangle, the worst triangles first. Same inputs and 15 M cap,
with #169: +47+011 RMSE vs the DEM 1.80 -> 1.64 m, +64-052 0.78 -> 0.71.
"""
import os
import subprocess

import numpy
import pytest

import O4_Cfg_Vars as CFGV

_TRIANGLE4XP = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "Utils", "win", "Triangle4XP.exe")
N = 401
M_PER_DEG = 111319.0   # one frame unit, both axes (a metric frame, #169)


def test_setting_defaults_to_the_curvature_test():
    v = CFGV.cfg_vars["mesh_error_tol"]
    assert v["type"] is float and v["default"] == 0.0
    assert "mesh_error_tol" in CFGV.list_mesh_vars


def _tile(tmp_path):
    """A 1 x 1 tile, a 400 m hill and a ridge, 5 x 5 interior nodes."""
    (y, x) = numpy.mgrid[0:N, 0:N] / (N - 1)
    y = 1 - y
    alt = (400 * numpy.exp(-((x - 0.4) ** 2 + (y - 0.6) ** 2) / 0.01)
           + 150 * numpy.exp(-((x - y) ** 2) / 0.002))
    alt.astype(numpy.float32).tofile(tmp_path / "t.alt")
    numpy.ones((1001, 1001), dtype=numpy.float32).tofile(tmp_path / "t.weight")
    # The border as real tiles have it, many vertices (the texture grid):
    # -Y puts no point on a boundary edge, so a bare square's sides could
    # never follow the terrain.
    k = 64
    border = ([(i / k, 0) for i in range(k)] + [(1, i / k) for i in range(k)]
              + [(1 - i / k, 1) for i in range(k)]
              + [(0, 1 - i / k) for i in range(k)])
    pts = border + [(i / 6, j / 6) for i in range(1, 6) for j in range(1, 6)]
    nb = len(border)
    segs = [f"{i + 1} {i + 1} {(i + 1) % nb + 1} 0" for i in range(nb)]
    (tmp_path / "t.node").write_text("\n".join(
        [f"{len(pts)} 2 1 0"]
        + [f"{n + 1} {a} {b} 0" for (n, (a, b)) in enumerate(pts)]) + "\n")
    (tmp_path / "t.poly").write_text("\n".join(
        ["0 2 1 0", f"{nb} 1"] + segs + ["0", "0"]) + "\n")
    return alt


def _run(tmp_path, extra, budget="1000000", ct="1000"):
    for f in ("t.1.node", "t.1.ele"):
        if (tmp_path / f).exists():
            (tmp_path / f).unlink()
    cmd = [_TRIANGLE4XP, "-pq10AuYBQS" + budget, f"{M_PER_DEG}", f"{M_PER_DEG}",
           str(N), str(N), "0", "0", "1", "1", "-32768", ct,
           str(tmp_path / "t.alt"), str(tmp_path / "t.weight"),
           str(tmp_path / "t.poly")] + extra
    out = subprocess.run(cmd, capture_output=True, text=True, check=True)
    lines = (tmp_path / "t.1.node").read_text().splitlines()
    n = int(lines[0].split()[0])
    v = numpy.array([[float(f) for f in line.split()[1:4]]
                     for line in lines[1:n + 1]])
    ele = (tmp_path / "t.1.ele").read_text().splitlines()
    t = numpy.array([[int(f) - 1 for f in line.split()[1:4]]
                     for line in ele[1:int(ele[0].split()[0]) + 1]])
    return v, t, out.stdout


def _max_error(v, t, alt, margin=0.0):
    """Largest |DEM - mesh| over the DEM samples (the test's own measure),
    those within margin of the tile border left out."""
    (y, x) = numpy.mgrid[0:N, 0:N] / (N - 1)
    keep = ((x >= margin) & (x <= 1 - margin) & (y >= margin)
            & (y <= 1 - margin)).ravel()
    px, py = x.ravel()[keep], (1 - y).ravel()[keep]
    z = alt.ravel().astype(numpy.float64)[keep]
    worst = 0.0
    for (a, b, c) in t:
        (ax, ay, za), (bx, by, zb), (cx, cy, zc) = v[a], v[b], v[c]
        det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        m = ((px >= min(ax, bx, cx)) & (px <= max(ax, bx, cx))
             & (py >= min(ay, by, cy)) & (py <= max(ay, by, cy)))
        if not det or not m.any():
            continue
        l0 = ((by - cy) * (px[m] - cx) + (cx - bx) * (py[m] - cy)) / det
        l1 = ((cy - ay) * (px[m] - cx) + (ax - cx) * (py[m] - cy)) / det
        l2 = 1 - l0 - l1
        inside = (l0 >= -1e-12) & (l1 >= -1e-12) & (l2 >= -1e-12)
        e = numpy.abs(z[m][inside] - (l0 * za + l1 * zb + l2 * zc)[inside])
        if len(e):
            worst = max(worst, float(e.max()))
    return worst


@pytest.mark.skipif(not os.path.isfile(_TRIANGLE4XP), reason="Windows tool")
def test_error_tolerance_is_met_uncapped(tmp_path):
    alt = _tile(tmp_path)
    # ct 1000: the curvature test alone would not refine at all
    (v0, t0, out0) = _run(tmp_path, [])
    (v, t, out) = _run(tmp_path, ["2"])
    assert "measured height error, tolerance 2 m" in out
    assert "measured" not in out0
    assert len(v) > 10 * len(v0)
    # -Y: no point on a boundary edge, so the triangles along the border
    # (edges 1/64 long here) can miss it; inside, the tolerance holds
    assert _max_error(v, t, alt, margin=1 / 32) <= 2.0 + 1e-3
    assert _max_error(v, t, alt) < 5
    assert _max_error(v0, t0, alt) > 20


@pytest.mark.skipif(not os.path.isfile(_TRIANGLE4XP), reason="Windows tool")
def test_zero_tolerance_is_the_curvature_test(tmp_path):
    _tile(tmp_path)
    (v0, t0, _) = _run(tmp_path, [], ct="0.5")
    (v1, t1, _) = _run(tmp_path, ["0"], ct="0.5")
    assert (v0 == v1).all() and (t0 == t1).all()


@pytest.mark.skipif(not os.path.isfile(_TRIANGLE4XP), reason="Windows tool")
def test_capped_budget_goes_to_the_largest_errors(tmp_path):
    alt = _tile(tmp_path)
    # the same small budget: the error test leaves a smaller worst error
    (vc, tc, _) = _run(tmp_path, [], budget="300", ct="0.01")
    (ve, te, _) = _run(tmp_path, ["0.01"], budget="300")
    assert abs(len(vc) - len(ve)) < 30
    assert _max_error(ve, te, alt) < 0.8 * _max_error(vc, tc, alt)
