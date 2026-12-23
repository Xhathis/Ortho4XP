"""#157: step 3 checks the DSF it built for the faults that once reached
built tiles without any error (#146 UVs, #155 hubs, missing files)."""
import os
import struct

import numpy
import pytest

import O4_Cfg_Vars as CFGV
import O4_File_Names as FNAMES
import O4_Tile_Check as TCHECK
import O4_Tile_Utils as TILE
import O4_UI_Utils as UI

LAT, LON = 55, 12
ZL = 16


# --- a minimal DSF writer ----------------------------------------------------
def _atom(name, body):
    return name[::-1] + struct.pack("<I", len(body) + 8) + body


def _quantize(vals, scale, off):
    raw = numpy.round((numpy.asarray(vals, float) - off) / scale * 65535)
    raw = numpy.clip(raw, 0, 65535).astype("<u2")
    return raw, raw / 65535.0 * scale + off


def write_dsf(path, terrains, pool, patches, xy_scal=((1.0, LON), (1.0, LAT))):
    """pool: (n, 9) float rows lon, lat, elev, nx, ny, u, v, u2, v2;
    patches: list of (terrain index, flag, triangles as index triples);
    xy_scal: (scale, offset) of the lon and lat planes."""
    pool = numpy.asarray(pool, float)
    (n, planes) = pool.shape
    scal = list(xy_scal) + [(0.0, 0.0), (2.0, -1.0), (2.0, -1.0)]
    scal += [(1.0, 0.0)] * (planes - 5)
    body = struct.pack("<IB", n, planes)
    for p in range(planes):
        (scale, off) = scal[p]
        raw = (numpy.round(pool[:, p]).astype("<u2") if scale == 0
               else _quantize(pool[:, p], scale, off)[0])
        body += b"\x00" + raw.tobytes()
    geod = _atom(b"POOL", body) + _atom(
        b"SCAL", numpy.array(scal, "<f4").tobytes())
    tert = "".join(t + "\0" for t in terrains).encode("latin-1")
    cmds = b"\x01" + struct.pack("<H", 0)
    for (ter, flag, tris) in patches:
        cmds += b"\x04" + struct.pack("<H", ter)
        cmds += b"\x12" + struct.pack("<Bff", flag, 0.0, -1.0)
        tris = list(tris)
        for i in range(0, len(tris), 80):
            idx = [k for t in tris[i:i + 80] for k in t]
            cmds += b"\x17" + struct.pack(f"<B{len(idx)}H", len(idx), *idx)
    data = (b"XPLNEDSF" + struct.pack("<I", 1)
            + _atom(b"DEFN", _atom(b"TERT", tert)) + _atom(b"GEOD", geod)
            + _atom(b"CMDS", cmds) + b"\0" * 16)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def texture_of(lat, lon):
    """(til_y, til_x) of the ZL16 texture holding a point, as Ortho4XP
    names them (4096 pixels, top-left tile a multiple of 16)."""
    (gx, gy) = TCHECK._merc_texels(numpy.array([lon]), numpy.array([lat]), ZL)
    return int(gy[0] // 4096) * 16, int(gx[0] // 4096) * 16


def grid_tile(build_dir, nx=6, ny=6, uv_shift=0.0, sea=False, mask=False,
              hub=0, tex_missing=False, elev=10):
    """A tile with one texture: a (nx x ny) grid of points inside it, two
    triangles per cell; hub adds that many thin triangles at one point."""
    (ty, tx) = texture_of(LAT + 0.5, LON + 0.5)
    suffix = "_sea" if sea else ""
    ter = f"terrain/{ty}_{tx}_BI{ZL}{suffix}.ter"
    # the texture spans 4096 px from (tx * 256, ty * 256); keep inside it
    lon0 = (tx * 256 + 200) / (2 ** ZL * 256) * 360 - 180
    lon1 = (tx * 256 + 3800) / (2 ** ZL * 256) * 360 - 180

    def lat_of(py):
        y = py / (2 ** ZL * 256)
        return numpy.degrees(numpy.arctan(numpy.sinh(numpy.pi * (1 - 2 * y))))
    lat0, lat1 = lat_of(ty * 256 + 3800), lat_of(ty * 256 + 200)
    lons = numpy.linspace(lon0, lon1, nx)
    lats = numpy.linspace(lat0, lat1, ny)
    pts = numpy.array([(x, y) for y in lats for x in lons])
    # as the DSF will store them, so the UVs below are exact
    pts[:, 0] = _quantize(pts[:, 0], 1.0, LON)[1]
    pts[:, 1] = _quantize(pts[:, 1], 1.0, LAT)[1]
    (gx, gy) = TCHECK._merc_texels(pts[:, 0], pts[:, 1], ZL)
    u = (gx - tx * 256) / 4096 + uv_shift / 4096
    v = 1 - (gy - ty * 256) / 4096
    pool = numpy.zeros((len(pts), 9))
    pool[:, 0:2] = pts
    pool[:, 2] = elev
    if sea:
        pool[:, 5:7] = 1.0
        pool[:, 7], pool[:, 8] = u, v
    else:
        pool[:, 5], pool[:, 6] = u, v
        pool[:, 7], pool[:, 8] = u, v
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            tris += [(a, a + 1, a + nx + 1), (a, a + nx + 1, a + nx)]
    centre = (ny // 2) * nx + nx // 2
    # the same small triangle again and again: no long edge, one hub
    tris += [(centre, centre + 1, centre + nx + 1)] * hub
    patches = [(0, 1, tris)]
    if mask:
        patches.append((0, 2, tris[:4]))
    write_dsf(FNAMES.dsf_file(build_dir, LAT, LON), [ter], pool, patches)
    os.makedirs(os.path.join(build_dir, "terrain"), exist_ok=True)
    os.makedirs(os.path.join(build_dir, "textures"), exist_ok=True)
    dds = f"{ty}_{tx}_BI{ZL}.dds"
    with open(os.path.join(build_dir, ter), "w") as f:
        f.write(f"A\n800\nTERRAIN\n\nBASE_TEX_NOWRAP ../textures/{dds}\n")
    if not tex_missing:
        _dds(os.path.join(build_dir, "textures", dds))
    return ter


def dense_cell_tile(build_dir, n=60):
    """An n x n grid inside one 0.001 degree cell, two triangles per grid
    cell: a lake mapped in great detail (well-shaped ~1 m triangles, no
    hub). The pool is scaled to the cell so 16 bits keep the spacing."""
    (ty, tx) = texture_of(LAT + 0.5, LON + 0.5)
    ter = f"terrain/{ty}_{tx}_BI{ZL}.ter"
    lon_tex = (tx * 256 + 2000) / (2 ** ZL * 256) * 360 - 180
    (cx, cy) = (numpy.floor(lon_tex * 1000) / 1000,
                numpy.floor((LAT + 0.5) * 1000) / 1000)
    scal = ((0.001, cx), (0.001, cy))
    lons = numpy.linspace(cx + 0.00005, cx + 0.00095, n)
    lats = numpy.linspace(cy + 0.00005, cy + 0.00095, n)
    pts = numpy.array([(x, y) for y in lats for x in lons])
    pts[:, 0] = _quantize(pts[:, 0], *scal[0])[1]
    pts[:, 1] = _quantize(pts[:, 1], *scal[1])[1]
    (gx, gy) = TCHECK._merc_texels(pts[:, 0], pts[:, 1], ZL)
    pool = numpy.zeros((len(pts), 9))
    pool[:, 0:2] = pts
    pool[:, 5] = pool[:, 7] = (gx - tx * 256) / 4096
    pool[:, 6] = pool[:, 8] = 1 - (gy - ty * 256) / 4096
    tris = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            tris += [(a, a + 1, a + n + 1), (a, a + n + 1, a + n)]
    write_dsf(FNAMES.dsf_file(build_dir, LAT, LON), [ter], pool,
              [(0, 1, tris)], scal)
    for sub in ("terrain", "textures"):
        os.makedirs(os.path.join(build_dir, sub), exist_ok=True)
    dds = f"{ty}_{tx}_BI{ZL}.dds"
    with open(os.path.join(build_dir, ter), "w") as f:
        f.write(f"A\n800\nTERRAIN\n\nBASE_TEX_NOWRAP ../textures/{dds}\n")
    _dds(os.path.join(build_dir, "textures", dds))


@pytest.fixture
def build_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(UI, "log", False)
    return str(tmp_path / "zOrtho4XP_+55+012")


# --- the checks ---------------------------------------------------------------
def test_clean_tile_has_no_warning(build_dir):
    grid_tile(build_dir)
    res = TCHECK.check_dsf(FNAMES.dsf_file(build_dir, LAT, LON), build_dir)
    assert res["triangles"] == 50
    assert res["uv_bad"] == 0 and res["missing_files"] == 0
    assert TCHECK.warnings_of(res) == []
    assert TCHECK.check_tile(build_dir, LAT, LON) == []
    assert TCHECK.read_result(build_dir, LAT, LON) == []


def test_large_flat_triangles_are_not_flagged(build_dir):
    # One texture square in two triangles, ~4.9 km across: what Triangle4XP
    # makes on flat ground (airports, lakes, deltas); the census flagged 20
    # such tiles with a 2 km edge limit.
    grid_tile(build_dir, nx=2, ny=2)
    res = TCHECK.check_dsf(FNAMES.dsf_file(build_dir, LAT, LON), build_dir)
    assert res["triangles"] == 2
    assert TCHECK.warnings_of(res) == []


def test_detailed_lake_density_is_not_flagged(build_dir):
    # Klejtrup So (+56+009) and the lochs of Lewis (+58-007): OSM lakes
    # with many islands, nodes 10-50 cm apart, ~9,400 sound triangles in a
    # 0.001 degree cell; the census flagged them with a 6,000 limit.
    dense_cell_tile(build_dir)
    res = TCHECK.check_dsf(FNAMES.dsf_file(build_dir, LAT, LON), build_dir)
    assert 6000 < res["density_max"] <= TCHECK.LIMITS["density_max"]
    assert res["hub_max"] <= 6 and res["uv_bad"] == 0
    assert TCHECK.warnings_of(res) == []


def test_hub_is_flagged_with_its_place(build_dir):
    # #155: tens of thousands of triangles around one vertex
    grid_tile(build_dir, hub=500)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert len(w) == 1 and "triangles meet at one point" in w[0]
    assert TCHECK.read_result(build_dir, LAT, LON) == w


def test_texture_uv_offset_is_flagged(build_dir):
    # #146: UVs hundreds of texels from where the point lies
    grid_tile(build_dir, uv_shift=20)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert any("texture coordinate(s) off by more than" in x for x in w)


def test_rounding_sized_uv_error_is_not_flagged(build_dir):
    grid_tile(build_dir, uv_shift=2)
    assert TCHECK.check_tile(build_dir, LAT, LON) == []


def test_sea_terrain_uv_is_read_from_planes_7_8(build_dir):
    # XP12 water: planes 5-6 hold water parameters, not a UV
    grid_tile(build_dir, sea=True)
    assert TCHECK.check_tile(build_dir, LAT, LON) == []
    grid_tile(build_dir, sea=True, uv_shift=20)
    assert TCHECK.check_tile(build_dir, LAT, LON)


def test_mask_patch_with_matching_uv_is_clean(build_dir):
    grid_tile(build_dir, mask=True)
    assert TCHECK.check_tile(build_dir, LAT, LON) == []


def test_missing_texture_is_flagged(build_dir):
    grid_tile(build_dir, tex_missing=True)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert len(w) == 1 and "missing" in w[0] and ".dds" in w[0]


def test_unreadable_dsf_is_a_warning_not_an_error(build_dir):
    dsf = FNAMES.dsf_file(build_dir, LAT, LON)
    os.makedirs(os.path.dirname(dsf))
    with open(dsf, "wb") as f:
        f.write(b"XPLNEDSF\1\0\0\0" + b"\xff" * 40)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert len(w) == 1 and "could not be read back" in w[0]
    assert TCHECK.read_result(build_dir, LAT, LON) == w


def test_missing_dsf_is_a_warning_not_an_error(build_dir):
    os.makedirs(build_dir)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert len(w) == 1 and "could not be read back" in w[0]


def test_old_result_is_not_read_as_this_batch(build_dir):
    grid_tile(build_dir, hub=500)
    TCHECK.check_tile(build_dir, LAT, LON)
    path = FNAMES.tile_check_file(build_dir, LAT, LON)
    os.utime(path, (1000, 1000))
    assert TCHECK.read_result(build_dir, LAT, LON, since=2000) is None
    assert TCHECK.read_result(build_dir, LAT, LON, since=0)


def test_batch_summary_lists_check_warnings(tmp_path, monkeypatch):
    lines = []
    monkeypatch.setattr(UI, "lvprint", lambda lvl, *a: lines.append(
        " ".join(str(x) for x in a)))
    tiles = str(tmp_path) + os.sep
    grid_tile(FNAMES.build_dir(LAT, LON, tiles), hub=500)
    TCHECK.check_tile(FNAMES.build_dir(LAT, LON, tiles), LAT, LON)

    class Tile:
        custom_build_dir = tiles
    lines.clear()
    TILE._batch_summary(0, 2, [], Tile(), [(LAT, LON), (LAT, LON + 1)])
    text = "\n".join(lines)
    assert "Tile check warnings: 1 tile(s)" in text
    assert "CHECK: +55+012:" in text and "one point" in text


def test_batch_summary_lists_a_missing_result(tmp_path, monkeypatch):
    """A tile built by a batch with step 3 but without a check result of
    this batch is listed, not taken for clean (review 2026-12-23, T2)."""
    lines = []
    monkeypatch.setattr(UI, "lvprint", lambda lvl, *a: lines.append(
        " ".join(str(x) for x in a)))
    monkeypatch.setattr(UI, "tile_check", True)
    tiles = str(tmp_path) + os.sep

    class Tile:
        custom_build_dir = tiles
    TILE._batch_summary(0, 1, [], Tile(), [(LAT, LON)], step3=True)
    assert "CHECK: +55+012: " + TILE.MISSING_CHECK in "\n".join(lines)
    lines.clear()
    # steps 1-2 only, or the check off: nothing expected
    TILE._batch_summary(0, 1, [], Tile(), [(LAT, LON)], step3=False)
    monkeypatch.setattr(UI, "tile_check", False)
    TILE._batch_summary(0, 1, [], Tile(), [(LAT, LON)], step3=True)
    assert not any("CHECK:" in l for l in lines)


def test_setting_is_an_app_setting_on_by_default():
    assert CFGV.cfg_app_vars["tile_check"]["default"] is True
    assert CFGV.cfg_app_vars["tile_check"]["module"] == "UI"
    assert "tile_check" in CFGV.gui_app_vars_short
    assert UI.tile_check is True


# --- flat land (#158) ---------------------------------------------------------
def test_flat_land_is_flagged(build_dir):
    # Bjornoya: an island of ortho terrain, every point at 0 m.
    grid_tile(build_dir, elev=0)
    w = TCHECK.check_tile(build_dir, LAT, LON)
    assert len(w) == 1 and "flat" in w[0], w


def test_land_with_height_is_ok(build_dir):
    grid_tile(build_dir, elev=10)
    assert TCHECK.check_tile(build_dir, LAT, LON) == []


def test_flat_sea_is_ok(build_dir):
    grid_tile(build_dir, sea=True, elev=0)
    assert TCHECK.check_tile(build_dir, LAT, LON) == []


def test_small_flat_land_is_ok(build_dir):
    # A few rocks at 0 m in the DEM (+37-025): under FLAT_LAND_KM2.
    dense_cell_tile(build_dir)
    res = TCHECK.check_dsf(FNAMES.dsf_file(build_dir, LAT, LON), build_dir)
    assert 0 < res["land_km2"] < TCHECK.FLAT_LAND_KM2
    assert res["land_max_m"] == 0
    assert TCHECK.warnings_of(res) == []


# --- empty DSF, cut textures (review 2026-12-23 part 2, T3/T4) -------------
def _dds(path, size=64, fourcc=b"DXT1", mips=7, cut=0):
    import struct
    head = bytearray(128)
    head[:4] = b"DDS "
    head[12:20] = struct.pack("<II", size, size)
    head[28:32] = struct.pack("<I", mips)
    head[84:88] = fourcc
    block = 8 if fourcc == b"DXT1" else 16
    body = 0
    s = size
    for _ in range(mips):
        body += max(1, s // 4) ** 2 * block
        s = max(1, s // 2)
    with open(path, "wb") as f:
        f.write(bytes(head) + bytes(body - cut))


def test_file_complete(tmp_path):
    p = str(tmp_path / "a.dds")
    for fourcc in (b"DXT1", b"DXT5"):
        _dds(p, fourcc=fourcc)
        assert TCHECK.file_complete(p)
        _dds(p, fourcc=fourcc, cut=1)
        assert not TCHECK.file_complete(p)
    open(p, "wb").close()
    assert not TCHECK.file_complete(p)
    with open(p, "wb") as f:
        f.write(b"x" * 300)  # no DDS header
    assert not TCHECK.file_complete(p)
    png = str(tmp_path / "m.png")
    with open(png, "wb") as f:
        f.write(b"\x89PNG")
    assert TCHECK.file_complete(png)


def test_no_triangles_is_a_warning():
    assert any("no triangles" in w for w in TCHECK.warnings_of(
        {"triangles": 0}))
    assert not TCHECK.warnings_of({"triangles": 5})
    assert not TCHECK.warnings_of({})  # an older result without the count
