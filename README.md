# Ortho4XP (Xhathis fork)

![example](https://github.com/shred86/Ortho4XP/assets/32663154/f06ebfe5-ba1d-4f05-9439-8e569bd99ef5)

Ortho4XP builds orthophoto scenery for [X-Plane 12](https://www.x-plane.com).
It makes the base mesh (terrain, water, airports) and its photo texture
layer from elevation data, OpenStreetMap and imagery providers.

This fork builds on the work of others:

- [**oscarpilote/Ortho4XP**](https://github.com/oscarpilote/Ortho4XP) is the
  original, by [@oscarpilote](https://github.com/oscarpilote).
- [**shred86/Ortho4XP**](https://github.com/shred86/Ortho4XP), by
  [@shred86](https://github.com/shred86), brought updated Python packages, a
  reworked config window, and many fixes. Its README lists them. They are all
  in this fork.

This fork set out to make large batch builds trustworthy:
- find and fix bugs;
- turn silent failures into clear errors;
- let a batch of hundreds of tiles run unattended.

It has built about 1,700 tiles: Scandinavia, Iceland, Greenland, Canada,
Alaska, the Alps, Patagonia and islands worldwide. More than 200 issues are
fixed. A few of them were upstream bugs that damaged built tiles without any
message. About 1,300 unit tests cover the fixes. The full list, by area, is
in [docs/CHANGES.md](docs/CHANGES.md).

> **Platform:** developed and tested on **Windows** with Python 3.13 only.
> The Linux and macOS code paths are kept but not tested here, and their
> bundled Triangle4XP was not rebuilt.

## What is different

### Scenery quality

- **Airports that X-Plane flattens.** These are airports with
  `1302 flatten 1` in X-Plane's apt.dat. They are now built flat at the
  airport elevation, with a 100 m ramp to the terrain, so their edges show no
  vertical walls.
  - X-Plane's own flatten reaches far beyond the airport. So the fork writes
    those airports' gateway entries, without the flatten line, to an override
    pack, `yOrtho4XP_Airports`.
  - Link that pack in Custom Scenery above Global Airports.
- **DSF precision (upstream bug).** In the deeper point pools of a DSF,
  vertices were stored with too few bits. Imagery could end up as much as
  100 m off, and some triangles were dropped.
- **Mesh:**
  - Near-coincident vertices no longer produce fans of thousands of
    triangles at one point. Those fans made tiles slow to load and streaked
    lakes.
  - The bundled Windows Triangle4XP had too small a stack and crashed on
    detailed tiles. Those tiles were then meshed with a lower `min_angle`
    than set. It is now rebuilt with a larger stack.
- **Water:**
  - Lakes are flat along their whole shore.
  - Intermittent and seasonal water is no longer drawn as permanent lakes.
  - Old-style multipolygons are no longer lost, nor are islets made only of
    coast nodes.
  - XP12 water depth is now right in small coves.
- **Roads:**
  - `*_link` roads are included.
  - Once the `max_levelled_segs` budget is used up, the remaining roads
    follow the terrain. The log now says so.
- **Imagery gaps.** Where the chosen provider has no image at the zoom level
  asked, the `imagery_fallback` providers fill the gap (Arc, then BI, by
  default). Only after that does the provider's own blurrier lower level get
  used.
- **Elevation.** Fixes cover Viewfinder zone selection, the NED tile id,
  holes in the data, and the resolution read from files.

### Batch builds

- **Parallel batches.** `batch_parallel_tiles` sets how many tiles build at
  once, each in its own process.
- **A failed tile does not stop the batch.**
  - Failures are listed at the end.
  - An Overpass outage pauses the batch and retries, instead of failing every
    tile.
- **Unfinished tiles** of an interrupted batch are kept in
  `.last_batch_tiles.txt`. The tile window selects them again.
- **Tile check** (`tile_check`, on by default).
  - After step 3, the new DSF is read back and checked for faults that
    earlier versions left without any error: triangle hotspots, long land
    triangles, misplaced texture coordinates, missing files.
  - Faults are logged and listed at the end of the batch.
- **Errors are errors.**
  - A step that cannot do its job stops with an ERROR and a reason. It no
    longer goes on to build a broken tile.
  - Files that a later step reads are written atomically. An interrupted
    build never leaves a cut-off file behind to be reused.

### OpenStreetMap data

- **Geofabrik extracts** (`osm_source = geofabrik`, the default).
  - Step 1 reads a tile's OSM data from Geofabrik's regional extracts. Each
    extract is downloaded once, then kept up to date with Geofabrik's daily
    changes.
  - For many tiles this is much faster than Overpass, and lighter on the
    servers.
  - Overpass remains the backup for anything an extract cannot give.
- **Data age.** `osm_cache_max_age` (days) refreshes a tile's cached OSM
  layers when its step 1 runs. `geofabrik_max_age` sets how old an extract
  may get.
- **Overpass:**
  - one request per layer, and at most two at a time;
  - a shared record of failing servers: a server is skipped for 15 minutes
    after 3 failures;
  - a cached layer that no longer fits the settings is fetched again rather
    than reused.

### Other changes

- Settings from `Ortho4XP.cfg`, tile configs and the command line are
  checked. A bad value is reported with its line, not silently replaced.
- `keep_dsf_backup`: step 3 keeps the previous DSF as `.dsf.bak` (the
  default). When it is off, the old DSF is replaced only once the new one is
  complete.
- The GUI:
  - keeps a typed tile's own settings;
  - saves zones only inside their tile;
  - no longer loses unsaved work when you change tile.
- Dead code is removed: `src/Unused`, disabled blocks, and the unreachable
  SRTM download.

## New settings

| Setting | Default | What it does |
|---|---|---|
| `batch_parallel_tiles` | 1 | Tiles a batch builds at the same time |
| `osm_source` | geofabrik | `geofabrik` or `overpass` for step 1's OSM data |
| `geofabrik_max_age` | 1.0 | Days before an extract gets Geofabrik's daily changes |
| `osm_cache_max_age` | 0 | Days before a cached OSM layer is refreshed (0: never) |
| `imagery_fallback` | Arc, BI | Providers that fill gaps in a texture's own provider |
| `xp_flatten_airports` | True | Build airports X-Plane flattens flat, with a ramp |
| `tile_check` | True | Check each new DSF after step 3 |
| `keep_dsf_backup` | True | Keep the previous DSF as `.dsf.bak` |

`max_download_slots` and `max_convert_slots` come from shred86's fork.
Every setting has a hint in the config window.

## Command-line tools

Run these from the Ortho4XP folder, with Ortho4XP's Python:

- `prepare_osm_extracts.py --tile-file LIST [--dry-run]` downloads and
  prepares the Geofabrik extracts that a list of tiles needs, before a
  batch.
- `check_osm_cache.py [tiles]` reports which tiles' cached OSM layers are
  out of date.
- `Ortho4XP.py LAT LON [provider zl]` builds one tile without the GUI.

For large builds, in `tools\` (any folder; `--help` for details):

- `batch_run.py LIST [--provider GO2] [--zl 16] [--steps ...]` builds a
  list of tiles (one `+LL+LLL` per line) as the GUI's batch does, with
  each tile's own config.
- `tile_lint.py TILES_DIR [tiles] [--list LIST]` checks built DSFs
  without X-Plane: fan hubs, triangle density, texture coordinates, point
  pools, missing terrain or texture files, NaN, land built flat at 0 m.
  Read only; exit code 1 if a tile is flagged.
- `unused_textures.py TILES_DIR LIST [--apply]` lists the textures and
  terrain files a tile's current DSF no longer uses (after a zoom level
  or zone change); `--apply` deletes them.
- `run_chunks.ps1 -Lists a.txt,b.txt,...` runs the three above chunk
  after chunk and stops before the next chunk at the first failed or
  flagged tile.

## Installation (Windows)

1. Install [Python 3.13](https://www.python.org/downloads/). The bundled
   `gdal` and `scikit-fmm` wheels in `Utils\win` are built for 3.13.
2. Run `install_windows.bat`. It makes a `venv` and installs the bundled
   wheels and `requirements.txt` (with pyosmium, which reads the Geofabrik
   extracts).
3. Start Ortho4XP with `start_windows.bat`.

Then point Ortho4XP at X-Plane's scenery:
- set `custom_overlay_src` to
  `X-Plane 12\Global Scenery\X-Plane Global Scenery`;
- set `custom_overlay_src_alternate` to `X-Plane 12\Global Scenery\X-Plane
  Demo Areas`.

Ortho4XP never writes into the X-Plane folder. Link the built packs into
`Custom Scenery` yourself: `Tiles\zOrtho4XP_*`, `yOrtho4XP_Overlays` and
`yOrtho4XP_Airports`.

For general use of Ortho4XP, see the
[wiki](https://github.com/shred86/Ortho4XP/wiki).

## Development

```
venv\Scripts\pip install -r requirements-dev.txt
venv\Scripts\python -m pytest
```

The tests run in an empty temporary folder and never touch your tiles,
caches or config.

## Support

For general Ortho4XP questions, see the
[Ortho4XP forum](https://forums.x-plane.org/index.php?/forums/forum/322-ortho4xp/)
at X-Plane.org.

## Licence

GPL v3, as the original: see `Licence/`. Copyright Oscar Pilote 2014-2018,
with the contributors of the forks above.
