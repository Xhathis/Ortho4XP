# Changes in this fork

What this fork changes compared with
[shred86's Ortho4XP](https://github.com/shred86/Ortho4XP) 1.40 (commit
`3cff870`), by area. The numbers (#N) are this fork's issue numbers; they
appear in the commit messages, so `git log --grep "#N"` finds the change.
Settings marked *opt-in* are off by default.

## Errors are reported, not hidden

- No bare `except:` left; a step that fails stops the tile with an ERROR
  instead of building on (missing OSM layer, unreadable DEM, masks that
  could not be built, a coastline that cannot be closed, a Global Scenery
  DSF that cannot be read) (#7, #24, #50, #51).
- Step 3 activates a tile only when it is complete: no missing or white
  textures, a DSF built and checked (#34, #35, #157, #158).
- The command line stops between steps on a failure and exits non-zero;
  usage errors exit 2 (#59).
- Files another run reads are written under a temporary name and moved
  into place: DEM and imagery files, DDS, configs, masks, the airport
  pickle (#49, #56, #165).
- Warnings that only went to the console are in the log too (#36);
  provider, extent and filter errors reach the GUI console.

## Batch builds

- A failed tile is skipped and the batch goes on, with a summary at the
  end (#7).
- `batch_parallel_tiles`: tiles built in parallel processes, in two
  phases (steps 1-2, then 2.5-3 once a tile's neighbours have their
  mesh) (#27, #28, #82).
- Steps 1 and 3 are held back during Overpass or imagery outages and
  tried again; a tile that lost step 1 to Overpass gets another try
  (#44, #46, #78, #81, #112).
- The GUI's tile window selects the tiles the last batch did not build
  (#79).
- Tile lists accept comments and a BOM (#108, #141); a tile listed twice
  is built once, a line that is no tile is left out (#222).
- Each tile starts from the batch's provider, zoom level and zones; a
  tile without a config took the previous tile's in a sequential batch
  (#221). Stop between two tiles ends a sequential batch (#223); an error
  in the parallel scheduler stops its workers (#224).
- Neighbouring tiles converting the same border texture at once no
  longer share a temporary file (#219); nvcompress reads TGA instead of
  PNG, the same DDS about a second faster per texture (#220).

## OpenStreetMap data

- Step 1 reads OSM data from local Geofabrik extracts, Overpass is the
  backup (`osm_source`, `geofabrik_max_age`; #100, #101, #118, #127-#129).
  `prepare_osm_extracts.py` prepares the extracts a list of tiles needs.
- `osm_cache_max_age`: cached OSM layers older than this are refreshed
  (#104); `check_osm_cache.py` reports the out-of-date ones (#77).
- Overpass: one request per layer, other servers on failure, a dead
  server skipped for all workers, 429 waits without counting as a failure,
  answers naming missing nodes refused (#26, #80, #83, #99, #200, #201).
  `overpass_servers.txt` lists DE, then VK (maps.mail.ru) (#209).
- Water: intermittent and seasonal water is land; an old-style
  multipolygon no longer floods its islands; `min_area` in km2 at every
  latitude (#145, #149, #151).
- Roads: link roads, living streets, light rail and taxilanes; the
  levelling budget goes to the larger roads first (#152, #168).
- The data services are told who asks (User-Agent with the fork's URL).

## Elevation and mesh

- Viewfinder at its best resolution with fallbacks; a tile in no archive
  is sea; open-sea tiles are skipped after one check (#39-#41, #143).
- `custom_dem`: ArcticDEM 10 m (#172), and "Best", the best terrain model
  per tile (Kartverket, USGS 3DEP, ArcticDEM, else Viewfinder) (#186);
  Kartverket's service is retried over 14 minutes when it is down (#212).
- Triangle4XP meshes in a metric frame (#169); `mesh_error_tol` splits
  triangles by their measured height error (#170); the bundled
  `Triangle4XP.exe` has a 256 MB stack and reports a capped mesh (#32,
  #75).
- Fan hubs and slivers: a new vertex within the snap tolerance merges
  into an existing one (#154, #155); one flat level per lake (#148).
- `coast_snap_dem` (*opt-in*): the OSM coastline and lake shores snapped
  to ArcticDEM's shore (#176, #177).

## Airports

- Airports X-Plane flattens are built flat with a 100 m ramp (#115,
  #119); runways get a straight or gently shaped profile (#166).
- An override pack, `yOrtho4XP_Airports`, carries those airports without
  X-Plane's flatten, with their Global Airports 3D (#123, #124).
- `aeroway=airstrip` lines are runways; lifecycle-prefixed tags are no
  airport (#130, #161).
- Airport covers (`cover_airports_with_highres`) go on across a tile's
  border, the same whichever tile is built first, and take every landing
  place: airports, airstrips, seaplane bases, heliports and helipads,
  from OSM and from X-Plane's apt.dat (#287).
- A runway across a tile border has the same profile in both tiles and
  keeps it on the border; it used to step there, by 13 m at one strip
  (#289).
- Airport covers (`cover_airports_with_highres`) end at the shore: the
  sea inside the cover keeps the texture around it, so the cover's
  square edge (another capture) is not drawn across reefs and lagoons;
  `cover_sea` keeps the old behaviour (#213).

## Imagery

- `imagery_fallback`: other providers fill a provider's gaps before lower
  zoom levels are used (#116, #117); enlarged pieces are replaced with a
  fallback that has detail (#171).
- Downloads retry 429/408/503 and corrupt images; a connection per thread
  (#48, #86, #87).
- Faroe Islands (FO, FOA) and Denmark (DF, DFA) providers.
- *Opt-in* texture choices (#178-#205): `snow_free_imagery` (less snow,
  one provider per snowy region, covers follow the texture they lie in),
  `sharpest_imagery`, `colour_field`, `lake_fade`, `lake_seams`,
  `sea_seams`, `remove_watermarks`. A winter capture whose snow lies in
  shade (blue) joins its snowy neighbours' provider even where that
  provider's bright roofs look like snow (#208).
- `sea_depth_fade`: land textures with a sliver of sea at their edge no
  longer get blue patches (#307); white sand, mud banks and green straits
  keep their colour instead of navy patches (#308, #309).
- `colour_field`: a texture from another capture is corrected on its own,
  not mixed with its neighbours (#310).
- `lake_fade`: ice on lakes in spring photos becomes water (#306);
  `sea_depth_fade`: muddy shallows (Bangkok) keep one colour instead of
  ragged blue patches (#305).
- `lake_fade` across a tile border uses the lake's real shape on both
  sides, so both tiles fade it alike; the dark or pale straight edges in
  border lakes are gone (#284). Lakes across a border are judged flat on
  the same elevation in both tiles (#281).
- `colour_field` colours a texture on a tile border alike in both tiles:
  the photos around it that belong to the next tile are fetched, as small
  copies, when that tile has not been built yet (#285).
- `colour_field` also evens out pale photos of sand and forest, which stayed
  as light squares: more of the brightness is corrected, and only bright
  ground without colour (snow, ice, cloud) is left alone (#294).
- In the far north `colour_field` compares with the 2016 edition of the
  Sentinel-2 mosaic, as under Greenland's white mask: the 2023 one is
  overexposed and green north of 74 N, and Ellesmere came out teal (#296).
  Ice caps get one snow colour instead of green, red and purple squares
  (#297), and lakes no longer turn white where the mosaic shows ice (#298).
- `sea_seams` and the shore fade look at the sea and the shore on both
  sides of a tile border, so the two tiles' water meets without faint
  steps (#286).
- A colour reference picture (EOX, for `colour_field`, `lake_fade` and
  the like) that does not come is asked for again for two minutes, and
  counts as missing imagery: a batch tries the tile again later instead
  of failing it (#288).
- `custom_dem` Best: tiles with a corner outside Kartverket's area (the west
  coast at 60 N, the North Cape) and their neighbours no longer fail (#295).
- `snow_free_imagery` no longer takes pale roofs, sand or grey fields for
  snow: towns lost good summer photos to older or leafless ones (#290).
- A tile whose textures are fetched again no longer lets the last build's
  record of swapped snow photos swap the textures beside them (#291).
- `snow_free_imagery` looks at the terrain: on flat land pale fields,
  aprons, gravel and sand no longer count as snow (Munich's airport and
  city went to a leafless photo) (#292).
- `grey_placeholders` (*opt-in*): GO2's grey-white grain pieces over
  water (and on land where no snow falls), which it serves instead of a
  photo without an error, are taken from the `imagery_fallback`
  providers, colour matched to the water around them; white that GO2
  also shows four levels lower (ice, glaciers, salt pans) is left
  (#207). The same for its smooth, washed-out grey-blue sea pieces, far
  paler than its image four levels lower, when a fallback has real detail
  much closer to that colour (#211). The least white fallback is taken
  first, so a cloud is not pasted over the grain (#216).

## X-Plane 12 water

- Masked sea textures fade into X-Plane's own water colour offshore, so
  textured and plain water meet without patches (#173), across texture
  borders (#174).
- `sea_depth_fade` (*opt-in*): the photo's colour stays over shallow sea
  (#187, #193). With `colour_field` also on, the cloudless Sentinel-2
  reference decides where that is within 40 degrees of the equator, not
  each photo: no more square patches where photos of one bank differ, and
  clouds and grey pieces over shallows give way to it (#293); farther north and
  south brown and black photo pieces in shallow sea give way to X-Plane's
  water colour (#299).
- Pale desert photos take the colour of the desert around them instead of
  passing for snow, and a winter capture in part of a photo of flat land is
  replaced again (#300), a late spring one with its drifts too (#303)
  and small white rectangles of one (#304). Lakes over `max_area` above the sea take the
  cloudless reference's colour whole; their surface height had been read as
  a depth of a few metres (#301). Beyond 40 degrees latitude shallow sea keeps
  its photo only where the reference is light there too: no more dark
  blotches off Holland (#302).
- `sea_bathymetry` (*opt-in*): the DSF's sea floor raster takes the
  measured depth (EMODnet in European and Arctic seas, NOAA ETOPO 2022
  elsewhere) instead of the Global Scenery's 50 m ramp, and the waves are
  scaled by that depth (#206). Both downloads are retried over 7.5
  minutes; a tile with sea whose survey still cannot be had gets no DSF
  (an ERROR), not a floor unlike its neighbours' (#215).
- Water points of the XP12 sea terrains (sea and large lakes) get a flat
  normal: tilted ones flickered as fans (#282); `tile_lint.py` flags them
  (#283).
- DSF: 32-bit quadtree positions for deep pools, overflow pools, sea
  nodes of walled-in triangles (#146, #153, #164).

## Settings and GUI

- Setting values are read as data, not code; a bad value is a WARNING
  (#72, #84); a zone is saved in every tile config it overlaps (#74).
- `keep_dsf_backup` keeps the previous DSF as `.dsf.bak` (#125);
  `tile_check` checks each new DSF (#157).
- The GUI loads and saves the configuration of the tile it shows (#160).
- macOS before Python 3.13: the Earth window opens again (#210).
- Closing the window during a build asks, then stops the build; the
  progress bars are updated from the GUI thread, so a closed window no
  longer leaves python running (#225). The Earth window's Delete reports
  what it deleted, asks before deleting built tiles and waits for a
  running build (#227).
- A binary file beside a patch's OBJ8 objects no longer fails step 1
  (#226). The Windows launchers run from their own folder (#228).

## Tools and tests

- `tools/`: `batch_run.py`, `tile_lint.py`, `unused_textures.py` and
  `run_chunks.ps1` for large builds (see the README).
  `refetch_textures.py` (`run_chunks.ps1 -RefetchBefore`) makes built
  tiles fetch their textures again, so that imagery settings switched on
  later reach them (older cached JPGs no texture uses go too, #217).
  `run_chunks.ps1` reads the batch summary when a tile was open sea
  (#218).
- About 1,300 pytest unit tests; they run in an empty temporary folder
  and never touch your tiles, caches or config.
- `install_windows.bat` sets up Python 3.13 with the bundled wheels.
