import os
import shutil
import sys
import threading
import time
from math import floor


g2xpl_16_prefix = ""
g2xpl_16_suffix = ""

def temp_path_for(path):
    """A temporary name next to path, for writing a file that is shared.

    Parallel batch builds run several processes: two of them can write the
    same Viewfinder neighbour or imagery jpeg at once, and a third may read
    it meanwhile. Writing under this name and then finish_temp_file() means
    readers only ever see a complete file. The extension is kept for PIL.
    """
    (head, tail) = os.path.split(path)
    return os.path.join(
        head, f".tmp{os.getpid()}_{threading.get_ident()}_{tail}"
    )


def finish_temp_file(tmp_path, path):
    """Move a file written under temp_path_for(path) into place."""
    try:
        os.replace(tmp_path, path)
    except PermissionError:
        # Windows refuses to replace a file another process has open; that
        # process (or another writer) already has a complete copy.
        if not os.path.isfile(path):
            raise
        os.remove(tmp_path)


def remove_stale_temp_files(folder, min_age=3600, names=None):
    """Remove temp_path_for files a killed run left in folder.

    A DDS is converted under such a name (#49); Stop in a parallel batch
    kills the converter and leaves it. A config written by
    write_text_atomic leaves one when the GUI is closed or killed in the
    middle (2026-11-16: an empty .tmp..._.last_gui_params.txt, #111).
    Only old ones go: another process may be writing one right now.
    names: only temp files of these file names.
    """
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for entry in entries:
        if not entry.startswith(".tmp"):
            continue
        if names is not None and not any(
                entry.endswith("_" + name) for name in names):
            continue
        path = os.path.join(folder, entry)
        try:
            if now - os.path.getmtime(path) >= min_age:
                os.remove(path)
        except OSError:
            pass


# The files Ortho4XP writes in its own folder with write_text_atomic.
ROOT_TEXT_FILES = ("Ortho4XP.cfg", ".last_gui_params.txt",
                   ".last_batch_tiles.txt")


def write_text_atomic(path, text, backup=None):
    """Write a small text file (a config) so it is never left empty or cut.

    The config writers used to move the old file to .bak and then open the
    real name for writing: an error or a crash in between (disk full, a
    locked file, the GUI killed) left no config, or half of one. Now the
    old file is copied to backup (a failed copy is not fatal), the text is
    written under a temporary name and moved over the old file in one step.
    """
    if backup and os.path.isfile(path):
        try:
            shutil.copyfile(path, backup)
        except OSError:
            pass
    tmp = temp_path_for(path)
    try:
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_atomic(path, write):
    """Write a file that a later run reads so it is never left cut (#165).

    write(tmp) writes the content to the temporary name given; the file
    then replaces path in one step. On an error the temporary file goes
    and an existing file at path stays as it was. The name keeps the
    extension, so PIL's save() picks the right format.
    """
    tmp = temp_path_for(path)
    try:
        write(tmp)
        finish_temp_file(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def resource_path(relative_path):
    """Get absolute path to resource."""
    # Required for using pyinstaller
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        base_path = os.path.join(sys._MEIPASS, 'Ortho4XP_Data')
    else:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

Preview_dir = resource_path("Previews")
Provider_dir = resource_path("Providers")
Extent_dir = resource_path("Extents")
Filter_dir = resource_path("Filters")
OSM_dir = resource_path("OSM_data")
Mask_dir = resource_path("Masks")
Imagery_dir = resource_path("Orthophotos")
Elevation_dir = resource_path("Elevation_data")
Geotiff_dir = resource_path("Geotiffs")
Patch_dir = resource_path("Patches")
Utils_dir = resource_path("Utils")
Tile_dir = resource_path("Tiles")
Tmp_dir = resource_path("tmp")
Overlay_dir = resource_path("yOrtho4XP_Overlays")
# The airport override pack (#123), a scenery pack of its own.
Airport_pack_dir = resource_path("yOrtho4XP_Airports")

##############################################################################
def short_latlon(lat, lon):
    strlat = "{:+.0f}".format(lat).zfill(3)
    strlon = "{:+.0f}".format(lon).zfill(4)
    return strlat + strlon


def round_latlon(lat, lon):
    strlatround = "{:+.0f}".format(floor(lat / 10) * 10).zfill(3)
    strlonround = "{:+.0f}".format(floor(lon / 10) * 10).zfill(4)
    return strlatround + strlonround


def long_latlon(lat, lon):
    strlat = "{:+.0f}".format(lat).zfill(3)
    strlon = "{:+.0f}".format(lon).zfill(4)
    strlatround = "{:+.0f}".format(floor(lat / 10) * 10).zfill(3)
    strlonround = "{:+.0f}".format(floor(lon / 10) * 10).zfill(4)
    return os.path.join(strlatround + strlonround, strlat + strlon)


def hem_latlon(lat, lon):
    hemisphere = "N" if lat >= 0 else "S"
    greenwichside = "E" if lon >= 0 else "W"
    return (
        hemisphere
        + "{:.0f}".format(abs(lat)).zfill(2)
        + greenwichside
        + "{:.0f}".format(abs(lon)).zfill(3)
    )


##############################################################################
def tile_dir(lat, lon):
    return "zOrtho4XP_" + short_latlon(lat, lon)


def build_dir(lat, lon, custom_build_dir):
    if not custom_build_dir:
        return os.path.join(Tile_dir, tile_dir(lat, lon))
    elif custom_build_dir.endswith(("/", "\\")):
        return os.path.join(custom_build_dir[:-1], tile_dir(lat, lon))
    else:
        return custom_build_dir


def osm_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon))


