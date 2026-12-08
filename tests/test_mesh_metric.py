"""#169: Triangle4XP meshes in a metric frame.

It used to triangulate tile-local degrees as they are, so in metres every
triangle came out stretched north-south by 1/cos(lat) (1.48 on +47+011,
2.9 at 70N). build_mesh now gives it longitudes times cos(mid latitude)
and scales its output back.
"""
import math
import os
import subprocess

import numpy
import pytest

import O4_Mesh_Utils as MESH


NODE = "4 2 1 0\n1 0.000000000 0.000000000 0\n2 1.0 0 5\n# c\n3 1 1 0\n4 0.25 1 7\n"
POLY = ("0 2 1 0\n\n4 1\n1 1 2 0\n2 2 3 0\n3 3 4 0\n4 4 1 0\n\n"
        "1\n1 0.5 0.5\n\n2\n1 0.25 0.1 1\n2 0.75 0.9 4\n")


def _cols(text):
    return [line.split() for line in text.splitlines()]


def test_scale_node_text_scales_x_only():
    out = _cols(MESH.scale_node_text(NODE, 0.5))
    assert out[0] == ["4", "2", "1", "0"]
    assert [float(r[1]) for r in out[1:]] == [0, 0.5, 0.5, 0.125]
    assert [r[2] for r in out[1:]] == ["0.000000000", "0", "1", "1"]
    assert [r[3] for r in out[1:]] == ["0", "5", "0", "7"]


def test_scale_poly_text_scales_holes_and_seeds_not_segments():
    out = _cols(MESH.scale_poly_text(POLY, 0.5))
    assert out[0] == ["0", "2", "1", "0"]
    assert out[1] == ["4", "1"]
    assert out[2:6] == [["1", "1", "2", "0"], ["2", "2", "3", "0"],
                        ["3", "3", "4", "0"], ["4", "4", "1", "0"]]
    assert out[6] == ["1"] and float(out[7][1]) == 0.25 and out[7][2] == "0.5"
    assert out[8] == ["2"]
    assert [float(r[1]) for r in out[9:]] == [0.125, 0.375]
    assert [r[3] for r in out[9:]] == ["1", "4"]


def test_scale_poly_round_trip():
    k = math.cos(math.radians(64.5))
    back = MESH.scale_poly_text(MESH.scale_poly_text(POLY, k), 1 / k)
    for (a, b) in zip(_cols(back), _cols(MESH.scale_poly_text(POLY, 1))):
        assert len(a) == len(b)
        for (u, v) in zip(a, b):
            assert float(u) == pytest.approx(float(v), abs=1e-15)


def test_poly_without_regions():
    poly = "0 2 1 0\n1 1\n1 1 2 0\n0\n"
    assert _cols(MESH.scale_poly_text(poly, 0.3)) == [
        ["0", "2", "1", "0"], ["1", "1"], ["1", "1", "2", "0"], ["0"]]


def test_weight_map_seen_from_the_metric_frame():
    w = numpy.tile(numpy.arange(1001, dtype=numpy.float32), (1001, 1))
    k = 0.5
    ws = MESH.scale_weight_map(w, k)
    assert ws.shape == (1001, 1001) and ws.flags["C_CONTIGUOUS"]
    # Triangle4XP reads column round(1000 x'), x' = k x: x = 0.3 -> col 150
    assert ws[7, 150] == w[7, 300]
    assert ws[0, 500] == w[0, 1000]
    assert ws[0, 1000] == 1000          # past the tile: the border value


def test_unscale_restores_input_and_snaps_to_grid_lines():
    k = math.cos(math.radians(70.5))
    input_x = numpy.array([0.0, 1.0, 1 / 3, 0.123456789])
    added = numpy.array([1 / 3, 0.5, 1.0, 0.123456789 + 1e-6])
    scaled = numpy.r_[input_x, added] * k
    x = MESH.unscale_x(scaled, k, input_x)
    assert list(x[:4]) == list(input_x)       # bit for bit
    assert x[4] == 1 / 3                      # on a grid line: snapped
    assert x[5] == pytest.approx(0.5, abs=1e-15)
    assert x[6] == 1.0
    assert x[7] == pytest.approx(0.123456789 + 1e-6, abs=1e-15)  # not snapped


def test_unscale_clips_to_the_tile():
    k = 0.4
    x = MESH.unscale_x(numpy.array([0.0, k * (1 + 1e-12)]), k,
                       numpy.array([0.0]))
    assert x[1] == 1.0


# ---- with the bundled Triangle4XP.exe ---------------------------------------

_TRIANGLE4XP = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "Utils", "win", "Triangle4XP.exe")
LAT = 70
CT = "0.1"
LAT_TO_M = math.pi * 6378137 / 180


