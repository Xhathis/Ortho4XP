"""Textures and terrain files a tile's current DSF no longer uses.

Usage (any cwd): python tools/unused_textures.py TILES_DIR LIST [--apply]

For each tile of LIST (lines "+LL+LLL [# comment]"): the DSF's terrain
definitions (TERT atom) name terrain/*.ter files; those name their
textures (BASE_TEX, BORDER_TEX, ...). Files in the tile's textures/ and
terrain/ folders named by none of them are unused - after a rebuild, e.g.
the *_GO215.dds of a tile raised to ZL16, or textures of a changed zone.
Because the check is against the DSF as it is now, a tile not rebuilt yet
loses nothing. Dry run by default; --apply deletes them (read the dry
run's list first: deleted textures are downloaded again if needed).
A tile without a readable DSF is skipped whole.
"""
import os
import re
import struct
import sys

TILE = re.compile(r"\s*([+-]\d{2})([+-]\d{3})\b")
TEX_KEYS = ("BASE_TEX", "BASE_TEX_NOWRAP", "TEXTURE", "TEXTURE_NOWRAP",
            "BORDER_TEX", "NORMAL_TEX", "TEXTURE_NORMAL", "COMPOSITE_TEX",
            "TEXTURE_LIT", "DECAL_LIB")


def terrain_names(dsf):
    with open(dsf, "rb") as f:
        head = f.read(12)
        if head[:8] != b"XPLNEDSF":
            raise ValueError("not a plain DSF")
        size = os.path.getsize(dsf) - 16
        pos = 12
        while pos + 8 <= size:
            f.seek(pos)
            (aid, n) = struct.unpack("<4sI", f.read(8))
            if aid[::-1] == b"DEFN":
                sub, end = pos + 8, pos + n
                while sub + 8 <= end:
                    f.seek(sub)
                    (sid, sn) = struct.unpack("<4sI", f.read(8))
                    if sid[::-1] == b"TERT":
                        return f.read(sn - 8).decode("latin-1").split("\0")[:-1]
                    sub += sn
                return []
            pos += n
    return []


def unused(tile_dir, dsf):
    keep = set()
    for name in terrain_names(dsf):
        if not name.startswith("terrain/"):
            continue
        ter = os.path.normcase(os.path.normpath(os.path.join(tile_dir, name)))
        keep.add(ter)
        if not os.path.isfile(ter):
            continue
        for line in open(ter, encoding="latin-1"):
            p = line.split()
            if len(p) >= 2 and p[0] in TEX_KEYS and not p[1].startswith("lib/"):
                keep.add(os.path.normcase(os.path.normpath(
                    os.path.join(os.path.dirname(ter), p[-1]))))
    out = []
    for sub in ("textures", "terrain"):
        d = os.path.join(tile_dir, sub)
        if not os.path.isdir(d):
            continue
        for n in os.listdir(d):
            p = os.path.join(d, n)
            if os.path.isfile(p) and os.path.normcase(os.path.normpath(p)) not in keep:
                out.append(p)
    return out


def main(args):
    apply = "--apply" in args
    args = [a for a in args if a != "--apply"]
    if len(args) != 2 or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args[:1] in (["-h"], ["--help"]) else 2
    (tiles_dir, lst) = args
    tiles = [m[1] + m[2] for m in (TILE.match(l.split("#")[0])
                                    for l in open(lst, encoding="utf-8-sig")) if m]
    (files, size, skipped) = (0, 0, [])
    for t in tiles:
        lat, lon = int(t[:3]), int(t[3:])
        block = f"{lat // 10 * 10:+03d}{lon // 10 * 10:+04d}"
        d = os.path.join(tiles_dir, f"zOrtho4XP_{t}")
        dsf = os.path.join(d, "Earth nav data", block, f"{t}.dsf")
        try:
            names = unused(d, dsf)
        except (OSError, ValueError) as e:
            skipped.append(f"{t} ({e})")
            continue
        s = sum(os.path.getsize(p) for p in names)
        if names:
            print(f"{t}: {len(names)} unused files, {s / 1e9:.2f} GB"
                  + (" - deleted" if apply else ""), flush=True)
        if apply:
            for p in names:
                os.remove(p)
        (files, size) = (files + len(names), size + s)
    print(f"{lst}: {len(tiles)} tiles, {files} unused files, {size / 1e9:.1f} GB"
          + (" deleted" if apply else " (dry run)"))
    if skipped:
        print("skipped (no readable DSF):", ", ".join(skipped))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