def mask_dir(lat, lon):
    return os.path.join(Mask_dir, long_latlon(lat, lon))


def patch_dir(lat, lon):
    return os.path.join(Patch_dir, long_latlon(lat, lon))


def input_node_file(tile):
    if tile.iterate:
        return os.path.join(
            tile.build_dir,
            "Data"
            + short_latlon(tile.lat, tile.lon)
            + "."
            + str(tile.iterate)
            + ".node",
        )
    else:
        return os.path.join(
            tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".node"
        )


def input_poly_file(tile):
    if tile.iterate:
        return os.path.join(
            tile.build_dir,
            "Data"
            + short_latlon(tile.lat, tile.lon)
            + "."
            + str(tile.iterate)
            + ".poly",
        )
    else:
        return os.path.join(
            tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".poly"
        )


def output_node_file(tile):
    return os.path.join(
        tile.build_dir,
        "Data"
        + short_latlon(tile.lat, tile.lon)
        + "."
        + str(tile.iterate + 1)
        + ".node",
    )


def output_ele_file(tile):
    return os.path.join(
        tile.build_dir,
        "Data"
        + short_latlon(tile.lat, tile.lon)
        + "."
        + str(tile.iterate + 1)
        + ".ele",
    )


def alt_file(tile):
    if tile.iterate:
        return os.path.join(
            tile.build_dir,
            "Data"
            + short_latlon(tile.lat, tile.lon)
            + "."
            + str(tile.iterate)
            + ".alt",
        )
    else:
        return os.path.join(
            tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".alt"
        )


def apt_file(tile):
    return os.path.join(
        tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".apt"
    )


def weight_file(tile):
    return os.path.join(
        tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".weight"
    )


def lake_file(tile):
    """Step 1's flat lake levels for step 2 (#148)."""
    return os.path.join(
        tile.build_dir, "Data" + short_latlon(tile.lat, tile.lon) + ".lakes"
    )


def border_water_file(build_dir, lat, lon):
    """Step 1's lakes that reach over the tile's border, for step 3 (#284)."""
    return os.path.join(
        build_dir, "Data" + short_latlon(lat, lon) + ".border_water")


def mesh_file(build_dir, lat, lon):
    return os.path.join(build_dir, "Data" + short_latlon(lat, lon) + ".mesh")


def dsf_file(build_dir, lat, lon):
    return os.path.join(
        build_dir, "Earth nav data", long_latlon(lat, lon) + ".dsf"
    )


def tile_check_file(build_dir, lat, lon):
    """The result of step 3's tile check (#157): "ok" or its warnings."""
    return os.path.join(
        build_dir, "Ortho4XP_" + short_latlon(lat, lon) + "_check.txt"
    )


def imagery_record_file(build_dir, lat, lon):
    """Which of the tile's textures have pieces from other providers or
    lower levels (#185), so that a later provider change can refresh only
    those."""
    return os.path.join(
        build_dir, "Ortho4XP_" + short_latlon(lat, lon) + "_imagery.json"
    )


def obj_file(til_x_left, til_y_top, zoomlevel, provider_code):
    return os.path.join(
        Geotiff_dir,
        str(til_y_top)
        + "_"
        + str(til_x_left)
        + "_"
        + provider_code
        + str(zoomlevel)
        + ".obj",
    )


def mtl_file(til_x_left, til_y_top, zoomlevel, provider_code):
    return os.path.join(
        Geotiff_dir,
        str(til_y_top)
        + "_"
        + str(til_x_left)
        + "_"
        + provider_code
        + str(zoomlevel)
        + ".mtl",
    )


##############################################################################

##############################################################################
def preview(lat, lon, zoomlevel, provider_code):
    return os.path.join(
        Preview_dir,
        short_latlon(lat, lon) + "_" + provider_code + str(zoomlevel) + ".jpg",
    )


##############################################################################

##############################################################################
def custom_coastline(lat, lon):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_custom_coastline.osm.bz2",
    )