def _hill_tile(tmp_path):
    """A 1 x 1 tile with a round 1000 m hill and a north-south segment
    (x = 0.5) through it, like a texture grid line."""
    n = 401
    (y, x) = numpy.mgrid[0:n, 0:n] / (n - 1)
    y = 1 - y                      # row 0 is the north edge
    k = math.cos(math.radians(LAT + 0.5))
    # round in metres: x distances shrink by k
    alt = 1000 * numpy.exp(-(((x - 0.5) * k) ** 2 + (y - 0.5) ** 2) / 0.002)
    alt.astype(numpy.float32).tofile(tmp_path / "t.alt")
    numpy.ones((1001, 1001), dtype=numpy.float32).tofile(tmp_path / "t.weight")
    pts = [(0, 0), (1, 0), (1, 1), (0, 1), (0.5, 0.2), (0.5, 0.8)] + [
        (i / 6, j / 6) for i in range(1, 6) for j in range(1, 6) if i != 3]
    (tmp_path / "t.node").write_text("\n".join(
        [f"{len(pts)} 2 1 0"]
        + [f"{i + 1} {a:.9f} {b:.9f} 0" for (i, (a, b)) in enumerate(pts)]) + "\n")
    (tmp_path / "t.poly").write_text("\n".join(
        ["0 2 1 0", "5 1", "1 1 2 0", "2 2 3 0", "3 3 4 0", "4 4 1 0",
         "5 5 6 0", "0", "0"]) + "\n")
    return n, len(pts)


def _mesh(tmp_path, metric):
    n, n_in = _hill_tile(tmp_path)
    k = math.cos(math.radians(LAT + 0.5))
    if metric:
        (tmp_path / "m.node").write_text(
            MESH.scale_node_text((tmp_path / "t.node").read_text(), k))
        (tmp_path / "m.poly").write_text(
            MESH.scale_poly_text((tmp_path / "t.poly").read_text(), k))
        w = numpy.fromfile(tmp_path / "t.weight", dtype=numpy.float32)
        MESH.scale_weight_map(w.reshape(1001, 1001), k).tofile(
            tmp_path / "t.weight")
        (scalx, xs, poly) = (LAT_TO_M, k, "m.poly")
    else:
        (scalx, xs, poly) = (LAT_TO_M * math.cos(math.radians(LAT)), 1, "t.poly")
    cmd = [_TRIANGLE4XP, "-pq10AuYBQS3000", f"{scalx:.9g}", f"{LAT_TO_M:.9g}",
           str(n), str(n), "0", "0", f"{xs:.17g}", "1", "-32768", CT,
           str(tmp_path / "t.alt"), str(tmp_path / "t.weight"),
           str(tmp_path / poly)]
    subprocess.run(cmd, capture_output=True, check=True)
    lines = (tmp_path / (poly[0] + ".1.node")).read_text().splitlines()
    m = int(lines[0].split()[0])
    v = numpy.array([[float(f) for f in line.split()[1:4]]
                     for line in lines[1:m + 1]])
    ele = (tmp_path / (poly[0] + ".1.ele")).read_text().splitlines()
    t = numpy.array([[int(f) - 1 for f in line.split()[1:4]]
                     for line in ele[1:int(ele[0].split()[0]) + 1]])
    if metric:
        input_x = MESH.read_node_x(tmp_path / "t.node")
        v[:, 0] = MESH.unscale_x(v[:, 0], k, input_x)
    return v, t, n_in, k


def _stretch(v, t, k):
    """Median N-S over E-W spread, in metres, of the triangles the hill
    refined (the flat rest keeps the input layout's big triangles)."""
    X = v[t, 0] * k
    Y = v[t, 1]
    near = numpy.hypot(X.mean(1) - 0.5 * k, Y.mean(1) - 0.5) < 0.08
    dx = X - X.mean(1, keepdims=True)
    dy = Y - Y.mean(1, keepdims=True)
    r = numpy.sqrt((dy ** 2).sum(1) / (dx ** 2).sum(1))
    assert near.sum() > 100
    return float(numpy.median(r[near]))


@pytest.mark.skipif(not os.path.isfile(_TRIANGLE4XP), reason="Windows tool")
def test_metric_frame_makes_triangles_round(tmp_path):
    (tmp_path / "deg").mkdir()
    (tmp_path / "met").mkdir()
    (vd, td, _, k) = _mesh(tmp_path / "deg", False)
    (vm, tm, n_in, _) = _mesh(tmp_path / "met", True)
    assert _stretch(vd, td, k) > 2.5      # 1/cos(70.5) = 2.99
    assert _stretch(vm, tm, k) < 1.15
    # the input vertices exactly, every vertex in the tile
    pts = numpy.array([[float(f) for f in line.split()[1:3]] for line in
                       (tmp_path / "met" / "t.node").read_text().splitlines()[1:]])
    assert (vm[:n_in, :2] == pts).all()
    assert vm[:, 0].min() >= 0 and vm[:, 0].max() <= 1
    # points added on the x = 0.5 segment are exactly on it
    on_seg = (numpy.abs(vm[:, 0] - 0.5) < 1e-9) & (vm[:, 1] > 0.2) & (vm[:, 1] < 0.8)
    assert on_seg.sum() >= 3
    assert (vm[on_seg, 0] == 0.5).all()
    # altitudes came from the right place: the hill top is at the centre
    top = vm[numpy.argmax(vm[:, 2])]
    assert abs(top[0] - 0.5) < 0.02 and abs(top[1] - 0.5) < 0.02
