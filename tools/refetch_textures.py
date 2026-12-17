"""Make the next step 3 of a list's tiles fetch and convert every texture
again.

Several imagery settings act only when a texture is downloaded
(grey_placeholders, snow_free_imagery, sharpest_imagery,
remove_watermarks) or converted (colour_field, lake_fade, lake_seams,
sea_seams, sea_depth_fade, XP12 water). Step 3 reuses an existing DDS and
its cached JPG, so a built tile keeps its old textures. For each tile of
a list this deletes every texture DDS in its textures folder
(<y>_<x>_<code><zl>.dds) made before --before, and the cached JPG of
each (also only if older). Older texture JPGs in the tile's own JPG
folders that no DDS uses go too: a new mesh or zone that needs one would
convert it without the download-time settings. With a date a stopped run
can start again: what it already fetched is newer and stays. .ter files,
masks and the DSF are left to the build.

A deleted DDS leaves the tile without that texture in X-Plane until its
step 3 has run: run it right before the list's batch (run_chunks.ps1
-RefetchBefore does). Dry run unless --apply.

usage: python tools/refetch_textures.py <list file> --before YYYY-MM-DD[THH:MM]
       [--apply]
"""
import argparse
import glob
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TILE = re.compile(r"\s*([+-]\d\d)([+-]\d\d\d)")
TEX = re.compile(r"^(\d+)_(\d+)_([A-Za-z0-9@]+?)(\d\d)\.dds$")
JPG_DIR = re.compile(r"^([A-Za-z0-9@]+)_(\d\d)$")  # <code>_<zl>


def read_list(path):
    """Tile names (+55+012) of a list file: one per line, # comments."""
    with open(path, encoding="utf-8-sig") as f:
        return [m[1] + m[2] for m in (TILE.match(line.split("#")[0])
                                      for line in f) if m]


def plan(tiles_dir, tiles, cutoff, jpg_dir_of, tile_jpg_dirs=None):
    """[(path, is_jpg, size)] to delete: each texture DDS of the tiles made
    before cutoff (epoch s) and its JPG (jpg_dir_of(lat, lon, zl, code) ->
    folder, or None) if that is older too; then, in the tile's own JPG
    folders (tile_jpg_dirs(lat, lon) -> folders holding <code>_<zl>
    folders of this tile only), every older texture JPG whose DDS is
    not newer."""
    out = []
    for t in tiles:
        (lat, lon) = (int(t[:3]), int(t[3:]))
        tex_dir = os.path.join(tiles_dir, f"zOrtho4XP_{t}", "textures")
        taken = set()
        for dds in sorted(glob.glob(os.path.join(tex_dir, "*.dds"))):
            m = TEX.match(os.path.basename(dds))
            if not m or os.path.getmtime(dds) >= cutoff:
                continue
            (y, x, code, zl) = m.groups()
            out.append((dds, False, os.path.getsize(dds)))
            jdir = jpg_dir_of(lat, lon, int(zl), code)
            if jdir is None:
                continue
            jpg = os.path.join(jdir, f"{y}_{x}_{code}{zl}.jpg")
            taken.add(os.path.normcase(os.path.abspath(jpg)))
            if os.path.isfile(jpg) and os.path.getmtime(jpg) < cutoff:
                out.append((jpg, True, os.path.getsize(jpg)))
        for root in (tile_jpg_dirs(lat, lon) if tile_jpg_dirs else ()):
            out += _left_jpgs(root, tex_dir, cutoff, taken)
    return out


def _left_jpgs(root, tex_dir, cutoff, taken):
    """Older texture JPGs under root/<code>_<zl>/ not in taken and without
    a newer DDS (a ref_ colour reference or other file is not a texture)."""
    out = []
    if not os.path.isdir(root):
        return out
    for sub in sorted(os.listdir(root)):
        d = JPG_DIR.match(sub)
        if not d or not os.path.isdir(os.path.join(root, sub)):
            continue
        name = re.compile(r"^\d+_\d+_" + re.escape(d[1] + d[2]) + r"\.jpg$")
        for f in sorted(os.listdir(os.path.join(root, sub))):
            jpg = os.path.join(root, sub, f)
            if (not name.match(f)
                    or os.path.normcase(os.path.abspath(jpg)) in taken
                    or os.path.getmtime(jpg) >= cutoff):
                continue
            dds = os.path.join(tex_dir, f[:-4] + ".dds")
            if os.path.isfile(dds) and os.path.getmtime(dds) >= cutoff:
                continue
            out.append((jpg, True, os.path.getsize(jpg)))
    return out


def ortho4xp_jpg_dirs():
    """jpg_dir_of from Ortho4XP's own providers and folder rule."""
    sys.path.insert(0, os.path.join(ROOT, "src"))
    os.chdir(ROOT)
    import O4_UI_Utils as UI
    UI.log = False  # read only: no lines in Ortho4XP.log
    import O4_File_Names as FNAMES
    sys.path.append(FNAMES.Provider_dir)
    import O4_Imagery_Utils as IMG
    IMG.initialize_extents_dict()
    IMG.initialize_color_filters_dict()
    IMG.initialize_providers_dict()
    IMG.initialize_combined_providers_dict()

    def jpg_dir_of(lat, lon, zl, code):
        prov = IMG.providers_dict.get(code)
        if prov is None and code in IMG.combined_providers_dict:
            prov = {"code": code, "imagery_dir": "grouped"}
        if prov is None:
            return None
        return FNAMES.jpeg_file_dir_from_attributes(lat, lon, zl, prov)

    def tile_jpg_dirs(lat, lon):
        # the "grouped" and "normal" folder rules: one folder per tile (a
        # provider's own imagery_dir holds every tile's JPGs: not swept)
        return [os.path.join(FNAMES.Imagery_dir, FNAMES.long_latlon(lat, lon)),
                os.path.join(FNAMES.Imagery_dir,
                             FNAMES.short_latlon(lat, lon))]
    return (jpg_dir_of, tile_jpg_dirs)


def parse(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("list")
    p.add_argument("--before", required=True,
                   help="only textures older than this (YYYY-MM-DD[THH:MM])")
    p.add_argument("--apply", action="store_true",
                   help="delete (default: only report)")
    a = p.parse_args(argv)
    fmt = "%Y-%m-%dT%H:%M" if "T" in a.before else "%Y-%m-%d"
    try:
        a.cutoff = time.mktime(time.strptime(a.before, fmt))
    except ValueError:
        p.error(f"--before {a.before}: not YYYY-MM-DD or YYYY-MM-DDTHH:MM")
    return a


def main(argv=None):
    a = parse(sys.argv[1:] if argv is None else argv)
    tiles = read_list(a.list)
    left_file = os.path.join(ROOT, ".last_batch_tiles.txt")
    left = read_list(left_file) if os.path.exists(left_file) else []
    if a.apply and left and not set(left) <= set(tiles):
        sys.exit(f"{left_file} still lists {len(left)} tiles of another "
                 "batch: finish that batch first.")
    todo = plan(os.path.join(ROOT, "Tiles"), tiles, a.cutoff,
                *ortho4xp_jpg_dirs())
    for (path, _, _) in todo if a.apply else ():
        os.remove(path)
    n_jpg = sum(1 for (_, j, _) in todo if j)
    size = sum(s for (_, _, s) in todo)
    verb = "deleted" if a.apply else "would delete"
    print(f"{len(tiles)} tiles: {verb} {len(todo) - n_jpg} DDS and {n_jpg} "
          f"JPG made before {a.before}, {size / 1e9:.1f} GB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
