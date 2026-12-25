"""Read-only checks of built tiles: reads each DSF binary directly (no
DSFTool text), so a whole chunk of tiles can be checked after a batch.

Usage (any cwd; Python with numpy, e.g. Ortho4XP's venv):
  python tools/tile_lint.py TILES_DIR [tile ...] [--list FILE] [--json OUT.jsonl]
  python tools/tile_lint.py --dsf PATH.dsf       (one DSF, report only)
  python tools/tile_lint.py --mesh Data<tile>.mesh  (hubs, density of a mesh)

Without tiles, every zOrtho4XP_* folder of TILES_DIR is checked. Exit
code 1 if a tile is flagged.

Each check stands for a bug class seen before:
  hubs      one point shared by many physical triangles (#155: 65,000)
  density   physical triangles in one 0.001 x 0.001 deg cell (#154/#155)
  slivers   physical triangles with an angle < 0.1 deg: information only
            (2026-11-27: 69 census tiles over 2,000, none a fault; Ortho4XP's
            own tile check leaves them out; pilot p00 stopped on +82-039,
            7,310, down from 15,357 before the rebuild)
  long      land triangles with an edge > 2 km: information only, not a
            flag (2026-11-27: all 20 census cases were flat ground -
            airports built flat, lakes, sea-level flats - where Triangle4XP
            rightly makes texture-square triangles)
  uv        textured vertex whose UV is > UV_TEXELS (4) texels from its Web Mercator
            position (#146), mask UV likewise; UV outside [0, 1]
  pools     points per pool (#153: > 65536 impossible), pool depth
  files     terrain/*.ter and the textures they name, missing in the tile
  nan       NaN/inf in any pool
  flat      land (ortho terrain, not sea) whose highest point is <= 0 m:
            flat_land_km2 is its area then, 0 otherwise (#158: tiles built
            flat at sea level, world_tiles.png overriding the DEM)
  water     physical inland water (terrain_Water) on triangles that rise more
            than WATER_RISE_M from their lowest corner to their highest:
            steep_water_km2 (lakes are levelled flat; #229: a lake's seed on
            its own shore made almost all land of +64-052 inland water)
  tilt      points of physical water whose normal is not vertical:
            tilted_water (#282: fans and black bars on the sea at SAWH)
A tile is FLAGGED when a check passes its limit (LIMITS); the numbers are
printed either way so the limits can be tuned.
"""
import json
import math
import os
import re
import struct
import sys
import time

import numpy

LIMITS = {
    "hub_max": 400,          # triangles at one point (fans of a lake ~100)
    "density_max": 12000,    # triangles in a 0.001 deg cell (detailed lakes ~9,400)
    "uv_bad": 0,             # texture UV > UV_TEXELS off
    "mask_uv_bad": 0,
    "uv_range": 0,
    "missing_files": 0,
    "nan": 0,
    "flat_land_km2": 1.0,    # a few rocks at 0 m in the DEM are right
    "steep_water_km2": 1.0,  # inland water climbing hills: a flooded seed
    "tilted_water": 0,
}
# a lake triangle is flat after step 2; river triangles drop a few metres
WATER_RISE_M = 30.0
# 16-bit DSF positions are coarser than a ZL18 texel at high latitudes (82 N:
# up to ~2 texels = 17 cm); #146 was hundreds of texels off.
UV_TEXELS = 4

TEX = re.compile(r"terrain/(\d+)_(\d+)_([A-Za-z0-9]+?)(\d\d)(_\w+)?\.ter$")


# --- DSF reader --------------------------------------------------------------
def atoms(buf, start, end):
    pos = start
    while pos + 8 <= end:
        (aid, size) = struct.unpack_from("<4sI", buf, pos)
        if size < 8:
            raise ValueError(f"bad atom size {size} at {pos}")
        yield (aid[::-1].decode("latin-1"), pos + 8, pos + size)
        pos += size


