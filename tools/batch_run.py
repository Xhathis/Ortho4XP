"""Build a list of tiles without the GUI, as the GUI's batch does.

Usage (Ortho4XP's Python, any cwd):
  python tools/batch_run.py LIST [--provider GO2] [--zl 16]
                                 [--steps osm,mesh,mask,dsf,ovl]
                                 [--override-cfg]

LIST: a text file with one tile per line, "+LL+LLL" first ("+55+012 #
Copenhagen"; "#" starts a comment). Each tile is built with its own tile
config where it has one (Tiles/zOrtho4XP_<tile>/Ortho4XP_<tile>.cfg), so
--provider and --zl only matter for tiles built for the first time.
--override-cfg uses Ortho4XP.cfg for every tile instead. The steps are
those of the GUI's batch: 1 (osm), 2 (mesh), 2.5 (mask), 3 (dsf) and the
overlays (ovl); all by default. batch_parallel_tiles in Ortho4XP.cfg sets
how many tiles are built at the same time.

The batch ends with a summary ("Tiles built: N, failed: M", with
"skipped (open sea): S, " before "failed" when a tile was open sea; the
pattern in run_chunks.ps1 allows for it); the exit
code is 1 if a tile failed or the batch stopped, else 0.
"""
import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STEPS = ("osm", "mesh", "mask", "dsf", "ovl")
TILE = re.compile(r"\s*([+-]\d{2})([+-]\d{3})\b")


def read_list(path):
    tiles = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            m = TILE.match(line.split("#")[0])
            if m:
                tiles.append((int(m.group(1)), int(m.group(2))))
    return tiles


def parse(argv):
    p = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="See the top of this file for the list format.")
    p.add_argument("list", help="text file with one tile (+LL+LLL) a line")
    p.add_argument("--provider", default="GO2",
                   help="imagery for tiles without a tile config (GO2)")
    p.add_argument("--zl", type=int, default=16,
                   help="zoom level for tiles without a tile config (16)")
    p.add_argument("--steps", default=",".join(STEPS),
                   help="comma separated, of " + ",".join(STEPS))
    p.add_argument("--override-cfg", action="store_true",
                   help="use Ortho4XP.cfg instead of the tile configs")
    a = p.parse_args(argv)
    steps = [s.strip() for s in a.steps.split(",") if s.strip()]
    bad = [s for s in steps if s not in STEPS]
    if bad or not steps:
        p.error(f"unknown step(s) {bad}; choose from {','.join(STEPS)}")
    a.steps = steps
    return a


def main(argv):
    a = parse(argv)
    lst = os.path.abspath(a.list)
    tiles = read_list(lst)
    if not tiles:
        print(f"no tiles in {lst}")
        return 1
    # Ortho4XP finds its folders (Tiles, Providers, caches) from the cwd
    os.chdir(ROOT)
    sys.path.insert(0, os.path.join(ROOT, "src"))
    import O4_File_Names as FNAMES
    sys.path.append(FNAMES.Provider_dir)
    import O4_Config_Utils as CFG
    import O4_Imagery_Utils as IMG
    import O4_Tile_Utils as TILE_UTILS
    import O4_UI_Utils as UI

    UI.safe_console_streams()
    IMG.initialize_extents_dict()
    IMG.initialize_color_filters_dict()
    IMG.initialize_providers_dict()
    IMG.initialize_combined_providers_dict()
    if a.provider not in IMG.providers_dict and \
            a.provider not in IMG.combined_providers_dict:
        print(f"unknown provider {a.provider}")
        return 1
    # what the GUI hands over: provider and zoom level for fresh tiles
    CFG.default_website = a.provider
    CFG.default_zl = a.zl
    CFG.zone_list = []
    print(f"{len(tiles)} tiles from {lst}; steps {','.join(a.steps)};"
          f" {TILE_UTILS.batch_parallel_tiles} at a time", flush=True)
    tile = CFG.Tile(tiles[0][0], tiles[0][1], "")
    flags = [s in a.steps for s in STEPS]
    ok = TILE_UTILS.build_tile_list(tile, tiles, *flags, a.override_cfg)
    print("build_tile_list returned", ok, flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