def custom_coastline_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon), "custom_coastline")


def custom_water(lat, lon):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_custom_water.osm.bz2",
    )


def custom_water_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon), "custom_water")


def osm_cached(lat, lon, cached_suffix):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_" + cached_suffix + ".osm.bz2",
    )


def osm_old_cached(lat, lon, query):
    subtags = query.split('"')
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon)
        + "_"
        + subtags[0][0:-1]
        + "_"
        + subtags[1]
        + "_"
        + subtags[3]
        + ".osm",
    )


##############################################################################
def base_file_name(lat, lon):
    return os.path.join(
        Elevation_dir, round_latlon(lat, lon), hem_latlon(lat, lon)
    )


##############################################################################

##############################################################################
def elevation_data(source, lat, lon):
    if source == "View":
        return base_file_name(lat, lon) + ".hgt"
    elif source == "SRTM":
        return base_file_name(lat, lon) + "_SRTMv3.hgt"
    elif source == "ALOS":
        return base_file_name(lat, lon) + "_ALOS3W30.tif"
    elif source == "NED1/3":
        return base_file_name(lat, lon) + "_NED13.tif"
    elif source == "NED1":
        return base_file_name(lat, lon) + "_NED1.tif"
    elif source == "ArcticDEM":
        return base_file_name(lat, lon) + "_ArcticDEM.tif"
##############################################################################

##############################################################################
def generic_tif(lat, lon):
    return base_file_name(lat, lon) + ".tif"


##############################################################################

##############################################################################
def viewfinderpanorama(lat, lon):
    return base_file_name(lat, lon) + ".hgt"


##############################################################################


##############################################################################

##############################################################################
# In a tile's mask folder: the masks of the blocks just beyond its border
# (#286), for X-Plane's water colour at the shore (O4_XP_Water) only.
MASKS_BEYOND = "beyond"


def legacy_mask(m_til_x_left, m_til_y_top):
    return str(m_til_y_top) + "_" + str(m_til_x_left) + ".png"

def distance_mask(m_til_x_left, m_til_y_top):
    return str(m_til_y_top) + "_" + str(m_til_x_left) + "_dist.png"


def mask_file(til_x_left, til_y_top, zoomlevel, provider_code):
    return (
        str(til_y_top) + "_" + str(til_x_left) + "_ZL" + str(zoomlevel) + ".png"
    )


##############################################################################

##############################################################################
def jpeg_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code
):
    if provider_code == "g2xpl_16":
        file_name = (
            g2xpl_16_prefix
            + str(zoomlevel)
            + "_"
            + str(til_x_left)
            + "_"
            + str(2 ** zoomlevel - 16 - til_y_top)
            + g2xpl_16_suffix
            + ".jpg"
        )
    else:
        file_name = (
            str(til_y_top)
            + "_"
            + str(til_x_left)
            + "_"
            + provider_code
            + str(zoomlevel)
            + ".jpg"
        )
    return file_name


##############################################################################

##############################################################################
def jpeg_file_dir_from_attributes(lat, lon, zoomlevel, provider):
    if not provider:
        file_dir = "."
    elif provider["imagery_dir"] == "normal":
        file_dir = os.path.join(
            Imagery_dir,
            short_latlon(lat, lon),
            provider["code"] + "_" + str(zoomlevel),
        )
    elif provider["imagery_dir"] == "grouped":
        file_dir = os.path.join(
            Imagery_dir,
            long_latlon(lat, lon),
            provider["code"] + "_" + str(zoomlevel),
        )
    elif provider["imagery_dir"] == "code":
        file_dir = os.path.join(
            Imagery_dir,
            provider["code"],
            provider["code"] + "_" + str(zoomlevel),
        )
    else:
        file_dir = os.path.join(
            Imagery_dir,
            provider["imagery_dir"],
            provider["code"] + "_" + str(zoomlevel),
        )
    return file_dir


##############################################################################

##############################################################################
def dds_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code, file_ext="dds"
):
    if provider_code == "g2xpl_16":
        file_name = (
            g2xpl_16_prefix
            + str(zoomlevel)
            + "_"
            + str(til_x_left)
            + "_"
            + str(2 ** zoomlevel - 16 - til_y_top)
            + g2xpl_16_suffix
            + "."
            + file_ext
        )
    else:
        file_name = (
            str(til_y_top)
            + "_"
            + str(til_x_left)
            + "_"
            + provider_code
            + str(zoomlevel)
            + "."
            + file_ext
        )
    return file_name


##############################################################################

##############################################################################
def geotiff_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code
):
    return (
        str(til_y_top)
        + "_"
        + str(til_x_left)
        + "_"
        + provider_code
        + str(zoomlevel)
        + "-WGS84.tif"
    )


##############################################################################