def decode_plane(buf, pos, n, dtype):
    """One plane of a pool: (values, next pos). Encodings 0 raw, 1
    differenced, 2 run-length, 3 run-length differenced."""
    enc = buf[pos]
    pos += 1
    size = numpy.dtype(dtype).itemsize
    if enc in (0, 1):
        vals = numpy.frombuffer(buf, dtype, n, pos).astype(numpy.int64)
        pos += n * size
    else:
        out = numpy.empty(n, numpy.int64)
        i = 0
        while i < n:
            head = buf[pos]
            pos += 1
            cnt = head & 0x7F
            if head & 0x80:
                v = int(numpy.frombuffer(buf, dtype, 1, pos)[0])
                pos += size
                out[i:i + cnt] = v
            else:
                out[i:i + cnt] = numpy.frombuffer(buf, dtype, cnt, pos)
                pos += cnt * size
            i += cnt
        vals = out
    if enc in (1, 3):
        mod = 1 << (8 * size)
        vals = numpy.cumsum(vals) % mod
    return vals, pos


def read_dsf(path):
    with open(path, "rb") as f:
        buf = f.read()
    if buf[:8] != b"XPLNEDSF":
        raise ValueError("not a plain DSF (7z?)")
    end = len(buf) - 16
    terrains, pools, scals, cmds = [], [], [], None
    for (aid, s, e) in atoms(buf, 12, end):
        if aid == "DEFN":
            for (sid, ss, se) in atoms(buf, s, e):
                if sid == "TERT":
                    terrains = buf[ss:se].decode("latin-1").split("\0")[:-1]
        elif aid == "GEOD":
            for (sid, ss, se) in atoms(buf, s, e):
                if sid in ("POOL", "PO32"):
                    (n, planes) = struct.unpack_from("<IB", buf, ss)
                    dt = "<u2" if sid == "POOL" else "<u4"
                    pos = ss + 5
                    arr = numpy.empty((n, planes), numpy.float64)
                    for p in range(planes):
                        (v, pos) = decode_plane(buf, pos, n, dt)
                        arr[:, p] = v
                    pools.append((sid, arr))
                elif sid in ("SCAL", "SC32"):
                    scals.append(numpy.frombuffer(buf, "<f4", (se - ss) // 4, ss))
        elif aid == "CMDS":
            cmds = (s, e)
    # scale: value = raw / max * scale + offset, per plane
    pts = []
    for ((sid, arr), sc) in zip([p for p in pools if p[0] == "POOL"],
                                [s for s in scals][:sum(1 for p in pools if p[0] == "POOL")]):
        mx = 65535.0
        planes = arr.shape[1]
        for p in range(planes):
            scale, off = float(sc[2 * p]), float(sc[2 * p + 1])
            arr[:, p] = arr[:, p] / mx * scale + off if scale else arr[:, p] + off
        pts.append(arr)
    return terrains, pts, buf, cmds


def read_patches(buf, cmds, npools):
    """Triangles: list per (terrain, flag) of arrays (k, 3, 2) of (pool,
    index). Only triangles: strips and fans are expanded too."""
    out = {}
    pos, end = cmds
    pool = 0
    terrain = None
    flag = 1
    cur = None
    u16 = struct.Struct("<H")

    def add(pairs):
        nonlocal cur
        if cur is None:
            cur = out.setdefault((terrain, flag), [])
        cur.append(pairs)

    while pos < end:
        c = buf[pos]
        pos += 1
        if c == 1:
            pool = u16.unpack_from(buf, pos)[0]; pos += 2
        elif c == 2:
            pos += 4
        elif c == 3:
            terrain = buf[pos]; pos += 1; cur = None
        elif c == 4:
            terrain = u16.unpack_from(buf, pos)[0]; pos += 2; cur = None
        elif c == 5:
            terrain = struct.unpack_from("<I", buf, pos)[0]; pos += 4; cur = None
        elif c == 6:
            pos += 1
        elif c == 7:
            pos += 2
        elif c == 8:
            pos += 4
        elif c == 9:
            pos += 1 + 2 * buf[pos]
        elif c == 10:
            pos += 4
        elif c == 11:
            pos += 1 + 4 * buf[pos]
        elif c == 12:
            pos += 2; pos += 1 + 2 * buf[pos]
        elif c == 13:
            pos += 6
        elif c == 14:
            pos += 2; n = buf[pos]; pos += 1
            for _ in range(n):
                pos += 1 + 2 * buf[pos]
        elif c == 15:
            pos += 2; n = buf[pos]; pos += 1 + 2 * (n + 1)
        elif c == 16:
            flag = 1; cur = None
        elif c == 17:
            flag = buf[pos]; pos += 1; cur = None
        elif c == 18:
            flag = buf[pos]; pos += 9; cur = None
        elif c in (23, 26, 29):
            n = buf[pos]; pos += 1
            idx = numpy.frombuffer(buf, "<u2", n, pos).astype(numpy.int32); pos += 2 * n
            pairs = numpy.stack([numpy.full(n, pool, numpy.int32), idx], 1)
            add(expand(c - 23, pairs))
        elif c in (24, 27, 30):
            n = buf[pos]; pos += 1
            pairs = numpy.frombuffer(buf, "<u2", 2 * n, pos).astype(numpy.int32).reshape(n, 2); pos += 4 * n
            add(expand(c - 24, pairs))
        elif c in (25, 28, 31):
            (a, b) = struct.unpack_from("<HH", buf, pos); pos += 4
            idx = numpy.arange(a, b, dtype=numpy.int32)
            pairs = numpy.stack([numpy.full(len(idx), pool, numpy.int32), idx], 1)
            add(expand(c - 25, pairs))
        elif c == 32:
            pos += 1 + buf[pos]
        elif c == 33:
            pos += 2 + u16.unpack_from(buf, pos)[0]
        elif c == 34:
            pos += 4 + struct.unpack_from("<I", buf, pos)[0]
        else:
            raise ValueError(f"unknown DSF command {c} at {pos - 1}")
    return {k: numpy.concatenate(v) for (k, v) in out.items()}


def expand(kind, pairs):
    """(k, 3, 2) triangles from a triangle list (0), strip (3) or fan (6)."""
    n = len(pairs)
    if kind == 0:
        return pairs[: n - n % 3].reshape(-1, 3, 2)
    if kind == 3:
        if n < 3:
            return numpy.empty((0, 3, 2), numpy.int32)
        a, b, c = pairs[:-2], pairs[1:-1], pairs[2:]
        t = numpy.stack([a, b, c], 1)
        t[1::2, [1, 2]] = t[1::2, [2, 1]]
        return t
    if n < 3:
        return numpy.empty((0, 3, 2), numpy.int32)
    return numpy.stack([numpy.repeat(pairs[:1], n - 2, 0), pairs[1:-1], pairs[2:]], 1)


# --- checks ------------------------------------------------------------------
def merc(lon, lat, zl):
    s = numpy.sin(numpy.radians(lat))
    gx = (lon + 180) / 360 * 2 ** zl * 256
    gy = (0.5 - numpy.log((1 + s) / (1 - s)) / (4 * math.pi)) * 2 ** zl * 256
    return gx, gy


def lint_dsf(path, tile_dir=None, mask_zl=None):
    t0 = time.time()
    terrains, pts, buf, cmds = read_dsf(path)
    patches = read_patches(buf, cmds, len(pts))
    offs = numpy.cumsum([0] + [len(p) for p in pts])
    allp = numpy.zeros((offs[-1], 9))
    for (i, p) in enumerate(pts):
        allp[offs[i]:offs[i + 1], :p.shape[1]] = p
    res = {"dsf": path, "terrains": len(terrains), "pools": len(pts),
           "pool_max": int(max(len(p) for p in pts)) if pts else 0,
           "points": int(offs[-1])}
    res["nan"] = int((~numpy.isfinite(allp)).sum())
    phys, tri_terr, tri_water, water_pts = [], [], [], []
    uv_bad = mask_bad = uv_range = 0
    worst_uv = (0.0, None)
    for ((ter, flag), tris) in patches.items():
        g = offs[tris[..., 0]] + tris[..., 1]          # (k, 3) global ids
        name = terrains[ter] if ter < len(terrains) else f"#{ter}"
        if flag == 1:
            phys.append(g)
            # open sea triangles are rightly large: long edges count on land
            tri_terr.append(numpy.full(len(g), name.startswith("terrain/")
                                       and not name.endswith("_sea.ter")))
            tri_water.append(numpy.full(len(g), name == "terrain_Water"))
            if name == "terrain_Water" or name.endswith("_sea.ter"):
                water_pts.append(numpy.unique(g))
        m = TEX.match(name)
        if m:
            v = numpy.unique(g.ravel())
            lon, lat = allp[v, 0], allp[v, 1]
            ty, tx, zl = int(m.group(1)), int(m.group(2)), int(m.group(4))
            gx, gy = merc(lon, lat, zl)
            # XP12 sea terrains (#XP12 water): planes 5-6 hold the water
            # parameters, the texture UV is in planes 7-8
            sea = name.endswith("_sea.ter")
            (cu, cw) = (7, 8) if sea else (5, 6)
            u, w = allp[v, cu], allp[v, cw]
            e = numpy.maximum(abs((gx - tx * 256) / 4096 - u),
                              abs((1 - (gy - ty * 256) / 4096) - w)) * 4096
            uv_bad += int((e > UV_TEXELS).sum())
            uv_range += int(((u < -1e-6) | (u > 1 + 1e-6) | (w < -1e-6) | (w > 1 + 1e-6)).sum())
            if e.size and e.max() > worst_uv[0]:
                i = int(e.argmax())
                worst_uv = (float(e.max()), (name, round(float(lat[i]), 5), round(float(lon[i]), 5)))
            if flag == 2 and not sea:
                # border_tex mask: build_dsf writes the texture UV again in
                # planes 7-8 (one mask per texture); ratio_water overlays
                # (constant planes) are left out
                u2, w2 = allp[v, 7], allp[v, 8]
                if u2.std() > 1e-6 or w2.std() > 1e-6:
                    mask_bad += int((numpy.maximum(abs(u2 - u), abs(w2 - w)) * 4096 > UV_TEXELS).sum())
    res.update(uv_bad=uv_bad, mask_uv_bad=mask_bad, uv_range=uv_range,
               worst_uv=[round(worst_uv[0], 2), worst_uv[1]])
    w = numpy.unique(numpy.concatenate(water_pts)) if water_pts else []
    # planes 3-4: the normal's x and y, 0 (within 16 bits) when vertical
    tilt = numpy.hypot(allp[w, 3], allp[w, 4]) if len(w) else numpy.zeros(0)
    res["tilted_water"] = int((tilt > 1e-3).sum())
    res["tilt_max"] = round(float(tilt.max()), 3) if tilt.size else 0.0
    T = numpy.concatenate(phys) if phys else numpy.empty((0, 3), numpy.int64)
    res["triangles"] = int(len(T))
    if len(T):
        lon, lat = allp[:, 0], allp[:, 1]
        # the same place lies in several pools: key by position
        key = (numpy.round(lon * 1e7).astype(numpy.int64) * 4_000_000_000
               + numpy.round(lat * 1e7).astype(numpy.int64))
        (ukey, inv) = numpy.unique(key, return_inverse=True)
        cnt = numpy.bincount(inv[T.ravel()], minlength=len(ukey))
        h = int(cnt.argmax())
        hv = numpy.nonzero(inv == h)[0][0]
        res["hub_max"] = int(cnt[h])
        res["hub_at"] = [round(float(lat[hv]), 5), round(float(lon[hv]), 5)]
        res["hubs_over_limit"] = int((cnt > LIMITS["hub_max"]).sum())
        cx, cy = lon[T].mean(1), lat[T].mean(1)
        cell = (numpy.floor(cx * 1000).astype(numpy.int64) * 1_000_000
                + numpy.floor(cy * 1000).astype(numpy.int64))
        (uc, cc) = numpy.unique(cell, return_counts=True)
        k = int(cc.argmax())
        res["density_max"] = int(cc[k])
        res["density_at"] = [round((uc[k] % 1_000_000) / 1000 + 0.0005, 4),
                             round((uc[k] // 1_000_000) / 1000 + 0.0005, 4)]
        res["density_p999"] = int(numpy.percentile(cc, 99.9))
        kx = 111320 * numpy.cos(numpy.radians(cy))
        P = numpy.stack([lon[T] * kx[:, None], lat[T] * 111320], 2)
        e = [numpy.linalg.norm(P[:, (i + 1) % 3] - P[:, i], axis=1) for i in range(3)]
        land = numpy.concatenate(tri_terr)
        res["long"] = int(((numpy.maximum(numpy.maximum(e[0], e[1]), e[2]) > 2000) & land).sum())
        # land area and its highest point (-32768 = height from the raster)
        cr = ((P[:, 1, 0] - P[:, 0, 0]) * (P[:, 2, 1] - P[:, 0, 1])
              - (P[:, 2, 0] - P[:, 0, 0]) * (P[:, 1, 1] - P[:, 0, 1]))
        res["land_km2"] = round(float(abs(cr[land]).sum() / 2e6), 2)
        z = allp[numpy.unique(T[land]), 2] if land.any() else numpy.empty(0)
        z = z[z > -32768]
        res["land_max_m"] = round(float(z.max()), 1) if z.size else None
        res["flat_land_km2"] = (res["land_km2"] if z.size and z.max() <= 0
                                else 0)
        zt = allp[T, 2]
        water = numpy.concatenate(tri_water) & (zt > -32768).all(1)
        steep = water & (zt.max(1) - zt.min(1) > WATER_RISE_M)
        res["steep_water_km2"] = round(float(abs(cr[steep]).sum() / 2e6), 2)
        if steep.any():
            s = numpy.nonzero(steep)[0]
            res["steep_water_at"] = [round(float(cy[s[0]]), 5), round(float(cx[s[0]]), 5)]
        a2 = []
        for i in range(3):
            u = P[:, (i + 1) % 3] - P[:, i]
            w = P[:, (i + 2) % 3] - P[:, i]
            den = numpy.linalg.norm(u, axis=1) * numpy.linalg.norm(w, axis=1)
            with numpy.errstate(invalid="ignore", divide="ignore"):
                a2.append(numpy.degrees(numpy.arccos(numpy.clip((u * w).sum(1) / den, -1, 1))))
        amin = numpy.nan_to_num(numpy.minimum(numpy.minimum(a2[0], a2[1]), a2[2]), nan=0.0)
        res["slivers"] = int((amin < 0.1).sum())
        if res["slivers"]:
            s = numpy.nonzero(amin < 0.1)[0]
            res["sliver_at"] = [round(float(cy[s[0]]), 5), round(float(cx[s[0]]), 5)]
    if tile_dir:
        miss = []
        for name in terrains:
            if not name.startswith("terrain/"):
                continue
            ter = os.path.join(tile_dir, name)
            if not os.path.isfile(ter):
                miss.append(name)
                continue
            for line in open(ter, encoding="latin-1"):
                p = line.split()
                if len(p) == 2 and p[0] in ("BASE_TEX", "BASE_TEX_NOWRAP", "TEXTURE",
                                           "TEXTURE_NOWRAP", "BORDER_TEX", "NORMAL_TEX",
                                           "LOAD_CENTER"):
                    if p[0] == "LOAD_CENTER":
                        continue
                    f = os.path.normpath(os.path.join(os.path.dirname(ter), p[1]))
                    if not os.path.isfile(f) or not file_complete(f):
                        miss.append(os.path.relpath(f, tile_dir))
        res["missing_files"] = len(set(miss))
        res["missing_examples"] = sorted(set(miss))[:5]
    res["flags"] = [k for (k, lim) in LIMITS.items() if res.get(k, 0) > lim]
    if res.get("triangles") == 0:
        # every limit is an upper bound: an empty DSF passed them all (T3)
        res["flags"].append("no_triangles")
    res["seconds"] = round(time.time() - t0, 1)
    return res


DDS_BLOCK_BYTES = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16, b"BC4U": 8,
                   b"ATI1": 8, b"BC5U": 16, b"ATI2": 16}


def file_complete(path):
    """False for an empty file, or a DDS shorter than its header says (cut
    short by a full disk or a killed conversion; review 2026-12-23, T4).
    Other kinds and unknown DDS formats: not empty is enough."""
    try:
        size = os.path.getsize(path)
        if size == 0:
            return False
        if not path.lower().endswith(".dds"):
            return True
        with open(path, "rb") as f:
            head = f.read(128)
    except OSError:
        return False
    if len(head) < 128 or head[:4] != b"DDS ":
        return False
    (height, width) = struct.unpack("<II", head[12:20])
    mips = max(1, struct.unpack("<I", head[28:32])[0])
    block = DDS_BLOCK_BYTES.get(head[84:88])
    if block is None:
        return True
    need = 128
    for _ in range(mips):
        need += max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block
        (width, height) = (max(1, width // 2), max(1, height // 2))
    return size >= need


def read_mesh(path):
    """Vertices (n, 2) lon/lat and triangles (k, 3) of a Data<tile>.mesh."""
    with open(path, "rb") as f:
        data = f.read().replace(b"\r\n", b"\n")
    nl = b"\n"

    def section(name):
        i = data.index(nl + name + nl) + len(name) + 2
        j = data.index(nl, i)
        return int(data[i:j]), j + 1
    (nv, i) = section(b"Vertices")
    j = data.index(nl + b"Normals" + nl, i)
    v = numpy.array(data[i:j].split(), dtype=numpy.float64).reshape(nv, 4)
    (nt, i) = section(b"Triangles")
    t = numpy.array(data[i:].split()[:4 * nt], dtype=numpy.int64).reshape(nt, 4)
    return v[:, :2], t[:, :3] - 1


def lint_mesh(path):
    """Hub and density checks on a step-2 mesh (before any DSF)."""
    t0 = time.time()
    (v, T) = read_mesh(path)
    lon, lat = v[:, 0], v[:, 1]
    cnt = numpy.bincount(T.ravel(), minlength=len(v))
    h = int(cnt.argmax())
    cx, cy = lon[T].mean(1), lat[T].mean(1)
    cell = (numpy.floor(cx * 1000).astype(numpy.int64) * 1_000_000
            + numpy.floor(cy * 1000).astype(numpy.int64))
    (uc, cc) = numpy.unique(cell, return_counts=True)
    k = int(cc.argmax())
    res = {"mesh": path, "vertices": len(v), "triangles": len(T),
           "hub_max": int(cnt[h]), "hub_at": [round(float(lat[h]), 5), round(float(lon[h]), 5)],
           "density_max": int(cc[k]),
           "density_at": [round((uc[k] % 1_000_000) / 1000 + 0.0005, 4),
                          round((uc[k] // 1_000_000) / 1000 + 0.0005, 4)]}
    res["flags"] = [n for n in ("hub_max", "density_max") if res[n] > LIMITS[n]]
    res["seconds"] = round(time.time() - t0, 1)
    return res


def tile_dsf(tiles_dir, t):
    lat, lon = int(t[:3]), int(t[3:])
    block = f"{lat // 10 * 10:+03d}{lon // 10 * 10:+04d}"
    d = os.path.join(tiles_dir, f"zOrtho4XP_{t}")
    return d, os.path.join(d, "Earth nav data", block, f"{t}.dsf")


def mask_zl_of(d, t):
    p = os.path.join(d, f"Ortho4XP_{t}.cfg")
    if os.path.isfile(p):
        for line in open(p, encoding="utf-8", errors="replace"):
            if line.startswith("mask_zl="):
                return int(line.split("=")[1])
    return None


def main(args):
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    out = None
    if "--json" in args:
        i = args.index("--json"); out = args[i + 1]; del args[i:i + 2]
    if args[0] == "--mesh":
        print(json.dumps(lint_mesh(args[1])))
        return 0
    if args[0] == "--dsf":
        r = lint_dsf(args[1])
        print(json.dumps(r, indent=1))
        return 0
    tiles_dir = args[0]
    tiles = args[1:]
    if "--list" in tiles:
        i = tiles.index("--list")
        f = tiles[i + 1]; del tiles[i:i + 2]
        tiles += [l.split("#")[0].strip() for l in open(f, encoding="utf-8-sig")
                  if l.split("#")[0].strip()]
    if not tiles:
        tiles = sorted(n[10:] for n in os.listdir(tiles_dir) if n.startswith("zOrtho4XP_"))
    flagged = 0
    for t in tiles:
        (d, dsf) = tile_dsf(tiles_dir, t)
        if not os.path.isfile(dsf):
            r = {"tile": t, "flags": ["no_dsf"]}
        else:
            try:
                r = lint_dsf(dsf, d, mask_zl_of(d, t))
            except Exception as e:  # a reader failure is a finding too
                r = {"tile": t, "flags": ["unreadable"], "error": f"{type(e).__name__}: {e}"}
            r["tile"] = t
        flagged += bool(r["flags"])
        print(f"{t}: {'FLAGGED ' + ','.join(r['flags']) if r['flags'] else 'ok'} | "
              + " ".join(f"{k}={r[k]}" for k in ("triangles", "hub_max", "density_max",
                                                  "slivers", "long", "uv_bad", "mask_uv_bad",
                                                  "missing_files", "pool_max", "seconds")
                         if k in r), flush=True)
        if out:
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(r) + "\n")
    print(f"{len(tiles)} tiles, {flagged} flagged")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
