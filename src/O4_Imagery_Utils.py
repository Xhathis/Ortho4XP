import ast
import hashlib
import io
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from math import ceil, floor, gcd, log, pi, tan
from pathlib import Path
from types import SimpleNamespace

import numpy
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pyproj.exceptions import CRSError
import requests

import O4_Colour_Field as CF
import O4_Lake_Seams as SEAMS
import O4_Sea_Seams as SEA_SEAMS
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Grey_Pieces as GREY
import O4_Mask_Utils as MASK
import O4_Mesh_Utils as MESH
import O4_OSM_Utils as OSM
import O4_UI_Utils as UI
import O4_Watermark as WM
import O4_XP_Water as XPW
import O4_Vector_Utils as VECT
from O4_Parallel_Utils import parallel_execute

Image.MAX_IMAGE_PIXELS = 1000000000  # Not a decompression bomb attack!

has_URL = False
try:
    import O4_Custom_URL as URL

    has_URL = True
except Exception:
    try:
        # module loaded from a subdirectory of Extent for extent creation
        sys.path.append(os.path.join("../../Providers"))
        import O4_Custom_URL as URL

        has_URL = True
    except Exception as e:
        # User-editable code: any error in it must not stop Ortho4XP.
        UI.lvprint(
            0,
            "ERROR: Providers/O4_Custom_URL.py contains invalid code",
            f"({type(e).__name__}: {e}).",
            "The corresponding providers won't probably work.",
        )

http_timeout = 10
check_tms_response = False
max_connect_retries = 10
max_baddata_retries = 10
incomplete_imgs = {}
# Of incomplete_imgs: textures whose white parts are all places where the
# provider answered "no data" (404) at every zoom level asked; a retry
# cannot fill them (#116).
no_data_imgs = {}
# What a partly white texture left on disk, to delete before the retry:
# {tile coords: set of JPG paths} and {tile coords: set of DDS names}.
# A JPG filed by provider (imagery_dir=code: FO, DF, GL, ...) is not under
# the tile's imagery folder, and a combined provider's DDS (DFA) is not
# named like its layers' JPGs: both survived the retry (review
# 2026-12-23 step 3, S1; #249).
white_jpg_paths = {}
white_dds_names = {}
# Textures with parts taken COARSE_NOTE_FROM or more zoom levels below the
# one asked: {tile coords: {file name: coarsest zoom level used}} (#116).
coarse_imgs = {}
failed_conversions = []  # DDS that could not be converted (see build_tile)
# DDS not converted because COLOUR_REF's picture of the ground did not come
# (#288): missing imagery, not a broken conversion, so a batch tries the
# tile again later.
missing_references = []
# Waits before COLOUR_REF is asked again for a picture that did not come. A
# texture that waited in vain stops the others waiting for a while: in a
# long outage each of a tile's thousand textures would wait it out.
REFERENCE_WAITS = (5, 15, 40, 60)
REFERENCE_NO_WAIT = 600
_reference_down = [0.0]  # time.time() until which nobody waits


class ReferenceMissing(OSError):
    """COLOUR_REF's picture of a texture's ground could not be had."""


# A webmercator piece the provider has no image for (404) is cut from the
# next lower zoom level, down to MAX_DOWN_SAMPLE levels below the one asked.
# It was 5: GO2 has nothing finer than ZL9 in parts of Kane Basin (+79-070)
# and ZL12 at 82 N (+82-039's ZL18 airport cover), 6 below the zoom asked,
# so those textures stayed white and their tiles failed (2026-11-19, #116).
# A piece 8 levels down is one pixel of the coarse image: flat colour, but
# no white hole. Only textures that were white before change.
MAX_DOWN_SAMPLE = 8
COARSE_NOTE_FROM = 6  # the first level the old limit never reached
# Providers asked, in order, for a webmercator piece the texture's provider
# has no image for at the asked zoom level, before that provider's lower
# levels (#117). Where GO2 drops 2-3 levels (a quarter of the Arctic ZL15
# textures sampled on 2026-11-19), its pieces are a few blocks per piece
# while Arc has sharp imagery at the full level; at +82-039 Bing has ZL15
# where GO2 has ZL12. A fallback piece can differ in colour from its
# neighbours. Empty: off.
imagery_fallback = ["Arc", "BI"]
# A provider can also answer with an image that is only a lower level
# enlarged (#171): GO2 does over much of the Arctic, Patagonia and Labrador,
# blurred blocks with a "(c) Google" mark, where Arc or Bing have real
# detail at the asked level (2026-12-08: 165 of 180 such pieces sampled on
# +58-066, 142 of 220 on +65-067). An enlarged piece has coarse contrast
# but almost nothing finer than 2 px: the mean grey difference between the
# piece and its own half resolution is below ENLARGED_DETAIL while the 16 x
# 16 block means vary by ENLARGED_CONTRAST or more (featureless water, snow
# and cloud have no coarse contrast and are left alone). Measured on built
# textures: enlarged GO2 pieces 0.1-1.2, real Arc pieces >= 2.4. Such a
# piece is asked from imagery_fallback too, and replaced only by one that
# passes the test (smooth water stays smooth in every provider).
# Nor may it have one sharp edge: dark sea with a few ice floes has a low
# mean detail and coarse contrast too, but the floes' edges are sharp
# (99.9th percentile of the same difference: 51 grey levels in the median
# on +58-066's floe pieces, 6 on enlarged pieces in Labrador and
# Patagonia, and at most 32 on enlarged ones with bright snow patches or
# a mosaic seam); a fallback of another date there turned the floes into
# ghost blobs.
ENLARGED_DETAIL = 1.5
ENLARGED_CONTRAST = 6.0
ENLARGED_EDGE = 40.0
# Whether a texture takes them is decided once all its pieces are in: by
# the median difference of their coarse colours (16 x 16 block means, mean
# |RGB|) to the provider's own pieces, 12-17 where Arc matches GO2 in
# Labrador and Patagonia, 48 where Arc shows snow on +65-067's summer
# coast. A taken piece keeps the fallback's detail under the provider's
# coarse colours, so it fits its neighbours.
SWAP_COLOUR_MAX = 25.0
# Textures with pieces from a fallback provider:
# {tile coords: {file name: [provider codes]}} (#117).
fallback_imgs = {}
# Textures downloaded (JPG written) in this run: {tile coords: set of file
# names}. Their entries in the tile's imagery record are replaced (#185).
downloaded_imgs = {}
# Snow-free imagery (#178): GO2 shows late-winter snow (and sea ice) on
# ground where Bing or Arc have a summer image at the same zoom level
# (2026-12-10 sample of 29 tiles: 6% of the points with ground features,
# Alps, Norway, Andes, Greenland; 5 of 93 textures of +69-052). With
# snow_free_imagery on, a texture whose snow share (bright, unsaturated
# pixels) is SNOW_MIN or more is compared with the imagery_fallback
# providers: a preview two levels lower (16 pieces) first, then the whole
# texture; it is taken from the first whose snow share is SNOW_GAIN or
# more lower and whose image is real (asked level, detail). Glaciers and
# ice caps are white in every provider and stay as they are. At 0.2 the
# partly snowy textures at the edge of a winter block stayed winter
# (+47+011: 16 switched); at 0.08 the whole block turns summer (22), and
# none of the extra ones was worse.
snow_free_imagery = False
# Where no snow falls, white is sand, surf, salt or cloud, not snow (#191:
# a Bahamas build, +26-078, swapped white beach pieces for Arc's): within
# SNOW_LAT of the equator only tiles reaching SNOW_ALT (Hawaii's summits,
# the Andes, Kilimanjaro) are looked at.
SNOW_LAT = 30
SNOW_ALT = 2500.0
# Sharpest imagery (#189): where a texture's land is soft in the provider's
# image (haze, an old blurry capture, a blown-out white one), another
# provider is often sharper at the same spot (2026-12-12 evaluation: GO2
# beaten on land at +34+077, +76-081, +54+012, +63-019...). With
# sharpest_imagery on, a texture whose land pieces have a median detail
# below SHARP_OWN_MAX gets SHARP_SAMPLE of its land pieces compared with
# each sharpest_candidates provider; the sharpest, if SHARP_GAIN times the
# own and with no more snow, is confirmed on the whole texture and taken.
# Only land counts: over water waves and glint read as detail, and X-Plane
# draws its own water there (the step 3 mesh tells which pieces are land).
sharpest_imagery = False
sharpest_candidates = ["Arc@", "WB2015", "BI"]
SHARP_OWN_MAX = 3.5
SHARP_GAIN = 1.5
SHARP_SAMPLE = 6
SHARP_LAND_MIN = 4  # land pieces a texture needs to be judged
SHARP_SNOW_MAX = 0.01  # more snow than the own image by this: refused
# Snow is flat, not blurred: pieces SHARP_WHITE_MAX white or more are not
# land for the test (#199). Vatnajokull (+64-018): 47 of the 56 textures
# it would have swapped were 70%+ snow, each for a darker capture of the
# ice, a patchwork across the cap; a sharp texture with a snowfield read
# soft by its median. White is snow_free_imagery's, with its own rules.
SHARP_WHITE_MAX = 0.5
# (0.03 let Arc@ bring snow patches into +65+015, 2026-12-13)
# {tile coords: {file name: provider code}} (#189)
sharper_imgs = {}
# {tile coords: {file name: set of choices}}: textures whose snow_free or
# sharpest choice could not compare a candidate, its download failed (not
# "no data") (#241). They keep what the other candidates gave, and with
# #236 the neighbour copies that; the NOTE tells it from "no better one".
choice_fails = {}
SNOW_MIN = 0.08
SNOW_GAIN = 0.08
# Snow lies in whole areas; a town's pale roofs and streets, sand between
# shrubs and gravel are specks (#290). By its share of white pixels alone a
# town passed for snow: Cape Town lost 94 textures to an older, browner
# Arc@, and of 14 northern cities' ZL18 textures (2026-12-28) 44 of 109
# would have gone, Munich's summer for a leafless winter in 9 of 9, not one
# of them for snow. A texture must have SOLID_PIECES of its 16 x 16 pieces
# at SOLID_WHITE white or more: that refuses 48 of 59 such swaps and keeps
# 67 of 74 in the Alps, New Zealand and Patagonia (clouds pass as before).
# Large pale concrete (Calgary's airport) still passes; neither its
# brightness nor its rank in the alternative tells it from snow.
SOLID_PIECES = 8
SOLID_WHITE = 0.7
# On flat land pale things lie in whole areas too (#292): concrete aprons,
# gravel pits, harvested fields, sand, salt. Munich's airport and city
# (+48+011, 71 textures) went to a brown leafless Arc@ through a few of
# them, and 2,684 pieces of the fields around Milan to another season. All
# 13 such swaps measured in six Alpine tiles lay where the height range is
# under 1.6% of the texture's width, the snow on mountains from 2.4% on
# (mostly over 10%). Below FLAT_RELIEF white is snow only if hardly any
# green or brown ground shows (FLAT_GROUND_MAX): Greenland's coast and a
# glacier's front had 4-5%, Munich's apron 11%, fields and steppe 14-78%.
FLAT_RELIEF = 0.02
FLAT_GROUND_MAX = 0.08
# But a summer photo with a winter capture in part of it shows ground too
# (#300: the highland north of Vatnajokull, white squares of 4 km in brown
# land). Overexposed snow fills whole pieces with WINTER_WHITE or more in all
# channels: of 2,900 textures of cities, fields and deserts (Munich, Milan,
# Holland, Cape Town, Dubai, Luxor...) none has WINTER_PIECES of them, such
# textures 40 to 180. Then the ground beside it says nothing.
WINTER_WHITE = 225
WINTER_PIECES = 8
# A late spring capture's drifts are stripes that fill no piece (#303: the
# same highland, squares of white stripes beside bare summer land). Roofs,
# concrete and pale fields are bright in the cloudless colour reference too,
# the ground under a drift is dark there. White over DRIFT_GROUND or darker:
# 4 to 13% of such textures, at most 2.8% of 3,700 textures of 11 tiles
# with cities, fields and deserts.
DRIFT_WHITE = 215
DRIFT_GROUND = 90
DRIFTS_MIN = 0.04
# Small rectangles of such a capture (#304: 200 to 900 m, white or, in shade,
# blue, in summer photos of +64-016 and +61-150) are off the piece grid, and
# no block of snow_blocks: too little white in the pieces they touch. Their
# edges are straight: BIT_RUN cells (128 x 128 a texture) or more from corner
# to corner on average, clouds, drifts and snowfields 2.5 at most but for two
# of 700 in 4,300 textures of 20 tiles. BIT_CELLS: the smallest, BIT_WHITE of
# it white (blue alone is water or a field). Not among other snow (BIT_REST).
BIT_CELLS = 12
BIT_RUN = 3.0
BIT_WHITE = 0.15
# One that touches a drift is found as a rectangle in the group: BIT_SIDE
# cells or more a side, clear of white all along its sides but one.
BIT_SIDE = 3
BIT_CLEAR = 0.7  # of its sides together
BIT_REST = 0.05
# A block of snow pieces there needs this many pieces and this much white.
FLAT_BLOCK_MIN = 8
FLAT_BLOCK_WHITE = 0.5
# A texture with less snow than SNOW_MIN but this much or more, beside a
# texture of its region taken whole, joins that region (#235): at ENRA
# (+66+014, flown 2026-12-21) GO2's late spring capture with 6% snow
# patches and clouds stayed between Arc's summer textures its neighbours
# (8% and more) were taken from, straight snow edges along the texture
# borders. 186 such textures (3-8%) lay beside swaps in 11 pilot tiles.
# They join only the region beside them, never one through another.
SNOW_JOIN_MIN = 0.03
# Candidates whose previews are within SNOW_TIE of the least white one are
# taken in imagery_fallback order (#202): +47+011's 22992_34816 went to BI
# at 2% white over Arc at 5.5%, and BI shows snow in shade teal, cyan
# streaks a white test cannot see (too dark and saturated; a colour test
# for it also hit 16 of 177 summer textures: blue-cast forest, water).
# The least-white rule is for clouds, which differ by far more.
SNOW_TIE = 0.05
# A winter blue texture (#204) joining a region counts only the snow its
# alternative has on ground that is dark in its own image (min RGB below
# ADDED_DARK): Arc's bright roofs and quarries at ZL18 are bright in both,
# and at Innsbruck (91952_139360) made 7% snow against GO2's 0.5%.
ADDED_DARK = 140
# Textures taken whole from another provider for less snow:
# {tile coords: {file name: provider code}} (#178).
snow_free_imgs = {}
# Snow pieces (#179, same setting): GO2 mosaics winter captures into summer
# textures on its piece grid, white rectangles too small for the whole
# texture to count as snowy (+66+014 near Mo i Rana, 2026-12-11). A block
# of pieces at PIECE_SNOW_MIN snow or more whose ring of neighbours is
# snow-free (PIECE_RING_MAX) is taken from the first fallback provider
# that has every piece of it at the asked level with real detail and
# PIECE_SNOW_GAIN less snow; its colours follow the ground around it (a
# smooth field of the colour difference on the ring). Without the ring
# test single summer pieces were cut into snowy mountain sides (+66+014:
# 351 of 400 snowy pieces "would swap"); with it, 41 blocks on +66+014, 23
# on +60+006, 31 on +47+011. PIECE_SNOW_MIN is low so that the partly white
# pieces at a block's edge (a capture's border is not on the piece grid)
# join the block instead of making its ring snowy. Of the providers that
# pass, the one with the least white in the block is taken (a cloud in
# the first one's pieces read as "an odd snow patch", 2026-12-11).
PIECE_SNOW_MIN = 0.1
# White a block needs on average, its shade apart (#290): the shade test
# alone also takes hazy fields, villages and grey ground, and such blocks
# were swapped for another season's field in squares. In 219 swapped blocks
# (Cape, New Zealand, Patagonia, +47+011) those under this were damage but
# for a few, those over it snow or cloud.
BLOCK_WHITE_MIN = 0.08
PIECE_SNOW_GAIN = 0.25
PIECE_SHADE_GAIN = 0.12  # winter_gain: snow in a forest's shade
PIECE_SHADE_KEEP = 0.5
PIECE_SHADE_WHITE = 0.02
SHADE_MIN = 95  # winter_masks: snow in shade
SHADE_SAT = 0.25
PIECE_RING_MAX = 0.05
PIECE_BLOCK_MAX = 24
# A ring piece with this much snow at full resolution (a 2 px white line
# along its border is 0.8%) is taken with the block (#179).
PIECE_EDGE_SNOW = 0.005
PIECE_WATER_DIFF = 0.1  # a fallback piece whose water differs from the
# texture's in more of its cells stays out (a reservoir at another level)
# {tile coords: {file name: {provider code: pieces}}} (#179).
snow_free_pieces = {}
# Grey placeholders (#207, O4_Grey_Pieces): GO2's grey-white grain pieces
# over water replaced by the first imagery_fallback provider with a clean
# piece there, colour matched on the pieces around them. Step 3 only (the
# mesh tells where the water is).
grey_placeholders = False
# {tile coords: {file name: {provider code: pieces}}} (#207).
grey_pieces = {}
# Snow regions (#203, same setting): textures are swapped one by one, so an
# ice cap became a patchwork of BI, Arc and Arc@ squares among GO2's white
# ones, with straight seams (+64-018, lab199: 52 BI, 39 Arc, 18 Arc@). After
# a tile's downloads, every group of adjacent snowy textures (own snow
# SNOW_MIN or more) with a swap in it takes one provider, the one most of
# its swaps took: each texture of the group that does not have it yet is
# fetched from it and kept if it has real detail at the asked level and
# no more snow than the texture has now (SNOW_TIE). The group's white
# interior, white in every provider, joins too, so the summer picture runs
# up to the firn line without a seam.
# Winter blue (#204): a winter capture in low sun shows the snow in shade
# blue (+47+011 22992_34832, median 60/88/109; the Inn valley's frozen
# fields beside it blue-grey), which neither snow test counts (1.7% white),
# so it stayed GO2's winter among the region's summer textures. Blue
# without vegetation is no proof of winter: summer haze over Slovenia's
# forests looks the same (0.7% vegetation in its blue pieces). So such a
# texture only joins a region through a swapped neighbour, never starts
# one: on +47+011 that took exactly the two winter textures (vegetation
# 0.1% and 0.7%; the hazy summer textures beside swaps 4.1-5.1%).
BLUE_PIECE = 0.4  # a piece is blue with this share of blue-cast pixels
BLUE_PIECES_MIN = 40  # of 256
BLUE_VEG_MAX = 0.02  # vegetation share in the blue pieces, at most
# {tile coords: {file name: {"dir", "attrs", "now", "snowy", "blue",
# "light"}}}: the textures downloaded in this run where snow is possible;
# "snowy": own snow >= SNOW_MIN in whole areas (#290), "blue": winter blue
# (#204), "light": other snow from SNOW_JOIN_MIN on (#235), "now": its share
# of the JPG written. The others are there for #205 (a higher level's
# texture follows the one it lies in).
snow_seen = {}
# #205: the Innsbruck airport cover (ZL18, GO2) stayed a patchwork of
# winter, autumn and summer captures over the ZL16 texture #204 took
# from Arc. Arc's ZL18 there differed from its ZL16 by 1.6-2.1 per
# channel at 128 px (the same capture), Arc@ and BI by 22-71.
COVER_SAME = 8.0
snow_region_lock = threading.Lock()
# #236: a texture across a tile border is downloaded by each tile into its
# own folder, and what its JPG gets (the snow regions of #203, the water
# and land of the tile's mesh) depends on the tile: the texture south of
# the ENRA reservoir, 16544_35488 across 15.0 E, was Arc whole in +66+014
# (its western neighbour, there only, was swapped) and GO2 with snow in
# +66+015, a straight seam along the tile border. A tile now takes such a
# texture's JPG from a neighbour that finished it under the same rules
# (IMAGERY_RULES and the settings acting at download, rules_tag), so both
# tiles show one picture; a batch never runs step 3 of two neighbours at
# once (O4_Tile_Utils), so the first one's JPG is final when the second
# looks. Raise IMAGERY_RULES with any change to what a JPG holds: older
# JPGs are then not shared.
IMAGERY_RULES = 304
# {tile coords: {file name: (neighbour coords, attrs)}}: this run's
# textures taken from a neighbour; the snow regions count their choice but
# never fetch them again.
shared_imgs = {}

# #180: every texture's colour is drawn toward one reference at a coarse
# scale (O4_Colour_Field): GO2 textures of one tile differ in tint and
# many have a blue cast. The reference is EOX's cloudless Sentinel-2
# mosaic at the texture's zoom level - 4 (one 256 px piece covers a
# texture), kept on disk next to EOX's other imagery.
colour_field = False
COLOUR_REF = "EOX"
# The 2023 mosaic is overexposed, green and full of spring snow north of
# ~74.5 N (Ellesmere's brown land came out teal in blotches), and Greenland's
# ice sheet is a flat white mask in it. The first edition (2016) shows both
# in summer, up to 82.8 N where the satellite's cover ends (#296).
COLOUR_REF_NORTH = "EOX16"
NORTH_LAT = (71.0, 73.5)  # its share goes from 0 to 1 between these
NORTH_END = (81.2, 82.0)  # no correction from the second on: blue shadows
# near the end of the cover, white beyond; GL's photos there need none
MASK_BOX = (59.0, 84.0, -75.0, -10.0)  # Greenland: lat, lat, lon, lon
MASK_WHITE = 253  # all channels: the mask
# #181: inland water (lakes, wide rivers) faded into the reference's water
# colour away from the shore (O4_Colour_Field.lake_fade)
lake_fade = False
# #183: GO2's capture seams on inland water levelled out (O4_Lake_Seams)
lake_seams = False
# #192: and on the sea (O4_Sea_Seams)
sea_seams = False
# #182: Google's "(c) <year> Google" taken out of GO2 pieces (O4_Watermark)
remove_watermarks = False
# {tile coords: {file name: marks removed}} (#182)
watermark_imgs = {}


class ImageryReport:
    """What the pieces of one texture (or probe) got, filled in by its
    download threads; read once they are done."""

    def __init__(self):
        self.no_data = 0  # pieces white: 404 at every zoom level asked
        self.failed = 0  # pieces white for any other reason
        self.coarsest_zl = None  # lowest zoom level a piece came from
        self.down_sample = 0  # how far below the asked zoom level that is
        self.fallbacks = set()  # codes of the fallback providers used
        # (til_x, til_y, code, fallback piece, provider piece) for pieces
        # the provider only had enlarged (#171), decided per texture; only
        # gathered for a caller that takes them (build_texture_from_tilbox)
        self.takes_offers = False
        self.offers = []
        self._lock = threading.Lock()

    def fell_back(self, code):
        with self._lock:
            self.fallbacks.add(code)

    def offer(self, til_x, til_y, code, image, own):
        with self._lock:
            self.offers.append((til_x, til_y, code, image, own))

    def take_offers(self, big_image, til_x_min, til_y_min, size):
        """Paste the fallback pieces offered for enlarged ones into
        big_image (#171), colour matched to the provider's own pieces, if
        their colours agree with them on the whole (median coarse colour
        difference at most SWAP_COLOUR_MAX): a fallback taken in another
        season (snow on +65-067's coast in Arc, summer in GO2) would make
        a patchwork, so the whole texture keeps the provider's then.
        Returns the number of pieces pasted."""
        (offers, self.offers) = (self.offers, [])
        if not offers:
            return 0
        diff = numpy.median([colour_difference(own, image)
                             for (_, _, _, image, own) in offers])
        if diff > SWAP_COLOUR_MAX:
            return 0
        for (til_x, til_y, code, image, own) in offers:
            big_image.paste(colour_matched(image, own),
                            ((til_x - til_x_min) * size,
                             (til_y - til_y_min) * size))
            self.fell_back(code)
        return len(offers)

    def got(self, zoomlevel, down_sample):
        with self._lock:
            if down_sample > self.down_sample:
                (self.down_sample, self.coarsest_zl) = (down_sample, zoomlevel)

    def missed(self, no_data):
        with self._lock:
            if no_data:
                self.no_data += 1
            else:
                self.failed += 1

    def only_no_data(self):
        """True when every white piece is a place without imagery."""
        return self.no_data > 0 and self.failed == 0


user_agent_generic = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:52.0) Gecko/20100101 Firefox/52.0"
)
request_headers_generic = {
    "User-Agent": user_agent_generic,
    "Accept": "*/*",
    "Connection": "keep-alive",
    "Accept-Encoding": "gzip, deflate",
}

if "dar" in sys.platform:
    dds_convert_cmd = os.path.join(
        FNAMES.resource_path("Utils"), "mac", "DDSTool"
    )
    gdal_transl_cmd = "gdal_translate"
    gdalwarp_cmd = "gdalwarp"
elif "win" in sys.platform:
    dds_convert_cmd = os.path.join(
        FNAMES.resource_path("Utils"), "win", "nvcompress", "nvcompress.exe"
    )
    gdal_transl_cmd = "gdal_translate.exe"
    gdalwarp_cmd = "gdalwarp.exe"
else:
    #dds_convert_cmd = "nvcompress"
    dds_convert_cmd = os.path.join(
        FNAMES.resource_path("Utils"), "lin", "nvcompress"
        )
    gdal_transl_cmd = "gdal_translate"
    gdalwarp_cmd = "gdalwarp"


################################################################################
#
#  PART I : Initialization of providers, extents, and color filters
#
################################################################################

providers_dict = {}
combined_providers_dict = {}
local_combined_providers_dict = {}
extents_dict = {"global": {"dir": None, "code": "global"}}
color_filters_dict = {"none": []}
_failed_color_filters = set()  # filters already reported as failing

################################################################################
def literal_with_names(text, names):
    """ast.literal_eval of text, where the given bare names stand for values.

    For values in provider files that used to go through eval(): only
    literals and these names, no calls or other code (#84).
    """
    tree = ast.parse(text.strip(), mode="eval")

    class _Names(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id in names:
                return ast.copy_location(ast.Constant(names[node.id]), node)
            return node

    return ast.literal_eval(_Names().visit(tree))


################################################################################

################################################################################
def initialize_extents_dict():
    for dir_name in os.listdir(FNAMES.Extent_dir):
        if not os.path.isdir(os.path.join(FNAMES.Extent_dir, dir_name)):
            continue
        for file_name in os.listdir(os.path.join(FNAMES.Extent_dir, dir_name)):
            if "." not in file_name or file_name.split(".")[-1] != "ext":
                continue
            extent_code = file_name.split(".")[0]
            extent = {}
            with open(
                os.path.join(FNAMES.Extent_dir, dir_name, file_name),
                "r",
                encoding="utf-8",
            ) as f:
                valid_extent = True
                for line in f.readlines():
                    line = line[:-1]
                    if "#" in line:
                        line = line.split("#")[0]
                    if "=" not in line:
                        continue
                    # (no try needed: "=" is in line, so this cannot fail)
                    key = line.split("=")[0]
                    value = line[len(key) + 1 :]
                    extent[key] = value
                    # structuring data
                    if key == "epsg_code":
                        try:
                            GEO.record_epsg(int(value))
                        except (ValueError, CRSError):
                            # HACK for Slovenia
                            if int(value) == 102060:
                                GEO.record_epsg(3912)
                            else:
                                UI.lvprint(0, "Error in epsg code for extent", extent_code)
                                valid_extent = False
                    elif key == "mask_bounds":
                        try:
                            extent[key] = [float(x) for x in value.split(",")]
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading mask bounds for extent",
                                extent_code,
                            )
                            valid_extent = False
                    elif key == "buffer_width":
                        try:
                            extent[key] = float(value)
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading mask buffer width for extent",
                                extent_code,
                            )
                            valid_extent = False
                    elif key == "mask_width":
                        try:
                            extent[key] = float(value)
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading mask width for extent",
                                extent_code,
                            )
                            valid_extent = False
                if valid_extent:
                    extent["code"] = extent_code
                    extent["dir"] = dir_name
                    extents_dict[extent_code] = extent
                else:
                    UI.lvprint(0, "Error in reading extent definition file for", file_name)
                    pass


################################################################################

################################################################################
def initialize_color_filters_dict():
    for file_name in os.listdir(FNAMES.Filter_dir):
        if "." not in file_name or file_name.split(".")[-1] != "flt":
            continue
        color_code = file_name.split(".")[0]
        with open(os.path.join(FNAMES.Filter_dir, file_name), "r") as f:
            valid_color_filters = True
            color_filters = []
            for line in f.readlines():
                line = line[:-1]
                if "#" in line:
                    line = line.split("#")[0]
                if not line:
                    continue
                try:
                    items = line.split()
                    color_filters.append([items[0]] + [float(x) for x in items[1:]])
                except ValueError:
                    valid_color_filters = False
            if valid_color_filters:
                color_filters_dict[color_code] = color_filters
            else:
                UI.lvprint(
                    0,
                    "Could not understand color filter ",
                    color_code,
                    ", skipping it.",
                )
                pass


################################################################################

################################################################################
def initialize_providers_dict():
    for dir_name in os.listdir(FNAMES.Provider_dir):
        if not os.path.isdir(os.path.join(FNAMES.Provider_dir, dir_name)):
            continue
        for file_name in os.listdir(
            os.path.join(FNAMES.Provider_dir, dir_name)
        ):
            if "." not in file_name or file_name.split(".")[-1] != "lay":
                continue
            provider_code = file_name.split(".")[0]
            provider = {}
            with open(
                os.path.join(FNAMES.Provider_dir, dir_name, file_name), "r"
            ) as f:
                valid_provider = True
                for line in f.readlines():
                    line = line.strip()
                    if "#" in line:
                        if line[0] == "#":
                            continue
                        else:
                            line = line.split("#")[0]
                    if "=" not in line:
                        continue
                    items = line.split("=")
                    key = items[0].strip()
                    value = "=".join(items[1:]).strip()
                    provider[key] = value
                    # structuring data
                    if key == "request_type" and value not in [
                        "wms",
                        "wmts",
                        "tms",
                        "local_tms",
                    ]:
                        UI.vprint(
                            0,
                            "Unknown request_type field for provider",
                            provider_code,
                            ":",
                            value,
                        )
                        valid_provider = False
                    if key == "grid_type" and value not in ["webmercator"]:
                        UI.vprint(
                            0,
                            "Unknown grid_type field for provider",
                            provider_code,
                            ":",
                            value,
                        )
                        valid_provider = False
                    elif key == "fake_headers":
                        try:
                            # A dict literal; eval() ran any code in a
                            # .lay file shared on a forum (#84). Some .lay
                            # files name user_agent_generic in it.
                            provider[key] = literal_with_names(
                                value, {"user_agent_generic": user_agent_generic}
                            )
                            if type(provider[key]) is not dict:
                                UI.lvprint(
                                    0,
                                    "Definition of fake headers for provider",
                                    provider_code,
                                    "not valid.",
                                )
                                valid_provider = False
                        except Exception:
                            UI.lvprint(
                                0,
                                "Definition of fake headers for provider",
                                provider_code,
                                "not valid.",
                            )
                            valid_provider = False
                    elif key == "epsg_code":
                        try:
                            GEO.record_epsg(int(value))
                        except (ValueError, CRSError):
                            # HACK for Slovenia
                            if int(value) == 102060:
                                GEO.record_epsg(3912)
                            else:
                                UI.vprint(
                                    0,
                                    "Error in epsg code for provider",
                                    provider_code,
                                )
                                valid_provider = False
                    elif key == "in_GUI":
                        try:
                            provider["in_GUI"] = ast.literal_eval(value)
                            if not isinstance(provider["in_GUI"], bool):
                                UI.vprint(
                                    0,
                                    "Error in GUI status for provider",
                                    provider_code,
                                )
                                provider["in_GUI"] = True
                        except Exception:
                            UI.vprint(
                                0, "Error in GUI status for provider", provider_code
                            )
                            provider["in_GUI"] = True
                    elif key == "image_type":
                        pass
                    elif key == "url_prefix":
                        pass
                    elif key == "url_template":
                        pass
                    elif key == "layers":
                        pass
                    elif key in ["wms_size", "tile_size"]:
                        try:
                            provider[key] = int(value)
                            if provider[key] < 100 or provider[key] > 10000:
                                UI.lvprint(
                                    0,
                                    "Wm(t)s size for provider ",
                                    provider_code,
                                    "seems off limits, provider skipped.",
                                )
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading wms size for provider",
                                provider_code,
                            )
                            valid_provider = False
                    elif key in ["wms_version", "wmts_version"]:
                        if len(value.split(".")) < 2:
                            UI.lvprint(
                                0,
                                "Error in reading wms version for provider",
                                provider_code,
                            )
                            valid_provider = False
                    elif key == "top_left_corner":
                        try:
                            provider[key] = [
                                numpy.array([float(x) for x in value.split()])
                                for _ in range(40)
                            ]
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading top left corner for provider",
                                provider_code,
                            )
                            valid_provider = False
                    elif key == "scaledenominator":
                        try:
                            provider[key] = numpy.array(
                                [float(x) for x in value.split()]
                            )
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading scaledenominator for provider",
                                provider_code,
                            )
                            valid_provider = False
                    elif key == "tilematrixset":
                        pass
                    elif key == "resolutions":
                        try:
                            provider[key] = numpy.array(
                                [float(x) for x in value.split()]
                            )
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading resolutions for provider",
                                provider_code,
                            )
                            valid_provider = False
                    elif key == "max_threads":
                        # The raw string used to stay in the dict and crash the
                        # downloads later (int("many")); 0 workers downloaded
                        # nothing. Drop bad values so the default (16) applies.
                        try:
                            provider[key] = int(value)
                            if provider[key] < 1:
                                raise ValueError
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Error in reading max_threads for provider",
                                provider_code,
                                ": not a positive integer, using the default.",
                            )
                            del provider[key]
                    elif key == "extent":
                        pass
                    elif key == "color_filters":
                        if value not in color_filters_dict:
                            UI.lvprint(
                                0,
                                "Error in reading color_filter for provider",
                                provider_code,
                                ". Assuming none.",
                            )
                            provider[key] = "none"
                    elif key == "imagery_dir":
                        if value not in ("grouped", "normal", "code"):
                            UI.lvprint(
                                0,
                                "Error in reading imagery_dir for provider",
                                provider_code,
                                ". Assuming grouped.",
                            )
                            provider[key] = "grouped"
                if ("request_type" in provider) and (
                    provider["request_type"] == "wmts"
                ):
                    try:
                        tilematrixsets = read_tilematrixsets(
                            os.path.join(
                                FNAMES.Provider_dir,
                                dir_name,
                                "capabilities_" + provider_code + ".xml",
                            )
                        )
                    except Exception:
                        try:
                            tilematrixsets = read_tilematrixsets(
                                os.path.join(
                                    FNAMES.Provider_dir,
                                    dir_name,
                                    "capabilities.xml",
                                )
                            )
                        except Exception:
                            UI.lvprint(
                                0,
                                "Error in reading capabilities for provider",
                                provider_code,
                            )
                            valid_provider = False
                    if valid_provider:
                        try:
                            tms_found = False
                            for tilematrixset in tilematrixsets:
                                if (
                                    tilematrixset["identifier"]
                                    == provider["tilematrixset"]
                                ):
                                    provider["tilematrixset"] = tilematrixset
                                    tms_found = True
                                    break
                            if tms_found:
                                provider["scaledenominator"] = numpy.array(
                                    [
                                        float(x["ScaleDenominator"])
                                        for x in provider["tilematrixset"][
                                            "tilematrices"
                                        ]
                                    ]
                                )
                                provider["top_left_corner"] = [
                                    [float(x) for x in y["TopLeftCorner"].split()]
                                    for y in provider["tilematrixset"][
                                        "tilematrices"
                                    ]
                                ]
                            else:
                                UI.lvprint(0, "no tilematrixset found")
                                valid_provider = False
                        except Exception:
                            UI.lvprint(
                                0,
                                "Error in reading capabilities for provider",
                                provider_code,
                            )
                            valid_provider = False
                if valid_provider:
                    provider["code"] = provider_code
                    provider["directory"] = dir_name
                    if "in_GUI" not in provider:
                        provider["in_GUI"] = True
                    if "image_type" not in provider:
                        provider["image_type"] = "jpeg"
                    if "extent" not in provider:
                        provider["extent"] = "global"
                    if "color_filters" not in provider:
                        provider["color_filters"] = "none"
                    if "imagery_dir" not in provider:
                        provider["imagery_dir"] = "grouped"
                    if "scaledenominator" in provider:
                        units_per_pix = (
                            0.00028
                            if provider["epsg_code"] not in ["4326"]
                            else 2.5152827955e-09
                        )
                        provider["resolutions"] = (
                            units_per_pix * provider["scaledenominator"]
                        )
                    if ("grid_type" in provider) and provider[
                        "grid_type"
                    ] == "webmercator":
                        provider["request_type"] = "tms"
                        provider["tile_size"] = 256
                        provider["epsg_code"] = "3857"
                        provider["top_left_corner"] = [
                            [-20037508.34, 20037508.34] for i in range(0, 21)
                        ]
                        provider["resolutions"] = numpy.array(
                            [20037508.34 / (128 * 2 ** i) for i in range(0, 21)]
                        )
                    if "request_type" not in provider:
                        UI.vprint(
                            0,
                            "Error in reading provider definition ",
                            "file for",
                            file_name,
                        )
                    else:
                        providers_dict[provider_code] = provider
                else:
                    UI.vprint(
                        0,
                        "Error in reading provider definition file for",
                        file_name,
                    )


################################################################################

################################################################################
def initialize_combined_providers_dict():
    for file_name in os.listdir(FNAMES.Provider_dir):
        if "." not in file_name or file_name.split(".")[-1] != "comb":
            continue
        provider_code = file_name.split(".")[0]
        try:
            comb_list = []
            with open(os.path.join(FNAMES.Provider_dir, file_name), "r") as f:
                for line in f.readlines():
                    if "#" in line:
                        line = line.split("#")[0]
                    if not line[:-1]:
                        continue
                    layer_code, extent_code, color_code, priority = line[
                        :-1
                    ].split()
                    if layer_code not in providers_dict:
                        UI.lvprint(
                            0,
                            "Unknown provider in combined provider",
                            provider_code,
                            ":",
                            layer_code,
                        )
                        continue
                    if extent_code == "default":
                        extent_code = providers_dict[layer_code]["extent"]
                    if (extent_code not in extents_dict) or (
                        extent_code[0] == "!"
                        and (extent_code[1:] not in extents_dict)
                    ):
                        UI.lvprint(
                            0,
                            "Unknown extent in combined provider",
                            provider_code,
                            ":",
                            extent_code,
                        )
                        continue
                    if color_code == "default":
                        try:
                            color_code = providers_dict[layer_code]["color_filters"]
                        except KeyError:
                            UI.lvprint(
                                0,
                                "Unknown color filter in combined provider",
                                provider_code,
                                ":",
                                color_code,
                            )
                            continue
                    if color_code not in color_filters_dict:
                        try:
                            if color_code[0] == "L":
                                b = 1
                            elif color_code[0] == "D":
                                b = -1
                            else:
                                # Neither a named filter nor an L/D code: only
                                # this line is skipped (below). Without this, b
                                # was unbound and the UnboundLocalError dropped
                                # the whole combined provider (#64).
                                raise ValueError(color_code)
                            brightness = b * float(color_code[1:3])
                            contrast = float(color_code[4:6])
                            color_filters_dict[color_code] = [
                                ["brightness-contrast", brightness, contrast]
                            ]
                            if len(color_code) > 6:
                                saturation = float(color_code[7:9])
                                color_filters_dict[color_code].append(
                                    ["saturation", saturation]
                                )
                        except ValueError:
                            UI.lvprint(
                                0,
                                "Unknown color filter in combined provider",
                                provider_code,
                                ":",
                                color_code,
                            )
                            continue
                    if priority not in ["low", "medium", "high", "mask"]:
                        UI.lvprint(
                            0,
                            "Unknown priority in combined provider",
                            provider_code,
                            ":",
                            priority,
                        )
                        continue
                    comb_list.append(
                        {
                            "layer_code": layer_code,
                            "extent_code": extent_code,
                            "color_code": color_code,
                            "priority": priority,
                        }
                    )
            if comb_list:
                combined_providers_dict[provider_code] = comb_list
            else:
                UI.lvprint(
                    0,
                    "Combined provider",
                    provider_code,
                    "did not contained valid providers, skipped.",
                )
        except Exception:
            UI.lvprint(
                0,
                "Error reading definition of combined provider", provider_code
            )


################################################################################

################################################################################
def initialize_local_combined_providers_dict(tile):
    # This function will select from list of providers the only
    # ones whose coverage intersect the given tile.
    global local_combined_providers_dict
    UI.vprint(1, "-> Initializing providers with potential data on this tile.")
    local_combined_providers_dict = {}
    test_set = set([tile.default_website])
    for region in tile.zone_list[:]:
        test_set.add(region[2])
    for provider_code in test_set.intersection(combined_providers_dict):
        comb_list = []
        for rlayer in combined_providers_dict[provider_code]:
            is_mask_layer = (
                (tile.lat, tile.lon, tile.mask_zl)
                if rlayer["priority"] == "mask"
                else False
            )
            if has_data(
                (tile.lon, tile.lat + 1, tile.lon + 1, tile.lat),
                rlayer["extent_code"],
                is_mask_layer,
            ):
                comb_list.append(rlayer)
        if not comb_list:
            UI.vprint(
                1,
                "Combined provider",
                provider_code,
                "did not contained data for this tile, exiting.",
            )
            return 0
        if len(comb_list) == 1:
            local_combined_providers_dict[provider_code] = comb_list
            continue
        # len(comb_list > 1)
        new_comb_list = []
        for rlayer in comb_list:
            name = rlayer["extent_code"]
            if name[0] == "!":
                name = name[1:]
            if extents_dict[name]["dir"] == "LowRes":
                new_rlayer = dict(rlayer)
                new_extent_code = (
                    name + "_" + FNAMES.short_latlon(tile.lat, tile.lon)
                )
                new_rlayer["extent_code"] = new_extent_code
                new_comb_list.append(new_rlayer)
                extents_dict[new_extent_code] = {
                    "dir": "Auto",
                    "code": new_extent_code,
                    "mask_bounds": [
                        tile.lon - 0.1,
                        tile.lat - 0.1,
                        tile.lon + 1.1,
                        tile.lat + 1.1,
                    ],
                }
                if os.path.exists(
                    os.path.join(
                        FNAMES.Extent_dir, "Auto", new_extent_code + ".png"
                    )
                ):
                    UI.vprint(1, "    Recycling layer mask for ", name)
                    continue
                UI.vprint(1, "    Building layer mask for ", name)
                # need to build the extent mask over that tile
                if not os.path.isdir(os.path.join(FNAMES.Extent_dir, "Auto")):
                    os.makedirs(os.path.join(FNAMES.Extent_dir, "Auto"))
                cached_file_name = os.path.join(
                    FNAMES.Extent_dir, "LowRes", name + ".osm.bz2"
                )
                pixel_size = 10
                try:
                    buffer_width = (
                        extents_dict[name]["buffer_width"] / pixel_size
                    )
                except KeyError:
                    buffer_width = 0.0
                try:
                    mask_width = int(
                        extents_dict[name]["mask_width"] / pixel_size
                    )
                except KeyError:
                    mask_width = int(100 / pixel_size)
                pixel_size = pixel_size / 111139
                vector_map = VECT.Vector_Map()
                osm_layer = OSM.OSM_layer()
                if not os.path.exists(cached_file_name):
                    UI.vprint(
                        0,
                        "Error, missing OSM data for extent code",
                        name,
                        ", exiting.",
                    )
                    del extents_dict[new_extent_code]
                    return 0
                osm_layer.update_dicosm(cached_file_name, None)
                multipolygon_area = OSM.OSM_to_MultiPolygon(osm_layer, 0, 0)
                del osm_layer
                if not multipolygon_area.area:
                    UI.vprint(
                        0,
                        "Error, erroneous OSM data for extent code",
                        name,
                        ", skipped.",
                    )
                    continue
                vector_map.encode_MultiPolygon(
                    multipolygon_area,
                    VECT.dummy_alt,
                    "WATER",
                    check=False,
                    cut=False,
                )
                vector_map.write_node_file(name + ".node")
                vector_map.write_poly_file(name + ".poly")
                MESH.triangulate(name, ".")
                (
                    (xmin, ymin, xmax, ymax),
                    mask_im,
                ) = MASK.triangulation_to_image(
                    name,
                    pixel_size,
                    (
                        tile.lon - 0.1,
                        tile.lat - 0.1,
                        tile.lon + 1.1,
                        tile.lat + 1.1,
                    ),
                )
                if buffer_width:
                    mask_im = mask_im.filter(
                        ImageFilter.GaussianBlur(buffer_width / 4)
                    )
                    if buffer_width > 0:
                        mask_im = Image.fromarray(
                            (
                                numpy.array(mask_im, dtype=numpy.uint8) > 0
                            ).astype(numpy.uint8)
                            * 255
                        )
                    else:  # buffer width can be negative
                        mask_im = Image.fromarray(
                            (
                                numpy.array(mask_im, dtype=numpy.uint8) == 255
                            ).astype(numpy.uint8)
                            * 255
                        )
                if mask_width:
                    mask_width += 1
                    img_array = numpy.array(mask_im, dtype=numpy.uint8)
                    kernel = numpy.ones(int(mask_width)) / int(mask_width)
                    kernel = numpy.array(range(1, 2 * mask_width))
                    kernel[mask_width:] = range(mask_width - 1, 0, -1)
                    kernel = kernel / mask_width ** 2
                    for i in range(0, len(img_array)):
                        img_array[i] = numpy.convolve(
                            img_array[i], kernel, "same"
                        )
                    img_array = img_array.transpose()
                    for i in range(0, len(img_array)):
                        img_array[i] = numpy.convolve(
                            img_array[i], kernel, "same"
                        )
                    img_array = img_array.transpose()
                    img_array[img_array >= 128] = 255
                    img_array[img_array < 128] *= 2
                    img_array = numpy.array(img_array, dtype=numpy.uint8)
                    mask_im = Image.fromarray(img_array)
                mask_im.save(
                    os.path.join(
                        FNAMES.Extent_dir, "Auto", new_extent_code + ".png"
                    )
                )
                for f in [
                    name + ".poly",
                    name + ".node",
                    name + ".1.node",
                    name + ".1.ele",
                ]:
                    try:
                        os.remove(f)
                    except OSError:
                        pass
            else:
                new_comb_list.append(rlayer)
        local_combined_providers_dict[provider_code] = new_comb_list
    UI.vprint(2, "     Done.")
    return 1


################################################################################

################################################################################
def read_tilematrixsets(file_name):
    with open(file_name, "r") as f:

        def xml_decode(line):
            field = line.split("<")[1].split(">")[0]
            str_value = line.split(">")[1].split("<")[0]
            return [field, str_value]

        tilematrixsets = []
        line = f.readline()
        while line:
            if line.strip() == "<TileMatrixSet>":
                tilematrixset = {}
                tilematrixset["tilematrices"] = []
                line = f.readline()
                while not line.strip() == "</TileMatrixSet>":
                    if line.strip() == "<TileMatrix>":
                        tilematrix = {}
                        line = f.readline()
                        while not line.strip() == "</TileMatrix>":
                            field, str_value = xml_decode(line)
                            if "Identifier" in field:
                                field = "identifier"
                            tilematrix[field] = str_value
                            line = f.readline()
                        tilematrixset["tilematrices"].append(tilematrix)
                    elif "Identifier" in line:
                        field, str_value = xml_decode(line)
                        tilematrixset["identifier"] = str_value
                    line = f.readline()
                tilematrixsets.append(tilematrixset)
            else:
                pass
            line = f.readline()
    return tilematrixsets


################################################################################

################################################################################
def has_data(
    bbox,
    extent_code,
    return_mask=False,
    mask_size=(4096, 4096),
    is_sharp_resize=False,
    is_mask_layer=False,
):
    # This function checks wether a given provider has data instersecting the
    # given bbox.
    # It returns either False or True or (in the latter case) the mask image
    # over the bbox and properly resized according to input parameter.
    # is_sharp_resize determines if the upsamplique of the extent mask is
    # nearest (good when sharp transitions are ) or bicubic (good in all other
    # cases)
    # is_mask_layer (assuming EPSG:4326) allows to "multiply" extent masks
    # with water masks, this is a smooth alternative for the old
    # sea_texture_params.
    # IMPORTANT 1 : THE EXTENT AND THE BBOX NEED TO BE USING THE SAME REFERENCE
    # FRAME (e.g. ESPG CODE)
    # IMPORTANT 2 : (x0,y0) is the top-left corner, (x1,y1) is the bottom-right
    (x0, y0, x1, y1) = bbox
    try:
        # global layers need special treatment
        if extent_code == "global" and (not is_mask_layer or (x1 - x0) == 1):
            return (not return_mask) or Image.new("L", mask_size, "white")
        if extent_code[0] == "!":
            extent_code = extent_code[1:]
            negative = True
        else:
            negative = False
        (xmin, ymin, xmax, ymax) = (
            extents_dict[extent_code]["mask_bounds"]
            if extent_code != "global"
            else (-180, -90, 180, 90)
        )
        if x0 > xmax or x1 < xmin or y0 < ymin or y1 > ymax:
            return negative
        if (not is_mask_layer) or (x1 - x0) == 1:
            mask_im = Image.open(
                os.path.join(
                    FNAMES.Extent_dir,
                    extents_dict[extent_code]["dir"],
                    extents_dict[extent_code]["code"] + ".png",
                )
            ).convert("L")
            (sizex, sizey) = mask_im.size
            pxx0 = int((x0 - xmin) / (xmax - xmin) * sizex)
            pxx1 = int((x1 - xmin) / (xmax - xmin) * sizex)
            pxy0 = int((ymax - y0) / (ymax - ymin) * sizey)
            pxy1 = int((ymax - y1) / (ymax - ymin) * sizey)
            if not return_mask:
                pxx0 = max(-1, pxx0)
                pxx1 = min(sizex, pxx1)
                pxy0 = max(-1, pxy0)
                pxy1 = min(sizey, pxy1)
            mask_im = mask_im.crop((pxx0, pxy0, pxx1, pxy1))
            if negative:
                mask_im = ImageOps.invert(mask_im)
            if not mask_im.getbbox():
                return False
            if not return_mask:
                return True
            if is_sharp_resize:
                return mask_im.resize(mask_size)
            else:
                return mask_im.resize(mask_size, Image.Resampling.BICUBIC)
        else:
            # following code only visited when is_mask_layer is True
            # in which case it is passed as (lat,lon,mask_zl)
            # check if sea mask file exists
            (lat, lon, mask_zl) = is_mask_layer
            (m_tilx, m_tily) = GEO.wgs84_to_orthogrid(
                (y0 + y1) / 2, (x0 + x1) / 2, mask_zl
            )
            if os.path.isdir(
                os.path.join(FNAMES.mask_dir(lat, lon), "Combined_imagery")
            ):
                check_dir = os.path.join(
                    FNAMES.mask_dir(lat, lon), "Combined_imagery"
                )
            else:
                check_dir = FNAMES.mask_dir(lat, lon)
            if not os.path.isfile(
                os.path.join(check_dir, FNAMES.legacy_mask(m_tilx, m_tily))
            ):
                return False
            # build extent mask_im
            if extent_code != "global":
                mask_im = Image.open(
                    os.path.join(
                        FNAMES.Extent_dir,
                        extents_dict[extent_code]["dir"],
                        extents_dict[extent_code]["code"] + ".png",
                    )
                ).convert("L")
                (sizex, sizey) = mask_im.size
                pxx0 = int((x0 - xmin) / (xmax - xmin) * sizex)
                pxx1 = int((x1 - xmin) / (xmax - xmin) * sizex)
                pxy0 = int((ymax - y0) / (ymax - ymin) * sizey)
                pxy1 = int((ymax - y1) / (ymax - ymin) * sizey)
                mask_im = mask_im.crop((pxx0, pxy0, pxx1, pxy1))
                if negative:
                    mask_im = ImageOps.invert(mask_im)
                if not mask_im.getbbox():
                    return False
                if is_sharp_resize:
                    mask_im = mask_im.resize(mask_size)
                else:
                    mask_im = mask_im.resize(mask_size, Image.Resampling.BICUBIC)
            else:
                mask_im = Image.new("L", mask_size, "white")
            # build sea mask_im2
            (ymax, xmin) = GEO.gtile_to_wgs84(m_tilx, m_tily, mask_zl)
            (ymin, xmax) = GEO.gtile_to_wgs84(m_tilx + 16, m_tily + 16, mask_zl)
            mask_im2 = Image.open(
                os.path.join(check_dir, FNAMES.legacy_mask(m_tilx, m_tily))
            ).convert("L")
            (sizex, sizey) = mask_im2.size
            pxx0 = int((x0 - xmin) / (xmax - xmin) * sizex)
            pxx1 = int((x1 - xmin) / (xmax - xmin) * sizex)
            pxy0 = int((ymax - y0) / (ymax - ymin) * sizey)
            pxy1 = int((ymax - y1) / (ymax - ymin) * sizey)
            mask_im2 = mask_im2.crop((pxx0, pxy0, pxx1, pxy1)).resize(
                mask_size, Image.Resampling.BICUBIC
            )
            # invert it
            mask_array2 = 255 - numpy.array(mask_im2, dtype=numpy.uint8)
            # let full sea down (if you wish to...)
            # mask_array2[mask_array2==255]=0
            #  combine (multiply) both
            mask_array = numpy.array(mask_im, dtype=numpy.uint16)
            mask_array = (mask_array * mask_array2 / 255).astype(numpy.uint8)
            mask_im = Image.fromarray(mask_array).convert("L")
            if not mask_im.getbbox():
                return False
            if not return_mask:
                return True
            return mask_im
    except Exception as e:
        UI.vprint(1, "Could not test coverage of ", extent_code, " !!!")
        UI.vprint(2, e)
        return False


################################################################################

################################################################################
#
#  PART II : Methods to download and build textures
#
################################################################################

################################################################################
def _server_retry_wait(r, tries_before):
    """Seconds to wait before asking an imagery server again (#86).

    2 s after a server error, as before. After HTTP 429 (rate limited) or
    503 (overloaded) the server's Retry-After when it sends one, else a
    wait doubling from 2 s with each try; 2 to 60 s.
    """
    if r.status_code not in (429, 503):
        return 2
    try:
        wait = float(r.headers.get("Retry-After", ""))
    except ValueError:
        wait = 2 * 2 ** tries_before
    return min(max(wait, 2), 60)


def _sleep_unless_stopped(seconds, step=0.25):
    """Sleep, but return False as soon as Stop is pressed."""
    while seconds > 0:
        if UI.red_flag:
            return False
        time.sleep(min(step, seconds))
        seconds -= step
    return not UI.red_flag


def http_request_to_image(width, height, url, request_headers, http_session):
    # Sessions made here after a connection failure belong to this call and
    # are closed when it ends (with their sockets); the one passed in is
    # shared by all the download threads of the texture and stays open.
    own_sessions = []
    try:
        return _http_request_to_image(
            width, height, url, request_headers, http_session, own_sessions
        )
    finally:
        for session in own_sessions:
            session.close()


def _http_request_to_image(
    width, height, url, request_headers, http_session, own_sessions
):
    UI.vprint(
        3, "HTTP request issued :", url, "\nRequest headers :", request_headers
    )
    tentative_request = 0
    tentative_image = 0
    r = False
    while True:
        try:
            if request_headers:
                r = http_session.get(
                    url, timeout=http_timeout, headers=request_headers
                )
            else:
                r = http_session.get(url, timeout=http_timeout)
            status_code = str(r)
            status = r.status_code
            # Bing white image with small camera or Arcgis no data yet =>
            # try to downsample to lower ZL
            if ("Content-Length" in r.headers) and int(
                r.headers["Content-Length"]
            ) <= 2521:
                if (r.headers["Content-Length"] == "1033") and (
                    "virtualearth" in url
                ):
                    UI.vprint(3, url, r.headers)
                    return (0, "[404]")
                if (r.headers["Content-Length"] == "2521") and (
                    "arcgisonline" in url
                ):
                    UI.vprint(3, url, r.headers)
                    return (0, "[404]")
            # .get: an answer without Content-Type raised KeyError here,
            # which is no RequestException, so it was not retried.
            if ("[200]" in status_code) and (
                "image" in r.headers.get("Content-Type", "")
            ):
                try:
                    small_image = Image.open(io.BytesIO(r.content))
                    # open() reads only the header; decode now, so that a
                    # truncated or corrupt image is retried here instead of
                    # failing later in paste() (#48).
                    small_image.load()
                    return (1, small_image)
                except Exception:
                    UI.vprint(
                        2,
                        "Server said 'OK', but the received ",
                        "image was corrupted.",
                    )
                    UI.vprint(3, url, r.headers)
            elif "[404]" in status_code:
                UI.vprint(2, "Server said 'Not Found'")
                UI.vprint(3, url, r.headers)
                break
            elif "[200]" in status_code:
                UI.vprint(
                    2, "Server said 'OK' but sent us the wrong Content-Type."
                )
                UI.vprint(3, url, r.headers, r.content)
                break
            elif "[403]" in status_code:
                UI.vprint(2, "Server said 'Forbidden' ! (IP banned?)")
                UI.vprint(3, url, r.headers, r.content)
                break
            elif status in (408, 429) or "[5" in status_code:
                # Server error, overload (503), rate limit (429) or request
                # timeout (408): worth another try after a wait. 429 and 408
                # used to give a white piece at once (#86).
                UI.vprint(2, "Server said 'Internal Error'.", status_code)
                if not check_tms_response:
                    break
                if not _sleep_unless_stopped(
                    _server_retry_wait(r, tentative_image)
                ):
                    return (0, "Stopped")
            else:
                UI.vprint(2, "Unmanaged Server answer:", status_code)
                UI.vprint(3, url, r.headers)
                break
            if UI.red_flag:
                return (0, "Stopped")
            tentative_image += 1
        except requests.exceptions.RequestException as e:
            status_code = "Connection failure"
            UI.vprint(2, "Server could not be connected, retrying in 2 secs")
            UI.vprint(3, e)
            if not check_tms_response:
                break
            # trying a new session ?
            http_session = requests.Session()
            own_sessions.append(http_session)
            time.sleep(2)
            if UI.red_flag:
                return (0, "Stopped")
            tentative_request += 1
        if (
            tentative_request == max_connect_retries
            or tentative_image == max_baddata_retries
        ):
            break
    return (0, status_code)


################################################################################

################################################################################
def get_wms_image(bbox, width, height, provider, http_session, report=None):
    request_headers = None
    if has_URL and provider["code"] in URL.custom_url_list:
        (url, request_headers) = URL.custom_wms_request(
            bbox, width, height, provider
        )
    else:
        (minx, maxy, maxx, miny) = bbox
        if provider["wms_version"].split(".")[1] == "3":
            bbox_string = (
                str(miny) + "," + str(minx) + "," + str(maxy) + "," + str(maxx)
            )
            _RS = "CRS"
        else:
            bbox_string = (
                str(minx) + "," + str(miny) + "," + str(maxx) + "," + str(maxy)
            )
            _RS = "SRS"
        url = (
            provider["url_prefix"]
            + "SERVICE=WMS&VERSION="
            + provider["wms_version"]
            + "&FORMAT=image/"
            + provider["image_type"]
            + "&REQUEST=GetMap&LAYERS="
            + provider["layers"]
            + "&STYLES=&"
            + _RS
            + "=EPSG:"
            + str(provider["epsg_code"])
            + "&WIDTH="
            + str(width)
            + "&HEIGHT="
            + str(height)
            + "&BBOX="
            + bbox_string
        )
    if not request_headers:
        if "fake_headers" in provider:
            request_headers = provider["fake_headers"]
        else:
            request_headers = request_headers_generic
    (success, data) = http_request_to_image(
        width, height, url, request_headers, http_session
    )
    if success:
        return (1, data)
    if report is not None:
        report.missed(no_data=False)
    return (0, Image.new("RGB", (width, height), "white"))


################################################################################

################################################################################
def get_wmts_image(tilematrix, til_x, til_y, provider, http_session,
                   report=None, fallback=True, max_down_sample=None):
    """(success, image) of one piece; white when it could not be had.

    report (an ImageryReport) learns how coarse a downsampled piece is,
    and whether a white one is "no data" (404 down to MAX_DOWN_SAMPLE
    levels lower, #116) or any other failure. fallback: on "no data" at
    the asked level, ask the imagery_fallback providers at that level
    before going down (#117). max_down_sample: MAX_DOWN_SAMPLE if None.
    """
    if max_down_sample is None:
        max_down_sample = MAX_DOWN_SAMPLE
    til_x_orig, til_y_orig = til_x, til_y
    tilematrix_orig = tilematrix
    down_sample = 0
    while True:
        request_headers = None
        if has_URL and provider["code"] in URL.custom_url_list:
            (url, request_headers) = URL.custom_tms_request(
                tilematrix, til_x, til_y, provider
            )
        elif provider["request_type"] == "tms":  # TMS
            url = provider["url_template"].replace("{zoom}", str(tilematrix))
            url = url.replace("{x}", str(til_x))
            url = url.replace("{y}", str(til_y))
            url = url.replace("{|y|}", str(abs(til_y) - 1))
            url = url.replace("{-y}", str(2 ** tilematrix - 1 - til_y))
            url = url.replace(
                "{quadkey}", GEO.gtile_to_quadkey(til_x, til_y, tilematrix)
            )
            url = url.replace(
                "{xcenter}",
                str(
                    (til_x + 0.5)
                    * provider["resolutions"][tilematrix]
                    * provider["tile_size"]
                    + provider["top_left_corner"][tilematrix][0]
                ),
            )
            url = url.replace(
                "{ycenter}",
                str(
                    -1
                    * (til_y + 0.5)
                    * provider["resolutions"][tilematrix]
                    * provider["tile_size"]
                    + provider["top_left_corner"][tilematrix][1]
                ),
            )
            url = url.replace(
                "{size}",
                str(
                    int(
                        provider["resolutions"][tilematrix]
                        * provider["tile_size"]
                    )
                ),
            )
            if "{switch:" in url:
                (url_0, tmp) = url.split("{switch:")
                (tmp, url_2) = tmp.split("}")
                server_list = tmp.split(",")
                url_1 = random.choice(server_list).strip()
                url = url_0 + url_1 + url_2
        elif provider["request_type"] == "wmts":  # WMTS
            url = (
                provider["url_prefix"]
                + "&SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&LAYER="
                + provider["layers"]
                + "&STYLE=&FORMAT=image/"
                + provider["image_type"]
                + "&TILEMATRIXSET="
                + provider["tilematrixset"]["identifier"]
                + "&TILEMATRIX="
                + provider["tilematrixset"]["tilematrices"][tilematrix][
                    "identifier"
                ]
                + "&TILEROW="
                + str(til_y)
                + "&TILECOL="
                + str(til_x)
            )
        elif provider["request_type"] == "local_tms":  # LOCAL TMS
            # ! Too much specific, needs to be changed by a
            # x,y-> file_name lambda fct
            url_local = provider["url_template"].replace(
                "{x}", str(5 * til_x).zfill(4)
            )
            url_local = url_local.replace("{y}", str(-5 * til_y).zfill(4))
            if os.path.isfile(url_local):
                return (1, Image.open(url_local))
            else:
                UI.vprint(
                    2,
                    "! File ",
                    url_local,
                    "absent, using white texture instead !",
                )
                return _white_piece(provider["tile_size"],
                                    provider["tile_size"], report,
                                    no_data=False)
        if not request_headers:
            if "fake_headers" in provider:
                request_headers = provider["fake_headers"]
            else:
                request_headers = request_headers_generic
        width = height = provider["tile_size"]
        (success, data) = http_request_to_image(
            width, height, url, request_headers, http_session
        )
        if success and data.size != (width, height):
            # A smaller answer (a 1 x 1 placeholder, say) was pasted at the
            # piece's corner and the rest left black, the texture counted
            # complete (review 2026-12-23 step 3, S6). Every provider in
            # use answers its tile_size; anything else is a failed piece
            # (#251).
            UI.vprint(2, "Server sent an image of", data.size, "instead of",
                      (width, height), ":", url)
            (success, data) = (0, "[wrong size]")
        if success and not down_sample:
            if (fallback and report is not None and report.takes_offers
                    and provider.get("grid_type") == "webmercator"
                    and is_enlarged(data)):
                # Only a lower level enlarged: a fallback with real detail
                # at this level may be better; the texture decides once
                # all its pieces are in (#171).
                found = _fallback_piece(tilematrix_orig, til_x_orig,
                                        til_y_orig, provider, http_session,
                                        need_detail=True)
                if found:
                    report.offer(til_x_orig, til_y_orig, found[0], found[1],
                                 data)
            return (success, data)
        elif success and down_sample:
            if report is not None:
                report.got(tilematrix, down_sample)
            x0 = (
                (til_x_orig - 2 ** down_sample * til_x)
                * width
                // (2 ** down_sample)
            )
            y0 = (
                (til_y_orig - 2 ** down_sample * til_y)
                * height
                // (2 ** down_sample)
            )
            x1 = x0 + width // (2 ** down_sample)
            y1 = y0 + height // (2 ** down_sample)
            return (
                success,
                data.crop((x0, y0, x1, y1)).resize(
                    (width, height), Image.Resampling.BICUBIC
                ),
            )
        elif "[404]" in data:
            # The provider answered: it has no image here at this level.
            if ("grid_type" not in provider) or (
                provider["grid_type"] != "webmercator"
            ):
                return _white_piece(width, height, report, no_data=True)
            if fallback and not down_sample:
                found = _fallback_piece(tilematrix_orig, til_x_orig,
                                        til_y_orig, provider, http_session)
                if found:
                    (code, image) = found
                    if report is not None:
                        report.fell_back(code)
                    return (1, image)
            til_x = til_x // 2
            til_y = til_y // 2
            tilematrix -= 1
            down_sample += 1
            if (down_sample > max_down_sample or tilematrix < 0
                    or width >> down_sample == 0):
                return _white_piece(width, height, report, no_data=True)
        else:
            return _white_piece(width, height, report, no_data=False)


def _detail_and_contrast(image):
    """(fine detail, coarse contrast, sharpest edge) of a piece in grey
    levels (#171): mean difference to its own half resolution, the
    spread of its 16 x 16 block means, and the 99.9th percentile of that
    difference; None for sides not a multiple of 32 px."""
    g = numpy.asarray(image.convert("L"), dtype=numpy.float32)
    (h, w) = g.shape
    if not h or not w or h % 32 or w % 32:
        return None
    half = g.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    diff = numpy.abs(g - numpy.repeat(numpy.repeat(half, 2, 0), 2, 1))
    coarse = g.reshape(16, h // 16, 16, w // 16).mean(axis=(1, 3)).std()
    return (float(diff.mean()), float(coarse),
            float(numpy.percentile(diff, 99.9)))


def has_watermark(provider):
    """True for Google's imagery, whose pieces carry the "(c) Google" text
    O4_Watermark removes (#182): GO2 and any other layer from its servers."""
    url = provider.get("url_template", "") or provider.get("url", "")
    return "google." in url


def _remove_watermarks(tile, image, provider, file_name):
    """image without Google's marks when remove_watermarks is on and the
    image is the provider's (#182). At conversion, not download: the JPG on
    disk stays the provider's own, and textures already downloaded get it
    in step 3 without a new download."""
    if not (remove_watermarks and has_watermark(provider)):
        return image
    (image, marks) = WM.remove(image)
    if marks:
        watermark_imgs.setdefault(FNAMES.short_latlon(tile.lat, tile.lon),
                                  {})[file_name] = marks
    return image


def is_enlarged(image):
    """True if image (a provider piece) is a lower zoom level enlarged:
    coarse contrast but almost no detail finer than 2 px, and no sharp
    edge anywhere (#171)."""
    dc = _detail_and_contrast(image)
    return bool(dc and dc[1] >= ENLARGED_CONTRAST
                and dc[0] < ENLARGED_DETAIL and dc[2] < ENLARGED_EDGE)


def has_detail(image):
    """True if image has real detail at its own resolution (#171): what a
    fallback piece needs to replace an enlarged one (a flat placeholder
    or another enlarged piece does not)."""
    dc = _detail_and_contrast(image)
    return bool(dc and dc[0] >= ENLARGED_DETAIL)


def _coarse_colours(image, size):
    """image's 16 x 16 block means, enlarged smoothly to size (float)."""
    small = image.convert("RGB").resize((16, 16), Image.Resampling.BOX)
    return numpy.asarray(small.resize(size, Image.Resampling.BICUBIC),
                         dtype=numpy.float32)


def colour_difference(a, b):
    """Mean |RGB| difference of the 16 x 16 block means of two pieces."""
    (ca, cb) = (
        numpy.asarray(x.convert("RGB").resize((16, 16), Image.Resampling.BOX),
                      dtype=numpy.float32) for x in (a, b))
    return float(numpy.abs(ca - cb).mean())


def colour_matched(image, own):
    """image's detail (finer than 1/16 of a piece) under own's coarse
    colours (#171): a fallback piece that fits the provider's pieces."""
    size = image.size
    a = numpy.asarray(image.convert("RGB"), dtype=numpy.float32)
    a = a - _coarse_colours(image, size) + _coarse_colours(own, size)
    return Image.fromarray(a.clip(0, 255).round().astype(numpy.uint8))


def fallback_covers(provider, til_x, til_y, zoomlevel):
    """True if the point (til_x, til_y) at zoomlevel (a piece's or a
    texture's middle) lies in the provider's fallback_area, if it has one
    (#184): "lon0,lat0,lon1,lat1" boxes, ";" between them. A regional
    provider (USGS) asked outside its area answers with blank pieces that
    would be pasted as found."""
    area = provider.get("fallback_area")
    if not area:
        return True
    (lat, lon) = GEO.gtile_to_wgs84(til_x, til_y, zoomlevel)
    for box in str(area).split(";"):
        try:
            (lon0, lat0, lon1, lat1) = (float(v) for v in box.split(","))
        except ValueError:
            continue
        if lon0 <= lon <= lon1 and lat0 <= lat <= lat1:
            return True
    return False


def _fallback_piece(tilematrix, til_x, til_y, provider, http_session,
                    need_detail=False):
    """(code, image) from the first imagery_fallback provider that has the
    piece at this very level (#117), or None. Only webmercator providers
    with the same piece size fit, and WMS providers in EPSG:3857 (asked
    for the piece's box; a blank answer is no data, #188); a fallback is
    asked once, without going down itself (the main provider's lower
    levels come next). need_detail: the provider's own piece is enlarged
    (#171), so only a fallback piece with real detail counts."""
    size = provider.get("tile_size", 256)
    for code in imagery_fallback:
        other = providers_dict.get(code)
        wms = (other is not None and other.get("request_type") == "wms"
               and str(other.get("epsg_code")) == "3857")
        if (other is None or code == provider.get("code")
                or not (wms or (other.get("grid_type") == "webmercator"
                                and other.get("tile_size", 256) == size))
                or tilematrix > int(other.get("max_zl", tilematrix))
                or not fallback_covers(other, til_x + 0.5, til_y + 0.5,
                                       tilematrix)):
            continue
        if wms:
            (success, image) = _wms_piece(tilematrix, til_x, til_y, size,
                                          other, http_session)
        else:
            (success, image) = get_wmts_image(
                tilematrix, til_x, til_y, other, http_session,
                fallback=False, max_down_sample=0)
        if success and (not need_detail or has_detail(image)):
            if image.mode != "RGB":
                image = image.convert("RGB")
            return (code, image)
    return None


def _wms_piece(tilematrix, til_x, til_y, size, provider, http_session):
    """(success, image) of the web mercator piece (til_x, til_y) from a WMS
    provider in EPSG:3857; not a success if the answer is mostly blank
    (white, black or transparent: no data there)."""
    (lat0, lon0) = GEO.gtile_to_wgs84(til_x, til_y, tilematrix)
    (lat1, lon1) = GEO.gtile_to_wgs84(til_x + 1, til_y + 1, tilematrix)
    (xmin, ymax) = GEO.geo_to_webm(lon0, lat0)
    (xmax, ymin) = GEO.geo_to_webm(lon1, lat1)
    (success, image) = get_wms_image([xmin, ymax, xmax, ymin], size, size,
                                     provider, http_session)
    if not success or blank_share(image) > BLANK_MAX:
        return (0, image)
    return (1, image)


# A WMS fallback piece with more blank than this is no data (#188).
BLANK_MAX = 0.5


def blank_share(image):
    """Share of the pixels that are transparent, white (>= 250) or black
    (<= 3) in every band: what a WMS answers where it has no data."""
    a = numpy.asarray(image.convert("RGBA"), dtype=numpy.uint8)
    rgb = a[..., :3]
    blank = (a[..., 3] < 8) | (rgb.min(axis=2) >= 250) | (rgb.max(axis=2) <= 3)
    return float(blank.mean())


def _white_piece(width, height, report, no_data):
    if report is not None:
        report.missed(no_data)
    return (0, Image.new("RGB", (width, height), "white"))


################################################################################

################################################################################
def get_and_paste_wms_part(
    bbox, width, height, provider, big_image, x0, y0, http_session,
    report=None,
):
    (success, small_image) = get_wms_image(
        bbox, width, height, provider, http_session, report
    )
    big_image.paste(small_image, (x0, y0))
    return success


################################################################################

################################################################################
def get_and_paste_wmts_part(
    tilematrix,
    til_x,
    til_y,
    provider,
    big_image,
    x0,
    y0,
    http_session,
    subt_size=None,
    report=None,
):
    (success, small_image) = get_wmts_image(
        tilematrix, til_x, til_y, provider, http_session, report
    )
    if not subt_size:
        big_image.paste(small_image, (x0, y0))
    else:
        big_image.paste(small_image.resize(subt_size, Image.Resampling.BICUBIC), (x0, y0))
    return success


################################################################################

################################################################################
def snow_share(image):
    """Share of snow-like pixels (bright and unsaturated: min(RGB) > 170,
    saturation < 0.15) in image, on a 512 px copy (#178). Clouds count
    too; dark water, rock and vegetation do not."""
    small = image.convert("RGB")
    if max(small.size) > 512:
        small = small.resize((512, 512), Image.Resampling.BOX)
    a = numpy.asarray(small, dtype=numpy.float32)
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    return float(((mn > 170) & ((mx - mn) / numpy.maximum(mx, 1) < 0.15)).mean())


def solid_white(image):
    """True if image's white lies in whole areas, as snow or a cloud does,
    not in specks like a town's roofs (#290, SOLID_PIECES)."""
    white = piece_snow(image, px=32, kind="white")
    return int((white >= SOLID_WHITE).sum()) >= SOLID_PIECES


def bare_ground(image):
    """Share of image that is green or brown ground, on a 512 px copy
    (#292): snow and ice hide it, a summer field, town or steppe shows it."""
    a = numpy.asarray(image.convert("RGB").resize(
        (512, 512), Image.Resampling.BOX), dtype=numpy.float32)
    (r, g, b) = (a[..., 0], a[..., 1], a[..., 2])
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    white = (mn > 170) & ((mx - mn) / numpy.maximum(mx, 1) < 0.15)
    green = (g >= r + 6) & (g >= b + 6) & (mx > 45)
    brown = (r >= b + 18) & (mx > 70)
    return float(((green | brown) & ~white).mean())


def winter_pieces(image):
    """16 x 16 bool: the pieces of image that overexposed snow fills (#300,
    WINTER_WHITE)."""
    a = numpy.asarray(image.convert("RGB").resize(
        (512, 512), Image.Resampling.BOX), dtype=numpy.float32)
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    white = (mn > WINTER_WHITE) & ((mx - mn) / mx.clip(1) < 0.12)
    return white.reshape(16, 32, 16, 32).mean(axis=(1, 3)) >= 0.9


def drift_share(image, reference):
    """Share of image that is white where the colour reference shows dark
    ground: snow (or a cloud), no roof or field (#303)."""
    a = numpy.asarray(image.convert("RGB").resize(
        (512, 512), Image.Resampling.BOX), dtype=numpy.float32)
    ground = numpy.asarray(reference.convert("RGB").resize(
        (512, 512), Image.Resampling.BILINEAR)).max(axis=2)
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    return float(((mn > DRIFT_WHITE) & (mx - mn < 0.1 * mx)
                  & (ground < DRIFT_GROUND)).mean())


def _cell_groups(cells):
    """The 4-connected groups of True cells: lists of (row, col)."""
    left = {(int(r), int(c)) for (r, c) in zip(*numpy.nonzero(cells))}
    out = []
    while left:
        todo = [left.pop()]
        group = []
        while todo:
            (r, c) = todo.pop()
            group.append((r, c))
            for q in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if q in left:
                    left.remove(q)
                    todo.append(q)
        out.append(group)
    return out


def straight_run(group):
    """Mean length of the straight edges of a group of cells (row, col),
    its holes filled: a square's side, 1 to 2 for a ragged shape."""
    (rs, cs) = zip(*group)
    (r0, c0) = (min(rs) - 1, min(cs) - 1)
    shape = (max(rs) - r0 + 2, max(cs) - c0 + 2)
    empty = numpy.ones(shape, bool)
    for (r, c) in group:
        empty[r - r0, c - c0] = False
    a = numpy.ones(shape, numpy.int8)
    for outside in _cell_groups(empty):
        if (0, 0) in outside:
            for q in outside:
                a[q] = 0
    edge = (a[1:] != a[:-1]).sum() + (a[:, 1:] != a[:, :-1]).sum()
    four = a[:-1, :-1] + a[1:, :-1] + a[:-1, 1:] + a[1:, 1:]
    corners = ((four == 1) | (four == 3)).sum() + 2 * (
        (four == 2) & (a[:-1, :-1] == a[1:, 1:])).sum()
    return float(edge / corners)


def _largest_rectangle(a):
    """(r0, r1, c0, c1) of the largest all True rectangle of a 2D bool
    array with sides of BIT_SIDE or more, or None."""
    best = (0, None)
    height = numpy.zeros(a.shape[1], int)
    for r in range(a.shape[0]):
        height = numpy.where(a[r], height + 1, 0)
        stack = []
        for (c, h) in enumerate(list(height) + [0]):
            start = c
            while stack and stack[-1][1] >= h:
                (start, top) = stack.pop()
                if (min(top, c - start) >= BIT_SIDE
                        and top * (c - start) > best[0]):
                    best = (top * (c - start),
                            (r - int(top) + 1, r + 1, start, c))
            stack.append((start, h))
    return best[1]


def _clean_rectangles(group, n=128):
    """The cells of a group (row, col of n x n) in rectangles whose sides
    are clear of it, all but one (#304)."""
    (rs, cs) = zip(*group)
    (r0, c0) = (min(rs) - 1, min(cs) - 1)
    a = numpy.zeros((max(rs) - r0 + 2, max(cs) - c0 + 2), bool)
    for (r, c) in group:
        a[r - r0, c - c0] = True
    left = a.copy()
    out = []
    for _ in range(4):
        box = _largest_rectangle(left)
        if box is None or (box[1] - box[0]) * (box[3] - box[2]) < BIT_CELLS:
            break
        (y0, y1, x0, x1) = box
        left[y0:y1, x0:x1] = False
        # a side on the texture's edge tells nothing
        sides = [1 - float(side.mean()) for (side, known) in (
            (a[y0 - 1, x0:x1], y0 + r0 > 0), (a[y1, x0:x1], y1 + r0 < n),
            (a[y0:y1, x0 - 1], x0 + c0 > 0), (a[y0:y1, x1], x1 + c0 < n))
            if known]
        if (len(sides) >= 2
                and sum(s >= 0.95 for s in sides) >= max(2, len(sides) - 1)
                and numpy.mean(sides) >= BIT_CLEAR):
            out += [(y + r0, x + c0) for y in range(y0, y1)
                    for x in range(x0, x1)]
    return out


def white_bits(image, reference):
    """The small rectangles of a winter capture in a summer photo (#304): a
    list of sets of the pieces (row, col of 16 x 16) they touch, adjacent
    ones together. reference: a function returning the colour reference or
    None, called only when there is such a rectangle."""
    a = numpy.asarray(image.convert("RGB").resize(
        (512, 512), Image.Resampling.BOX), dtype=numpy.float32)
    (r, g, b) = (a[..., 0], a[..., 1], a[..., 2])
    (mx, mn) = (a.max(axis=2), a.min(axis=2))

    def cells(m):
        return m.reshape(128, 4, 128, 4).mean(axis=(1, 3))

    white = (mn > DRIFT_WHITE) & (mx - mn < 0.1 * mx)
    shade = (b - r > 50) & (b >= g + 15) & (b > 110)
    is_white = cells(white) >= 0.5
    if is_white.sum() < BIT_CELLS * BIT_WHITE:
        return []
    snow = cells((mn > 170) & (mx - mn < 0.15 * mx))
    found = []
    filled = cells(white | shade)
    # one half a cell off the grid loses its corners at 0.5, not at 0.8
    for q in _cell_groups(filled >= 0.5) + _cell_groups(filled >= 0.8):
        if len(q) >= BIT_CELLS and straight_run(q) < BIT_RUN:
            q = _clean_rectangles(q)
        if (len(q) >= BIT_CELLS
                and numpy.mean([is_white[c] for c in q]) >= BIT_WHITE):
            found.append(q)
    ref = reference() if found else None
    if ref is None:
        return []
    ground = cells(numpy.asarray(ref.convert("RGB").resize(
        (512, 512), Image.Resampling.BILINEAR)).max(axis=2))
    found = [q for q in found
             if numpy.mean([ground[c] for c in q]) < DRIFT_GROUND]
    bits = numpy.zeros((130, 130), bool)
    for q in found:
        for (y, x) in q:
            # and the cells around, which its soft edge reaches
            bits[y:y + 3, x:x + 3] = True
    bits = bits[1:-1, 1:-1]
    if not bits.any() or bits.all() or snow[~bits].mean() > BIT_REST:
        return []
    return [set(q) for q in _cell_groups(
        bits.reshape(16, 8, 16, 8).any(axis=(1, 3)))]


def _tile_reference(tile_coords, til_x, til_y, zoomlevel, fails):
    """colour_reference for a tile's name; None without it, noted in
    fails."""
    try:
        tile = SimpleNamespace(lat=int(tile_coords[:3]),
                               lon=int(tile_coords[3:]))
    except ValueError:
        return None
    reference = colour_reference(tile, til_x, til_y, zoomlevel)
    if (reference is None and COLOUR_REF in providers_dict
            and not UI.red_flag):
        fails.add("snow_free")
    return reference


def _snow_drifts(image, tile_coords, til_x, til_y, zoomlevel, fails):
    """True if image has a late capture's snow drifts (#303, drift_share).
    Without the reference False, noted in fails."""
    reference = _tile_reference(tile_coords, til_x, til_y, zoomlevel, fails)
    return (reference is not None
            and drift_share(image, reference) >= DRIFTS_MIN)


def flat_land(tile_coords, til_x, til_y, zoomlevel):
    """True if the texture lies on flat land by the step 3 mesh (#292);
    False when that is not known."""
    relief = CF.relief(tile_coords, til_x, til_y, zoomlevel)
    return relief is not None and relief < FLAT_RELIEF


def less_snow(own_snow, alt_snow):
    """True if an alternative image is clearly less snowy than the own
    one (#178): own at SNOW_MIN or more, the alternative SNOW_GAIN lower.
    A failed (white) piece is caught by the download's result, not here:
    a test for pure white also refused real snowfields and kept winter
    textures inside a switched block (+66+015: 43 switched with it, 117
    without, the rest white in every provider)."""
    return own_snow >= SNOW_MIN and own_snow - alt_snow >= SNOW_GAIN


def _snow_free_texture(tilbox, zoomlevel, provider, own_image, fails=None,
                       drifts=False):
    """(code, image) of the same texture from an imagery_fallback provider
    with clearly less snow than own_image, or None (#178).

    A preview two levels lower (a sixteenth of the pieces) rules out most
    candidates cheaply; the whole texture must then confirm it at the
    asked level: no lower level enlarged (report.down_sample 0) and real
    detail (mean, ENLARGED_DETAIL or more). fails (a set) gets
    "snow_free" when a candidate's download failed (#241). drifts: the
    colour reference tells its white for snow, solid or not (#303)."""
    if fails is None:
        fails = set()
    own_snow = snow_share(own_image)
    if own_snow < SNOW_MIN or not (drifts or solid_white(own_image)):
        return None
    (x0, y0, x1, y1) = tilbox
    # every provider's preview first, the least white confirmed first: the
    # first that passes could have clouds where the next is clear; near
    # ties in imagery_fallback order (SNOW_TIE)
    cands = []
    for code in imagery_fallback:
        alt = providers_dict.get(code)
        if (alt is None or alt is provider
                or alt.get("grid_type") != "webmercator"
                or int(alt.get("max_zl", zoomlevel)) < zoomlevel
                or not fallback_covers(alt, (x0 + x1) / 2, (y0 + y1) / 2,
                                       zoomlevel)):
            continue
        prev_snow = 0.0
        if zoomlevel >= 2 and not (x0 % 4 or y0 % 4 or (x1 - x0) % 4):
            prep = ImageryReport()
            (ok, prev) = build_texture_from_tilbox(
                (x0 // 4, y0 // 4, x1 // 4, y1 // 4), zoomlevel - 2, alt,
                report=prep)
            if UI.red_flag:
                return None
            if not ok and prep.failed:
                fails.add("snow_free")
            prev_snow = snow_share(prev) if ok else 1.0
            if not ok or not less_snow(own_snow, prev_snow):
                continue
        cands.append((prev_snow, len(cands), code, alt))
    best = min((c[0] for c in cands), default=0.0)

    def rank(cand):
        # a near tie keeps the user's provider order (SNOW_TIE)
        far = cand[0] > best + SNOW_TIE
        return (far, cand[0] if far else 0.0, cand[1])

    for (_, _, code, alt) in sorted(cands, key=rank):
        report = ImageryReport()
        (ok, image) = build_texture_from_tilbox(tilbox, zoomlevel, alt,
                                                report=report)
        if UI.red_flag:
            return None
        if not ok and report.failed:
            fails.add("snow_free")
        dc = _detail_and_contrast(image)
        if (ok and report.down_sample == 0 and dc
                and dc[0] >= ENLARGED_DETAIL
                and less_snow(own_snow, snow_share(image))):
            return (code, image)
    return None


def winter_blue(image):
    """True if image looks like a winter capture's snow in shade (#204):
    at least BLUE_PIECES_MIN of its 16 x 16 pieces are blue (BLUE_PIECE of
    their pixels blue over red and green, not dark) and not water
    (water_cells), with at most BLUE_VEG_MAX vegetation (green, or the
    yellow of fields and dry grass) in them. Summer haze can pass too:
    the caller needs more evidence (a swapped neighbour)."""
    a = numpy.asarray(image.convert("RGB").resize(
        (1024, 1024), Image.Resampling.BOX), dtype=numpy.float32)
    (r, g, b) = (a[..., 0], a[..., 1], a[..., 2])
    blue = (b - r > 30) & (b > g + 5) & (a.min(axis=2) > 35)
    veg = (((g > r + 6) & (g > b + 6))
           | ((r > b + 25) & (g > b + 25)))
    wet = water_cells(*cell_stats(a, 64))

    def per_piece(m):
        return m.reshape(16, m.shape[0] // 16, 16,
                         m.shape[1] // 16).mean(axis=(1, 3))

    sel = (per_piece(blue) > BLUE_PIECE) & (per_piece(wet) < 0.3)
    return bool(sel.sum() >= BLUE_PIECES_MIN
                and per_piece(veg)[sel].mean() <= BLUE_VEG_MAX)


def snow_regions(textures, swapped, order=None, joiners=frozenset(),
                 light=frozenset(), fixed=frozenset()):
    """[(file name, provider code)]: the textures to fetch again so that
    each group of adjacent snowy textures has one provider (#203).
    textures: {file name: (til_x, til_y, zoomlevel, provider code)}, the
    snowy ones; swapped: {file name: code} of those taken whole for less
    snow. A group (sharing an edge, same zoom level and own provider)
    without a swap stays as it is; one with swaps takes the code most of
    them have, ties in order (imagery_fallback). joiners (winter blue,
    #204, in textures too) join a group with swaps through an edge, from
    one to the next, but make no group and link none: the first group
    that reaches one takes it. light (#235, in textures too) join a group
    with swaps only when they share an edge with one of its textures, and
    reach none beyond. fixed (#236, in textures and swapped too): taken
    from a neighbour tile, never fetched again; their group takes their
    code (the most common of them)."""
    order = list(imagery_fallback if order is None else order)
    where = {(zl, prov, x, y): name
             for (name, (x, y, zl, prov)) in textures.items()}
    steps = ((16, 0), (-16, 0), (0, 16), (0, -16))
    done = set()
    jobs = []
    for start in sorted(where):
        if start in done or where[start] in joiners or where[start] in light:
            continue
        group = []
        todo = [start]
        done.add(start)
        while todo:
            key = todo.pop()
            group.append(key)
            (zl, prov, x, y) = key
            for (dx, dy) in steps:
                nxt = (zl, prov, x + dx, y + dy)
                if (nxt in where and nxt not in done
                        and where[nxt] not in joiners
                        and where[nxt] not in light):
                    done.add(nxt)
                    todo.append(nxt)
        codes = [swapped[where[k]] for k in group if where[k] in swapped]
        if not codes:
            continue
        # the neighbour tile's part of the region decided already (#236):
        # another code here would only move the seam into this tile
        codes = [swapped[where[k]] for k in group
                 if where[k] in fixed] or codes
        target = max(set(codes), key=lambda c: (
            codes.count(c), -(order.index(c) if c in order else len(order))))
        names = [where[k] for k in group]
        # the winter blue textures this group reaches
        todo = list(group)
        while todo:
            (zl, prov, x, y) = todo.pop()
            for (dx, dy) in steps:
                nxt = (zl, prov, x + dx, y + dy)
                if (nxt in where and nxt not in done
                        and where[nxt] in joiners):
                    done.add(nxt)
                    todo.append(nxt)
                    names.append(where[nxt])
        # the light ones beside the group (not beside its winter blue)
        for (zl, prov, x, y) in group:
            for (dx, dy) in steps:
                nxt = (zl, prov, x + dx, y + dy)
                if (nxt in where and nxt not in done
                        and where[nxt] in light):
                    done.add(nxt)
                    names.append(where[nxt])
        jobs += [(n, target) for n in sorted(names)
                 if swapped.get(n) != target and n not in fixed]
    return jobs


def _snow_mask(image):
    """(snow-like pixels, min RGB) of image at 512 px, as snow_share's."""
    small = image.convert("RGB")
    if max(small.size) > 512:
        small = small.resize((512, 512), Image.Resampling.BOX)
    a = numpy.asarray(small, dtype=numpy.float32)
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    return ((mn > 170) & ((mx - mn) / numpy.maximum(mx, 1) < 0.15), mn)


def added_snow(own_image, image):
    """Share of image's snow-like pixels on ground that is dark in
    own_image (min RGB below ADDED_DARK): snow image adds, not the
    bright roofs and rock both show."""
    (snow, _) = _snow_mask(image)
    (_, own_min) = _snow_mask(own_image.resize(image.size)
                              if own_image.size != image.size
                              else own_image)
    if snow.shape != own_min.shape:
        own_min = numpy.asarray(Image.fromarray(own_min).resize(
            (snow.shape[1], snow.shape[0])), dtype=numpy.float32)
    return float((snow & (own_min < ADDED_DARK)).mean())


def _join_snow_region(tile_coords, name, rec, code):
    """Fetch texture name from provider code and write it over its JPG if
    it has real detail at the asked level and no more snow than the JPG
    has now (#203). Returns 1 if written."""
    image = _whole_from(rec, code)
    if image is None:
        return 0
    if snow_share(image) > rec["now"] + SNOW_TIE:
        # a winter blue texture's JPG has almost no snow of its own: only
        # the snow the alternative adds counts there (ADDED_DARK)
        own = None
        if rec.get("blue"):
            try:
                with Image.open(os.path.join(rec["dir"], name)) as im:
                    own = im.convert("RGB")
            except (OSError, ValueError):
                own = None
        if own is None or added_snow(own, image) > rec["now"] + SNOW_TIE:
            return 0
    # a winter blue texture (#204) gains nothing from another winter
    if rec.get("blue") and winter_blue(image):
        return 0
    return _take_whole(tile_coords, name, rec, code, image)


def _whole_from(rec, code):
    """The texture of rec fetched whole from provider code, or None if that
    provider lacks it or has no real detail there (#203)."""
    alt = providers_dict.get(code)
    (x, y, zl, _) = rec["attrs"]
    if (alt is None or alt.get("grid_type") != "webmercator"
            or int(alt.get("max_zl", zl)) < zl
            or not fallback_covers(alt, x + 8, y + 8, zl)):
        return None
    report = ImageryReport()
    (ok, image) = build_texture_from_tilbox((x, y, x + 16, y + 16), zl, alt,
                                            report=report)
    if UI.red_flag or not ok or report.down_sample:
        return None
    dc = _detail_and_contrast(image)
    if not dc or dc[0] < ENLARGED_DETAIL:
        return None
    return image


def _take_whole(tile_coords, name, rec, code, image):
    """Write image over the JPG of texture name, now provider code's whole
    texture. Returns 1 if written."""
    out_file = os.path.join(rec["dir"], name)
    tmp_file = FNAMES.temp_path_for(out_file)
    try:
        image.convert("RGB").save(tmp_file, format="JPEG")
        FNAMES.finish_temp_file(tmp_file, out_file)
    except Exception as e:
        try:
            os.remove(tmp_file)
        except OSError:
            pass
        UI.lvprint(0, "OS Error : could not save orthophoto on disk, ",
                   "received message :", e)
        return 0
    with snow_region_lock:
        # the whole texture is the other provider's now (as in
        # download_jpeg_ortho's swap): its own pieces' notes go
        snow_free_imgs.setdefault(tile_coords, {})[name] = code
        for d in (snow_free_pieces, fallback_imgs, coarse_imgs,
                  sharper_imgs, grey_pieces):
            d.get(tile_coords, {}).pop(name, None)
        for d in (incomplete_imgs, no_data_imgs):
            lst = d.get(tile_coords, [])
            while name in lst:
                lst.remove(name)
        white_jpg_paths.get(tile_coords, set()).discard(out_file)
    return 1


def cover_follow(textures, codes):
    """[(file name, provider code, container's file name)]: the textures
    of a higher zoom level (airport covers, zones) that lie in a texture of
    this run taken whole from another provider (codes: {file name: code}),
    with that code, unless they have it already (#205). textures: {file
    name: (til_x, til_y, zoomlevel, provider code)}. The container is the
    texture of the nearest lower level there."""
    where = {(zl, x, y): name for (name, (x, y, zl, _)) in textures.items()}
    levels = sorted({k[0] for k in where})
    jobs = []
    for (name, (x, y, zl, prov)) in sorted(textures.items()):
        for low in reversed([z for z in levels if z < zl]):
            d = zl - low
            outer = where.get((low, (x >> d) // 16 * 16, (y >> d) // 16 * 16))
            if outer is None:
                continue
            code = codes.get(outer)
            if code and codes.get(name, prov) != code:
                jobs.append((name, code, outer))
            break
    return jobs


def same_capture(image, outer_image, outer_attrs, attrs):
    """Mean RGB difference (0-255) between image (the texture at attrs) and
    the part of outer_image (the texture at outer_attrs, a lower zoom
    level) it covers, both at 128 px (#205)."""
    (x, y, zl, _) = attrs
    (ox, oy, ozl, _) = outer_attrs
    k = 2 ** (zl - ozl)
    (w, h) = outer_image.size
    (fx, fy) = ((x - ox * k) / (16 * k), (y - oy * k) / (16 * k))
    box = (round(fx * w), round(fy * h), round((fx + 1 / k) * w),
           round((fy + 1 / k) * h))
    a = numpy.asarray(outer_image.convert("RGB").crop(box).resize(
        (128, 128), Image.Resampling.BOX), dtype=numpy.float32)
    b = numpy.asarray(image.convert("RGB").resize(
        (128, 128), Image.Resampling.BOX), dtype=numpy.float32)
    return float(numpy.abs(a - b).mean())


def _follow_cover(tile_coords, name, rec, code, outer_name, outer_rec):
    """Take texture name whole from provider code, the provider of the
    lower level texture it lies in, if code has real detail there and the
    same capture as that texture's JPG (#205): the snow test of that
    texture holds then for this one too (at ZL18 Arc's bright roofs and
    rock at Innsbruck counted as up to 24% snow). Returns 1 if written."""
    image = _whole_from(rec, code)
    if image is None:
        return 0
    try:
        with Image.open(os.path.join(outer_rec["dir"], outer_name)) as im:
            outer_image = im.convert("RGB")
    except (OSError, ValueError):
        return 0
    if same_capture(image, outer_image, outer_rec["attrs"],
                    rec["attrs"]) > COVER_SAME:
        return 0
    return _take_whole(tile_coords, name, rec, code, image)


def _run_jobs(task, jobs, workers):
    done = [0]

    def counted(*job):
        if not UI.red_flag and task(*job):
            with snow_region_lock:
                done[0] += 1
        return 1

    jobs_queue = queue.Queue()
    for job in jobs:
        jobs_queue.put(job)
    parallel_execute(counted, jobs_queue, max(1, workers))
    return done[0]


TEXTURE_NAME = re.compile(r"^(\d+)_(\d+)_(.+?)(\d{2})(?:\.jpg)?$")


def attrs_from_name(name):
    """(til_x_left, til_y_top, zoomlevel, provider code) of a texture's
    JPG name ("{til_y}_{til_x}_{code}{zl}.jpg"), or None."""
    m = TEXTURE_NAME.match(name)
    if not m:
        return None
    return (int(m.group(2)), int(m.group(1)), int(m.group(4)), m.group(3))


def record_swaps(tile):
    """{JPG name: provider} of the textures the tile's imagery record notes
    as taken whole for snow (snow_free)."""
    if not getattr(tile, "build_dir", None):
        return {}
    path = FNAMES.imagery_record_file(tile.build_dir, tile.lat, tile.lon)
    try:
        with open(path, encoding="utf-8") as f:
            textures = json.load(f).get("textures", {})
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    for (name, entry) in textures.items():
        code = entry.get("snow_free") if isinstance(entry, dict) else None
        attrs = attrs_from_name(name)
        if not code or attrs is None:
            continue
        jpg = name if name.endswith(".jpg") else name + ".jpg"
        out[jpg] = code
    return out


def _texture_on_disk(tile, name, attrs):
    """True if the tile still has the texture of JPG `name`: its DDS, or
    the JPG it is converted from."""
    provider = providers_dict.get(attrs[3])
    return (os.path.isfile(os.path.join(
                tile.build_dir, "textures", os.path.splitext(name)[0] + ".dds"))
            or (provider is not None and os.path.isfile(os.path.join(
                FNAMES.jpeg_file_dir_from_attributes(
                    tile.lat, tile.lon, attrs[2], provider), name))))


def snow_free_regions(tile, workers=1):
    """Give each group of adjacent snowy textures of this run one provider
    (#203), and the textures of a higher zoom level the provider of the
    one they lie in (#205); after the tile's downloads, before their
    conversions. Returns the number of textures fetched again."""
    tile_coords = FNAMES.short_latlon(tile.lat, tile.lon)
    seen = snow_seen.pop(tile_coords, {})
    sharper = sharper_imgs.get(tile_coords, {})
    snowy = {n: r for (n, r) in seen.items() if n not in sharper
             and (r.get("snowy", True) or r.get("blue") or r.get("light"))}
    # #236: the swapped textures taken from a neighbour tile give their
    # groups the neighbour's provider; they stay as they are
    swaps = snow_free_imgs.get(tile_coords, {})
    fixed = {n: a for (n, (_, a)) in shared_imgs.get(tile_coords, {}).items()
             if n in swaps and n not in seen}
    # #252: the swaps of earlier runs of this tile (a retry downloads only
    # the textures still missing) are fixed members too, as the record has
    # them; a retried texture joined no region before (review 2026-12-23
    # step 3, S3). Only while the texture they were noted for is there
    # (#291): in a tile whose textures are all fetched again the record is
    # the last build's. At -34+018 the five textures copied from -35+018
    # (Google's own now, so not in swaps) still counted as swapped there,
    # and six beside them in Cape Town became Arc@.
    renewed = downloaded_imgs.get(tile_coords, set())
    earlier = {n: c for (n, c) in record_swaps(tile).items()
               if n not in seen and n not in fixed and n not in swaps
               and n not in renewed
               and _texture_on_disk(tile, n, attrs_from_name(n))}
    if earlier:
        swaps = dict(swaps) | earlier
        for n in earlier:
            fixed[n] = attrs_from_name(n)
    jobs = snow_regions({n: r["attrs"] for (n, r) in snowy.items()} | fixed,
                        swaps,
                        joiners={n for (n, r) in snowy.items()
                                 if r.get("blue")},
                        light={n for (n, r) in snowy.items()
                               if r.get("light") and not r.get("blue")},
                        fixed=set(fixed))
    total = 0
    if jobs:
        UI.vprint(1, f"-> Snow regions: {len(jobs)} texture(s) asked from "
                     "their region's provider.")
        joined = _run_jobs(
            lambda n, c: _join_snow_region(tile_coords, n, seen[n], c),
            jobs, workers)
        UI.vprint(1, f"   {joined} of them joined their region.")
        total += joined
    # #205: a higher level follows the texture it lies in, level by level
    # (a ZL18 cover in a ZL17 zone in a ZL16 texture)
    attrs = {n: r["attrs"] for (n, r) in seen.items()}
    followed = set()
    asked = 0
    for zl in sorted({a[2] for a in attrs.values()})[1:]:
        if UI.red_flag:
            break
        level = [j for j in cover_follow(
                     attrs, dict(snow_free_imgs.get(tile_coords, {})))
                 if attrs[j[0]][2] == zl]
        asked += len(level)

        def follow(n, c, outer):
            if _follow_cover(tile_coords, n, seen[n], c, outer, seen[outer]):
                with snow_region_lock:
                    followed.add(n)
                return 1
            return 0

        _run_jobs(follow, level, workers)
    if asked:
        UI.vprint(1, f"-> Covers: {asked} texture(s) asked from the provider "
                     f"of the texture they lie in, {len(followed)} took it.")
        total += len(followed)
    if followed and not UI.red_flag:
        # the followed textures are swaps of their level's regions now:
        # their snowy and winter blue neighbours join them
        tried = {n for (n, _) in jobs}
        again = {n: seen[n] for n in set(snowy) - tried} | {
            n: seen[n] for n in followed}
        more = snow_regions({n: r["attrs"] for (n, r) in again.items()}
                            | fixed,
                            dict(snow_free_imgs.get(tile_coords, {}))
                            | earlier,
                            joiners={n for (n, r) in again.items()
                                     if r.get("blue") and n not in followed},
                            light={n for (n, r) in again.items()
                                   if r.get("light") and not r.get("blue")
                                   and n not in followed},
                            fixed=set(fixed))
        if more:
            joined = _run_jobs(
                lambda n, c: _join_snow_region(tile_coords, n, seen[n], c),
                more, workers)
            UI.vprint(1, f"   {joined} of {len(more)} neighbour(s) joined "
                         "them.")
            total += joined
    return total


def piece_details(image, pieces=16):
    """pieces x pieces array of each piece's detail (as
    _detail_and_contrast's: mean difference to its own half resolution)."""
    g = numpy.asarray(image.convert("L"), dtype=numpy.float32)
    (h, w) = g.shape
    (h, w) = (h - h % (2 * pieces), w - w % (2 * pieces))
    g = g[:h, :w]
    half = g.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    diff = numpy.abs(g - numpy.repeat(numpy.repeat(half, 2, 0), 2, 1))
    return diff.reshape(pieces, h // pieces, pieces, w // pieces).mean(
        axis=(1, 3))


def land_pieces(tile_coords, til_x, til_y, zoomlevel):
    """16 x 16 bool: the texture's pieces that are mostly land by the step 3
    mesh (CF.all_water); None when the mesh is not known here."""
    tris = CF.all_water.get(tile_coords)
    if tris is None:
        return None
    water = CF.water_raster(tris, til_x, til_y, zoomlevel, 64)
    if water is None:
        return numpy.ones((16, 16), bool)
    return water.reshape(16, 4, 16, 4).mean(axis=(1, 3)) < 0.2


def sharpness_land(own_image, land):
    """(land, details, median land detail) when own_image is soft on
    land by the sharpest_imagery test, else None (#189). land: 16 x 16
    bool; white pieces are taken out of it (SHARP_WHITE_MAX, #199)."""
    if land is None or land.sum() < SHARP_LAND_MIN:
        return None
    d_own = piece_details(own_image)
    if float(numpy.median(d_own[land])) >= SHARP_OWN_MAX:
        # sharp as it is (the cheap answer for most textures); white
        # pieces only lower the median
        return None
    land = land & (piece_snow(own_image, kind="white") < SHARP_WHITE_MAX)
    if land.sum() < SHARP_LAND_MIN:
        return None
    own_land = float(numpy.median(d_own[land]))
    if own_land >= SHARP_OWN_MAX:
        return None
    return (land, d_own, own_land)


def _sharper_texture(tilbox, zoomlevel, provider, own_image, land,
                     fails=None):
    """(code, image) of the same texture from a sharpest_candidates
    provider whose land is clearly sharper than own_image's, or None
    (#189). land: 16 x 16 bool, the texture's land pieces. fails (a set)
    gets "sharpest" when a candidate's download failed (#241)."""
    if fails is None:
        fails = set()
    judged = sharpness_land(own_image, land)
    if judged is None:
        return None
    (land, d_own, own_land) = judged
    (x0, y0, x1, y1) = tilbox
    if x1 - x0 != 16 or y1 - y0 != 16:
        return None
    cells = numpy.argwhere(land)
    picks = cells[numpy.linspace(0, len(cells) - 1, SHARP_SAMPLE).astype(int)]
    size = own_image.size[0] // 16
    own_snow = snow_share(own_image)
    with requests.Session() as session:
        scored = _sharpness_scores(tilbox, zoomlevel, provider, own_image,
                                   d_own, picks, size, own_snow, session,
                                   fails)
    if scored is None:
        return None
    for (_, _, code, alt) in sorted(scored):
        report = ImageryReport()
        (ok, image) = build_texture_from_tilbox(tilbox, zoomlevel, alt,
                                                report=report)
        if UI.red_flag:
            return None
        if not ok and report.failed:
            fails.add("sharpest")
        if not ok or report.down_sample:
            continue
        d = float(numpy.median(piece_details(image)[land]))
        if (d >= SHARP_GAIN * 0.9 * own_land
                and snow_share(image) <= own_snow + SHARP_SNOW_MAX):
            return (code, image)
    return None


def _sharpness_scores(tilbox, zoomlevel, provider, own_image, d_own, picks,
                      size, own_snow, session, fails=None):
    """[(-ratio, order, code, provider)] of the sharpest_candidates whose
    sample pieces are SHARP_GAIN times sharper with no more snow; None
    after a stop."""
    (x0, y0, x1, y1) = tilbox
    scored = []
    for code in sharpest_candidates:
        alt = providers_dict.get(code)
        if (alt is None or alt is provider
                or alt.get("grid_type") != "webmercator"
                or int(alt.get("max_zl", zoomlevel)) < zoomlevel
                or not fallback_covers(alt, (x0 + x1) / 2, (y0 + y1) / 2,
                                       zoomlevel)):
            continue
        ratios = []
        snow = []
        for (j, i) in picks:
            prep = ImageryReport()
            (ok, piece) = get_wmts_image(zoomlevel, x0 + i, y0 + j, alt,
                                         session, report=prep,
                                         fallback=False, max_down_sample=0)
            if UI.red_flag:
                return None
            if not ok:
                if prep.failed and fails is not None:
                    fails.add("sharpest")
                break
            if piece.size[0] != size:
                piece = piece.resize((size, size), Image.Resampling.BICUBIC)
            own_piece = own_image.crop((i * size, j * size, (i + 1) * size,
                                        (j + 1) * size))
            ratios.append(float(piece_details(piece, 1)[0, 0])
                          / max(float(d_own[j, i]), 0.3))
            snow.append(snow_share(piece) - snow_share(own_piece))
        if len(ratios) < len(picks):
            continue
        r = float(numpy.median(ratios))
        if r >= SHARP_GAIN and float(numpy.mean(snow)) <= SHARP_SNOW_MAX:
            scored.append((-r, len(scored), code, alt))
    return scored


def snow_possible(tile_coords):
    """False for a tile ("+26-078") within SNOW_LAT of the equator whose
    mesh stays below SNOW_ALT (#191); True when not known."""
    try:
        lat = int(tile_coords[:3])
    except (TypeError, ValueError):
        return True
    if lat >= SNOW_LAT or lat + 1 <= -SNOW_LAT:
        return True
    top = CF.max_altitude.get(tile_coords)
    return top is None or top >= SNOW_ALT


def winter_masks(a, any_hue=False):
    """(white, shade) snow-like pixels of an RGB array (#179). white is
    snow_share's test; shade is snow in the trees' shade, light grey with
    a cool tint (min(RGB) > SHADE_MIN, saturation < SHADE_SAT, blue >=
    green - 4) and not white. Under a forest the snow is mostly in shade:
    a winter capture of +66+014's forest (14.14 E, 66.38 N, flown
    2026-12-12) had 8-17% white pixels per piece (under PIECE_SNOW_MIN in
    most of them), 16-38% with the shade, the summer forest around 2-4%.
    Rock, gravel and glacier pass the shade test too; their pieces stay
    because a fallback shows them the same. any_hue: without the cool
    tint, for a fallback's pieces: Arc shows grey rock and shaded snow a
    little warm (mauve, lilac), which the tint test missed, so that GO2's
    rock and snowfields seemed to go (+66+014, 2026-12-12)."""
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    sat = (mx - mn) / numpy.maximum(mx, 1)
    white = (mn > 170) & (sat < 0.15)
    shade = (mn > SHADE_MIN) & (sat < SHADE_SAT) & ~white
    if not any_hue:
        shade &= a[..., 2] >= a[..., 1] - 4
    return (white, shade)


def piece_snow(image, pieces=16, px=64, kind="all", any_hue=False):
    """pieces x pieces array of the snow share of each piece of image, on
    a copy of px pixels per piece (at 32 px the snow between the trees
    blurred into them): kind "white", "shade" (winter_masks) or "all"."""
    small = image.convert("RGB").resize((pieces * px, pieces * px),
                                        Image.Resampling.BOX)
    (white, shade) = winter_masks(numpy.asarray(small, dtype=numpy.float32),
                                  any_hue)
    m = {"white": white, "shade": shade, "all": white | shade}[kind]
    return m.reshape(pieces, px, pieces, px).mean(axis=(1, 3))


def piece_winter_share(piece, any_hue=False):
    """(white, shade) shares of one piece, measured as piece_snow does."""
    return tuple(float(piece_snow(piece, pieces=1, kind=k,
                                  any_hue=any_hue)[0, 0])
                 for k in ("white", "shade"))


def winter_gain(own, alt):
    """True if a block's alternative pieces are clearly less wintry than
    its own (#179), own and alt (white, shade) shares: PIECE_SNOW_GAIN
    less white (snow patches, a white capture), or PIECE_SHADE_GAIN less
    snow in shade and at most PIECE_SHADE_KEEP of it (a winter forest).
    Late summer snow patches on a mountain, white, are swapped only with
    the full white gain: with the shade's lower gain for them too, 161 of
    +66+014's 359 textures had pieces swapped, half the mountain's patches
    cut into a patchwork (2026-12-12). The shade gain also needs the
    white snow to go (to PIECE_SHADE_KEEP of it, or PIECE_SHADE_WHITE):
    a snowfield the fallback has too, its shade lilac and so not counted,
    is the same snow in other light (+66+014, 16512_35440)."""
    return (own[0] - alt[0] >= PIECE_SNOW_GAIN
            or (own[1] - alt[1] >= PIECE_SHADE_GAIN
                and alt[1] <= own[1] * PIECE_SHADE_KEEP
                and alt[0] <= max(own[0] * PIECE_SHADE_KEEP,
                                  PIECE_SHADE_WHITE)))


def snow_blocks(grid):
    """Blocks of snowy pieces inside snow-free ground (#179): connected
    (4-neighbour) groups of pieces at PIECE_SNOW_MIN snow or more, of at
    most PIECE_BLOCK_MAX pieces, whose ring (the pieces 8-adjacent to the
    group, inside the texture, at least 3) has PIECE_RING_MAX snow or less
    on average. A list of (block, ring), each a sorted list of (row, col).
    A snowy mountain side has a snowy ring and is left alone: there the
    whole-texture choice (#178) decides."""
    (h, w) = grid.shape
    cand = grid >= PIECE_SNOW_MIN
    seen = numpy.zeros_like(cand)
    out = []
    for (r0, c0) in zip(*numpy.nonzero(cand)):
        if seen[r0, c0]:
            continue
        (block, todo) = ([], [(int(r0), int(c0))])
        seen[r0, c0] = True
        while todo:
            (r, c) = todo.pop()
            block.append((r, c))
            for (rr, cc) in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if 0 <= rr < h and 0 <= cc < w and cand[rr, cc] \
                        and not seen[rr, cc]:
                    seen[rr, cc] = True
                    todo.append((rr, cc))
        inside = set(block)
        ring = sorted({(r + dr, c + dc) for (r, c) in block
                       for dr in (-1, 0, 1) for dc in (-1, 0, 1)
                       if 0 <= r + dr < h and 0 <= c + dc < w} - inside)
        if (len(block) <= PIECE_BLOCK_MAX and len(ring) >= 3
                and numpy.mean([grid[q] for q in ring]) <= PIECE_RING_MAX):
            out.append((sorted(block), ring))
    return out


def _gauss_blur(a, sigma):
    """a (2D or 3D, blurred over its first two axes) under a Gaussian of
    sigma cells; edges repeat (numpy only)."""
    r = int(3 * sigma) + 1
    x = numpy.arange(-r, r + 1, dtype=numpy.float32)
    k = numpy.exp(-x * x / (2 * sigma * sigma))
    k /= k.sum()
    pad = ((r, r), (r, r)) + ((0, 0),) * (a.ndim - 2)
    a = numpy.pad(a, pad, mode="edge")
    a = numpy.apply_along_axis(lambda v: numpy.convolve(v, k, "valid"), 0, a)
    return numpy.apply_along_axis(lambda v: numpy.convolve(v, k, "valid"),
                                  1, a)


WATER_STD = 6.0  # water_cells: water is smooth (a cell's brightness spread
# about 1 on +66+014's lake in GO2 and Arc); a snowy forest's dark cells
# have the colour of Arc's teal lake but a spread of 23-32


def cell_stats(a, cells):
    """(means, spreads) of a float RGB array cut into cells x cells: the
    RGB mean and the standard deviation of the brightness of each cell."""
    (H, W) = a.shape[:2]
    (sy, sx) = (H // cells, W // cells)
    b = a[:sy * cells, :sx * cells].reshape(cells, sy, cells, sx, 3)
    return (b.mean(axis=(1, 3)), b.mean(axis=4).std(axis=(1, 3)))


def water_cells(means, spreads):
    """Where cells (cell_stats) look like water: dark, blue over red, not
    shaded snow, smooth. GO2's lakes are navy, Arc's teal."""
    (mx, mn) = (means.max(axis=2), means.min(axis=2))
    (r, g, b) = (means[..., 0], means[..., 1], means[..., 2])
    return ((mx < 130) & (mn < 80) & (b > r + 12) & (b >= g - 12)
            & (spreads < WATER_STD))


def other_water(own, alt, cells=16):
    """Share of a piece's cells (cells x cells) that are water in one of
    own and alt (RGB images of one piece) and not in the other."""
    def wet(im):
        return water_cells(*cell_stats(numpy.asarray(
            im.convert("RGB"), dtype=numpy.float32), cells))
    return float(numpy.mean(wet(own) != wet(alt)))


def ring_field(own, alt, block, have, cells=8, keep_water=False):
    """alt (float RGB array of a region of whole pieces) with the colour
    difference to own, measured where both show snow-free ground outside
    the block and spread smoothly into it, added (#179); None if there is
    no such ground. block, have: bool arrays per piece (in the block; alt
    has that piece). One correction cell is 1/cells of a piece; the
    difference is filled in from ever wider Gaussians (0.7 to 6 pieces),
    so the colour leans on the nearest ground and a gradient across the
    block stays one. A single gain per block left rectangles of another
    tint on +66+014's mountains (2026-12-11). keep_water: water counts as
    ground and pale grey does not (#207: a placeholder on the sea is
    matched on the sea around it; its grey edge and glint beside it made
    Arc@'s dark sea at +66+013 a grey-green smear)."""
    (h, w) = block.shape
    (H, W) = own.shape[:2]
    (sy, sx) = (H // (h * cells), W // (w * cells))

    def low(a):
        return a.reshape(h * cells, sy, w * cells, sx, 3).mean(axis=(1, 3))

    def spread(a):
        return a.mean(axis=2).reshape(h * cells, sy, w * cells, sx).std(
            axis=(1, 3))

    def not_ground(a, spread):
        # snow, shaded snow (winter_masks' tests on cell means) and water:
        # their difference between two captures is no colour shift of the
        # ground. Water is dark and blue over red; at a lake on +66+014
        # GO2's navy against Arc's teal (green -48) made the land pink.
        (mx, mn) = (a.max(axis=2), a.min(axis=2))
        sat = (mx - mn) / numpy.maximum(mx, 1)
        (g, b) = (a[..., 1], a[..., 2])
        white = (mn > 170) & (sat < 0.15)
        shade = (mn > SHADE_MIN) & (sat < SHADE_SAT) & (b >= g - 4)
        if keep_water:
            pale = (sat < 0.12) & (a.mean(axis=2) > 120)
            return white | shade | pale
        return white | shade | water_cells(a, spread)

    (ol, al) = (low(own), low(alt))
    ground = numpy.repeat(numpy.repeat(have & ~block, cells, 0), cells, 1)
    valid = ground & ~not_ground(ol, spread(own)) & \
        ~not_ground(al, spread(alt))
    if not valid.any():
        return None
    weight = valid.astype(numpy.float32)
    diff = (ol - al) * weight[..., None]
    field = numpy.zeros_like(diff)
    filled = numpy.zeros(weight.shape, dtype=bool)
    for sigma in (0.7, 1.5, 3.0, 6.0):
        (bw, bd) = (_gauss_blur(weight, sigma * cells),
                    _gauss_blur(diff, sigma * cells))
        ok = (bw > 0.05) & ~filled
        field[ok] = bd[ok] / bw[ok, None]
        filled |= ok
    field[~filled] = (diff.sum(axis=(0, 1)) / weight.sum())
    up = numpy.stack([numpy.asarray(
        Image.fromarray(field[..., k], "F").resize(
            (W, H), Image.Resampling.BICUBIC)) for k in range(3)], axis=-1)
    return alt + up


# The texture whose piece choices (grey_placeholders, snow_free pieces)
# run in this thread notes there which choice lost a candidate piece to
# a failed download (#254); the choices run in the texture's own thread.
_choice_state = threading.local()


def _choice_piece(tilematrix, til_x, til_y, provider, http_session,
                  **kwargs):
    """get_wmts_image for a piece choice: a piece that failed (not "no
    image there") is noted in this thread's choice fails, so the texture
    gets #241's NOTE instead of silently keeping its own piece (review
    2026-12-23 step 3, S4)."""
    report = ImageryReport()
    (ok, im) = get_wmts_image(tilematrix, til_x, til_y, provider,
                              http_session, report=report, **kwargs)
    fails = getattr(_choice_state, "fails", None)
    if not ok and report.failed and fails is not None:
        fails.add(getattr(_choice_state, "kind", "pieces"))
    return (ok, im)


def _snow_free_pieces(big_image, tilbox, zoomlevel, provider, flat=False,
                      bits=()):
    """Replace the snow blocks of big_image (snow_blocks) by the pieces of
    the first imagery_fallback provider that has them all at this very
    level, with real detail and PIECE_SNOW_GAIN less snow, colour matched
    by ring_field on the pieces around the block (#179). flat: on flat
    land, where a pale field or roof is no snow (#292). bits: the blocks
    of white_bits, snow for certain (#304). Returns
    {code: number of pieces pasted}."""
    (x0, y0, x1, y1) = tilbox
    (nx, ny) = (x1 - x0, y1 - y0)
    size = provider.get("tile_size", 256)
    if big_image.size != (nx * size, ny * size):
        return {}
    if nx != ny:
        return {}
    white_g = piece_snow(big_image, pieces=nx, kind="white")
    shade_g = piece_snow(big_image, pieces=nx, kind="shade")
    grid = white_g + shade_g
    winter = winter_pieces(big_image) if nx == 16 and zoomlevel <= 16 else None
    used = {}
    alts = _alt_providers(provider, zoomlevel, (x0 + x1) / 2, (y0 + y1) / 2,
                          size)
    if not alts:
        return {}
    session = texture_session(4)
    try:
        sure = [(sorted(b), sorted(
                    {(r + dr, c + dc) for (r, c) in b for dr in (-1, 0, 1)
                     for dc in (-1, 0, 1)
                     if 0 <= r + dr < ny and 0 <= c + dc < nx} - b), True)
                for b in bits]
        taken = set().union(*bits)
        for (block, ring, bit) in sure + [
                (b, r, False) for (b, r) in snow_blocks(grid)
                if not taken & set(b)]:
            white = numpy.mean([white_g[q] for q in block])
            if white < BLOCK_WHITE_MIN and not bit:
                continue
            # a piece of ZL16 or below (300 m) that white is no roof (#300)
            if flat and not bit and not (
                    winter is not None and white >= FLAT_BLOCK_WHITE
                    and any(winter[q] for q in block)) and (
                         len(block) < FLAT_BLOCK_MIN
                         or white < FLAT_BLOCK_WHITE
                         or numpy.mean([bare_ground(big_image.crop(
                             (c * size, r * size, (c + 1) * size,
                              (r + 1) * size))) for (r, c) in block])
                         > FLAT_GROUND_MAX):
                continue
            # every provider's pieces first, the least white tried first:
            # the first good one could have a cloud or its own snow where
            # the next had clear ground (snow_share counts clouds too)
            cands = []
            for alt in alts:
                if UI.red_flag:
                    return used
                (got, complete) = ({}, True)
                for (r, c) in block:
                    (ok, im) = _choice_piece(zoomlevel, x0 + c, y0 + r, alt,
                                              session, fallback=False,
                                              max_down_sample=0)
                    if not ok or not has_detail(im):
                        complete = False
                        break
                    own_piece = big_image.crop((c * size, r * size,
                                                (c + 1) * size,
                                                (r + 1) * size))
                    # water where the texture has none, or the other way
                    # round: another capture of the shore, not of the snow
                    if other_water(own_piece, im) > PIECE_WATER_DIFF:
                        continue
                    got[(r, c)] = im.convert("RGB")
                if not complete or not got:
                    continue
                # the fallback's shade in any hue: its grey rock and
                # shaded snow are warmer than GO2's (winter_masks)
                shares = [piece_winter_share(im, any_hue=True)
                          for im in got.values()]
                alt_snow = tuple(float(numpy.mean(v)) for v in zip(*shares))
                # the gain on the pieces taken
                own_snow = tuple(float(numpy.mean([g[q] for q in got]))
                                 for g in (white_g, shade_g))
                if (alt_snow[0] <= min(BIT_REST, own_snow[0] / 2)
                        and alt_snow[1] <= PIECE_SNOW_MIN if bit
                        else winter_gain(own_snow, alt_snow)):
                    cands.append((sum(alt_snow), len(cands), alt, got))
            for (_, _, alt, got) in sorted(cands, key=lambda t: t[:2]):
                if UI.red_flag:
                    return used
                # Ring pieces the capture reaches a few pixels into (its
                # border is not on the piece grid) go too: left, they were
                # thin white lines and corners beside the block (+66+014).
                for (r, c) in ring:
                    own_piece = big_image.crop((c * size, r * size,
                                                (c + 1) * size, (r + 1) * size))
                    if snow_share(own_piece) < PIECE_EDGE_SNOW:
                        continue
                    (ok, im) = _choice_piece(zoomlevel, x0 + c, y0 + r, alt,
                                              session, fallback=False,
                                              max_down_sample=0)
                    if ok and has_detail(im) and \
                            other_water(own_piece, im) <= PIECE_WATER_DIFF:
                        got[(r, c)] = im.convert("RGB")
                # the region: the pieces taken and one piece more
                rs = [r for (r, _) in got]
                cs = [c for (_, c) in got]
                (r0, r1) = (max(min(rs) - 1, 0), min(max(rs) + 2, ny))
                (c0, c1) = (max(min(cs) - 1, 0), min(max(cs) + 2, nx))
                box = (c0 * size, r0 * size, c1 * size, r1 * size)
                own = numpy.asarray(big_image.crop(box), dtype=numpy.float32)
                alt_a = own.copy()
                in_block = numpy.zeros((r1 - r0, c1 - c0), dtype=bool)
                have = numpy.zeros_like(in_block)
                for r in range(r0, r1):
                    for c in range(c0, c1):
                        im = got.get((r, c))
                        if im is None:
                            (ok, im) = _choice_piece(
                                zoomlevel, x0 + c, y0 + r, alt, session,
                                fallback=False, max_down_sample=0)
                            if not ok:
                                continue
                        else:
                            in_block[r - r0, c - c0] = True
                        have[r - r0, c - c0] = True
                        alt_a[(r - r0) * size:(r - r0 + 1) * size,
                              (c - c0) * size:(c - c0 + 1) * size] = \
                            numpy.asarray(im.convert("RGB"),
                                          dtype=numpy.float32)
                matched = ring_field(own, alt_a, in_block, have)
                if matched is None:
                    continue
                matched = matched.clip(0, 255).round().astype(numpy.uint8)
                for (r, c) in got:
                    (py, px) = ((r - r0) * size, (c - c0) * size)
                    big_image.paste(
                        Image.fromarray(matched[py:py + size, px:px + size]),
                        (c * size, r * size))
                used[alt["code"]] = used.get(alt["code"], 0) + len(got)
                break
    finally:
        session.close()
    return used


def grey_water(tile_coords, til_x, til_y, zoomlevel, size=256):
    """(size, size) float, 1 on water by the step 3 mesh (CF.all_water),
    the water going on beyond the tile's border as at it; None when the
    mesh is not known here (#207)."""
    tris = CF.all_water.get(tile_coords)
    if tris is None:
        return None
    water = CF.water_raster(tris, til_x, til_y, zoomlevel, size)
    if water is None:
        return numpy.zeros((size, size), dtype=numpy.float32)
    try:
        (lat, lon) = (int(tile_coords[:3]), int(tile_coords[3:]))
    except ValueError:
        return water
    return CF.beyond_tile(water, lat, lon, til_x, til_y, zoomlevel, 16)


def _alt_providers(provider, zoomlevel, til_x, til_y, size):
    """The imagery_fallback providers that can stand in for provider's
    pieces at zoomlevel around (til_x, til_y): web mercator, same piece
    size, the level served, the point in their area."""
    return [providers_dict[c] for c in imagery_fallback
            if c in providers_dict and providers_dict[c] is not provider
            and providers_dict[c].get("grid_type") == "webmercator"
            and providers_dict[c].get("tile_size", 256) == size
            and int(providers_dict[c].get("max_zl", zoomlevel)) >= zoomlevel
            and fallback_covers(providers_dict[c], til_x, til_y, zoomlevel)]


def _grey_pieces(big_image, tilbox, zoomlevel, provider, water,
                 land_too=False):
    """Replace GO2's grey placeholder pieces of big_image (#207,
    O4_Grey_Pieces) by imagery_fallback pieces real at this very level
    (_clean_alt_pieces): for each placeholder, the least white provider
    (Arc has a cloud over half of Anegada's south column; near ties by the
    most pieces, then imagery_fallback order), then the next one for the
    pieces still left,
    then enlarged pieces for what is left after that;
    colour matched by ring_field on the pieces around them (water
    counted), pasted on the placeholder and its blended edge. water:
    grey_water's raster (None: nothing done); land_too: placeholders on
    land are looked for too (where no snow falls). Then the same for the
    washed-out pieces on water (#211, GREY.washed_pieces), each from a
    fallback piece much closer in colour to the image four levels lower.
    Returns {code: number of pieces replaced}."""
    (x0, y0, x1, y1) = tilbox
    (nx, ny) = (x1 - x0, y1 - y0)
    size = provider.get("tile_size", 256)
    if water is None or nx != 16 or ny != 16 or zoomlevel < 4 \
            or x0 % 16 or y0 % 16 or big_image.size != (nx * size, ny * size):
        return {}
    a = numpy.asarray(big_image.convert("RGB"), dtype=numpy.float32)
    shares = GREY.piece_shares(a, nx)
    # pale pieces on water may be washed out (#211): the image four levels
    # lower tells; not where water freezes, whose pale pieces are ice (#234)
    washes = GREY.washes_at(
        GEO.gtile_to_wgs84(x0 + nx / 2, y0 + ny / 2, zoomlevel)[0])
    if not ((shares > GREY.CORE_SHARE).any()
            or (washes and GREY.pale_pieces(a, water, nx).any())):
        return {}
    alts = _alt_providers(provider, zoomlevel, (x0 + x1) / 2, (y0 + y1) / 2,
                          size)
    if not alts:
        return {}
    used = {}
    session = texture_session(4)
    try:
        # the whole texture four levels lower is one piece: the
        # placeholder is gone there, sea ice and glaciers are not
        (ok, ref) = _choice_piece(zoomlevel - 4, x0 // 16, y0 // 16,
                                   provider, session, fallback=False,
                                   max_down_sample=0)
        if not ok or blank_share(ref) > 0.5:
            # a blank answer says nothing: all white, it would make every
            # piece real white, and it is no colour to match (2026-12-16)
            return {}
        ref_a = numpy.asarray(ref.convert("RGB"), dtype=numpy.float32)
        take = GREY.placeholder_pieces(a, water, ref_a, nx, shares, land_too)
        washed = GREY.washed_pieces(a, water, ref_a, nx) & ~take & washes
        if not (take.any() or washed.any()):
            return {}
        # the washed-out picture by cells of the reference's pixels, per
        # paste block: its border is not on the piece grid
        cells = gcd(ref_a.shape[0], water.shape[0], nx * size // GREY.BLOCK)
        wash_cells = GREY.washed_cells(a, ref_a, cells) & \
            (GREY.per_piece(water.astype(numpy.float32), cells) >= 0.5) & \
            washes
        rep = (nx * size // GREY.BLOCK) // cells
        wash_blocks = numpy.repeat(numpy.repeat(wash_cells, rep, 0), rep, 1)
        near = (GREY.cell_means(ref_a, nx), GREY.cell_means(a, nx))
        jobs = [(comp, None) for comp in GREY.components(take)] + \
            [(comp, near) for comp in GREY.components(washed)]
        for (comp, closer) in jobs:
            # piece by piece: one provider may lack a few of a large
            # placeholder's pieces (Okinawa, Majuro); the next one may
            # have them
            left = set(comp)
            # enlarged pieces only for what no provider has real: Arc's
            # hazy reef at Anegada is enlarged, and still far better than
            # the grain (GO2's own z15 there is pale and flat)
            # a washed-out piece only for real detail: Arc@'s enlarged
            # calm sea made blotches with stepped edges of the open sea
            # and of a real hazy capture (+18-065, 2026-12-16)
            for enlarged_too in (False,) if closer else (False, True):
                tried = set()
                while left:
                    cands = []
                    for (k, alt) in enumerate(alts):
                        if k in tried:
                            continue
                        if UI.red_flag:
                            return used
                        got = _clean_alt_pieces(sorted(left), alt, x0, y0,
                                                zoomlevel, session,
                                                enlarged_too, closer)
                        if not got:
                            continue
                        white = float(numpy.mean([snow_share(im)
                                                  for im in got.values()]))
                        cands.append((len(got), white, k, alt, got))
                    if not cands:
                        break
                    # the least white first (a cloud in a fallback is no
                    # photo of the sea either: Arc's over half of
                    # Anegada's south column); among near ties
                    # (SNOW_TIE, #202) the most pieces, then
                    # imagery_fallback order. The pieces a clear provider
                    # lacks come from the next round.
                    least = min(c[1] for c in cands)
                    cands = [c for c in cands if c[1] <= least + SNOW_TIE]
                    most = max(c[0] for c in cands)
                    (_, _, k, alt, got) = min(
                        (c for c in cands if c[0] == most),
                        key=lambda c: c[2])
                    _paste_grey(big_image, sorted(got), got,
                                _alt_fetch(alt, x0, y0, zoomlevel, session),
                                size, wash_blocks)
                    used[alt["code"]] = used.get(alt["code"], 0) + len(got)
                    left -= set(got)
                    tried.add(k)
    finally:
        session.close()
    return used


def _clean_alt_pieces(keys, alt, x0, y0, zoomlevel, session,
                      enlarged_too=False, closer=None):
    """{(row, col): RGB image} of alt's pieces at keys that can stand in
    for a placeholder: answered, not blank, without placeholder grain of
    their own (#207) and, unless enlarged_too, not enlarged (#171; calm
    open sea has little detail and is taken). closer: (reference, own)
    mean colours per piece; a piece must then be GREY.closer_to the
    reference (#211: a washed-out piece is not replaced by another) and
    have real detail (has_detail)."""
    got = {}
    for (r, c) in keys:
        (ok, im) = _choice_piece(zoomlevel, x0 + c, y0 + r, alt, session,
                                  fallback=False, max_down_sample=0)
        if not ok or blank_share(im) > 0.5:
            continue
        im = im.convert("RGB")
        if not enlarged_too and is_enlarged(im):
            continue
        im_a = numpy.asarray(im, dtype=numpy.float32)
        if GREY.piece_shares(im_a, 1)[0, 0] > GREY.ALT_GRAIN_MAX:
            continue
        if closer is not None and not (
                has_detail(im)
                and GREY.closer_to(im_a, closer[0][r, c], closer[1][r, c])):
            continue
        got[(r, c)] = im
    return got


def _alt_fetch(alt, x0, y0, zoomlevel, session):
    """fetch(row, col) for _paste_grey: alt's piece, None if it has none."""
    def fetch(r, c):
        (ok, im) = _choice_piece(zoomlevel, x0 + c, y0 + r, alt, session,
                                  fallback=False, max_down_sample=0)
        return im if ok and blank_share(im) <= 0.5 else None
    return fetch


def _paste_grey(big_image, comp, got, fetch, size, washed=None):
    """Paste the pieces got ({(row, col): image}, the placeholder pieces
    comp) into big_image (#207): the region of comp's pieces and one more
    around, the ring's pieces from fetch(row, col) (an image or None) too,
    colour matched on them by ring_field (water counted) and blended in
    by GREY.paste_mask. washed: bool per GREY.BLOCK of the whole image,
    the washed-out picture (#211), or None."""
    (n_y, n_x) = (big_image.size[1] // size, big_image.size[0] // size)
    rs = [r for (r, _) in comp]
    cs = [c for (_, c) in comp]
    (r0, r1) = (max(min(rs) - 1, 0), min(max(rs) + 2, n_y))
    (c0, c1) = (max(min(cs) - 1, 0), min(max(cs) + 2, n_x))
    box = (c0 * size, r0 * size, c1 * size, r1 * size)
    own = numpy.asarray(big_image.convert("RGB").crop(box),
                        dtype=numpy.float32)
    alt_a = own.copy()
    in_block = numpy.zeros((r1 - r0, c1 - c0), dtype=bool)
    have = numpy.zeros_like(in_block)
    for r in range(r0, r1):
        for c in range(c0, c1):
            im = got.get((r, c))
            if im is None:
                im = fetch(r, c)
                if im is None:
                    continue
            else:
                in_block[r - r0, c - c0] = True
            have[r - r0, c - c0] = True
            alt_a[(r - r0) * size:(r - r0 + 1) * size,
                  (c - c0) * size:(c - c0 + 1) * size] = numpy.asarray(
                      im.convert("RGB"), dtype=numpy.float32)
    matched = ring_field(own, alt_a, in_block, have, keep_water=True)
    if matched is None:
        # no clean photo around (the whole sea is grain): the fallback's
        # own colours, a real photo still
        matched = alt_a
    if washed is not None:
        b = size // GREY.BLOCK
        washed = washed[r0 * b:r1 * b, c0 * b:c1 * b]
    mask = GREY.paste_mask(own, in_block, have, washed)[..., None]
    out = own + mask * (matched - own)
    big_image.paste(Image.fromarray(out.clip(0, 255).round().astype(
        numpy.uint8)), (box[0], box[1]))


def _max_threads(provider):
    return int(provider["max_threads"]) if "max_threads" in provider else 16


def texture_session(max_threads):
    """The session shared by the download threads of one texture (#87).

    requests keeps at most 10 connections per host by default
    (pool_maxsize); with 16 threads (most providers) a connection beyond
    those was closed after its request ("Connection pool is full,
    discarding connection": 12-15 per Arc texture in a test, 2026-11-11),
    and the next request opened a new TCP and TLS connection. The pool
    now holds one per thread. Download time was the same (~1.5 s per
    texture), so this only spares the servers the extra connections.
    """
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        pool_maxsize=max(max_threads, 10)
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


################################################################################

################################################################################
def provider_answers(lat, lon, zoomlevel, provider_code):
    """True when the provider answers a request for the middle of tile
    (lat, lon) at zoomlevel (or, as a texture download does, a lower one).

    The probe of a batch held back by imagery failures (#112): one image of
    256 x 256 pixels (a combined provider: its first layer), nothing
    written to disk. "No image here" (404 at every level asked) is an
    answer too: the provider is up, it just has nothing there; that told an
    outage apart from a hole in the coverage only after the 6 h limit
    (+79-070, Kane Basin, 2026-11-19, #116). False for an unknown provider
    or any other failure.
    """
    code = provider_code
    if code in combined_providers_dict:
        code = combined_providers_dict[code][0]["layer_code"]
    provider = providers_dict.get(code)
    if provider is None:
        return False
    zoomlevel = int(zoomlevel)
    if "max_zl" in provider:
        zoomlevel = min(zoomlevel, int(provider["max_zl"]))
    (til_x, til_y) = GEO.wgs84_to_gtile(lat + 0.5, lon + 0.5, zoomlevel)
    report = ImageryReport()
    if provider.get("grid_type") == "webmercator":
        session = texture_session(1)
        try:
            # The provider itself, not its fallbacks (#117).
            (success, _) = get_wmts_image(zoomlevel, til_x, til_y, provider,
                                          session, report=report,
                                          fallback=False)
        finally:
            session.close()
        return bool(success) or report.only_no_data()
    (latmax, lonmin) = GEO.gtile_to_wgs84(til_x, til_y, zoomlevel)
    (latmin, lonmax) = GEO.gtile_to_wgs84(til_x + 1, til_y + 1, zoomlevel)
    (xmin, ymax) = GEO.geo_to_webm(lonmin, latmax)
    (xmax, ymin) = GEO.geo_to_webm(lonmax, latmin)
    (success, _) = build_texture_from_bbox_and_size(
        [xmin, ymax, xmax, ymin], "3857", (256, 256), provider,
        report=report)
    return bool(success) or report.only_no_data()


################################################################################
def build_texture_from_tilbox(tilbox, zoomlevel, provider, progress=None,
                              report=None):
    # less general than the next build_texture_from_bbox_and_size but
    # probably slightly quicker
    (til_x_min, til_y_min, til_x_max, til_y_max) = tilbox
    parts_x = til_x_max - til_x_min
    parts_y = til_y_max - til_y_min
    width = height = provider["tile_size"]
    big_image = Image.new("RGB", (width * parts_x, height * parts_y))
    max_threads = _max_threads(provider)
    if report is not None:
        report.takes_offers = True
    # we set-up the queue of downloads
    http_session = texture_session(max_threads)
    download_queue = queue.Queue()
    for monty in range(0, parts_y):
        for montx in range(0, parts_x):
            x0 = montx * width
            y0 = monty * height
            fargs = (
                zoomlevel,
                til_x_min + montx,
                til_y_min + monty,
                provider,
                big_image,
                x0,
                y0,
                http_session,
                None,
                report,
            )
            download_queue.put(fargs)
    # and finally activate the workers
    try:
        success = parallel_execute(
            get_and_paste_wmts_part, download_queue, max_threads, progress
        )
    finally:
        http_session.close()
    if report is not None:
        report.take_offers(big_image, til_x_min, til_y_min, width)
    # once out big_image has been filled and we return it
    return (success, big_image)


################################################################################

################################################################################
def build_texture_from_bbox_and_size(t_bbox, t_epsg, t_size, provider,
                                     report=None):
    # warp will be needed for projections not parallel to 3857 or too large
    # image_size if warp is not needed, crop could still be needed if the grids
    # do not match.
    warp_needed = crop_needed = False
    (ulx, uly, lrx, lry) = t_bbox
    (t_sizex, t_sizey) = t_size
    if int(provider["epsg_code"]) == int(t_epsg):
        s_ulx, s_uly, s_lrx, s_lry = ulx, uly, lrx, lry
    else:
        inv_proj = GEO.transformer(t_epsg, provider["epsg_code"])
        inv_proj_4326 = GEO.transformer(t_epsg, "4326")
        (s_ulx, s_uly) = inv_proj.transform(ulx, uly)
        (s_urx, s_ury) = inv_proj.transform(lrx, uly)
        (s_llx, s_lly) = inv_proj.transform(ulx, lry)
        (s_lrx, s_lry) = inv_proj.transform(lrx, lry)
        (g_ulx, g_uly) = inv_proj_4326.transform(ulx, uly)
        (g_lrx, g_lry) = inv_proj_4326.transform(lrx, lry)
        if (
            (s_ulx != s_llx)
            or (s_uly != s_ury)
            or (s_lrx != s_urx)
            or (s_lly != s_lry)
            or (g_uly - g_lry) > 0.08
        ):
            s_ulx = min(s_ulx, s_llx)
            s_uly = max(s_uly, s_ury)
            s_lrx = max(s_urx, s_lrx)
            s_lry = min(s_lly, s_lry)
            warp_needed = True
    x_range = s_lrx - s_ulx
    y_range = s_uly - s_lry
    if provider["request_type"] == "wms":
        wms_size = int(provider["wms_size"])
        parts_x = int(ceil(t_sizex / wms_size))
        width = wms_size
        parts_y = int(ceil(t_sizey / wms_size))
        height = wms_size
    elif provider["request_type"] in ("wmts", "tms", "local_tms"):
        asked_resol = max(x_range / t_sizex, y_range / t_sizey)
        wmts_tilematrix = numpy.argmax(
            provider["resolutions"] <= asked_resol * 1.1
        )
        # in s_epsg unit per pix !
        wmts_resol = provider["resolutions"][wmts_tilematrix]
        UI.vprint(3, "Asked resol:", asked_resol, "WMTS resol:", wmts_resol)
        width = height = provider["tile_size"]
        cell_size = wmts_resol * width
        [wmts_x0, wmts_y0] = provider["top_left_corner"][wmts_tilematrix]
        til_x_min = int((s_ulx - wmts_x0) // cell_size)
        til_x_max = int((s_lrx - wmts_x0) // cell_size)
        til_y_min = int((wmts_y0 - s_uly) // cell_size)
        til_y_max = int((wmts_y0 - s_lry) // cell_size)
        parts_x = til_x_max - til_x_min + 1
        parts_y = til_y_max - til_y_min + 1
        s_box_ulx = wmts_x0 + cell_size * til_x_min
        s_box_uly = wmts_y0 - cell_size * til_y_min
        s_box_lrx = wmts_x0 + cell_size * (til_x_max + 1)
        s_box_lry = wmts_y0 - cell_size * (til_y_max + 1)
        if (
            (s_box_ulx != s_ulx)
            or (s_box_uly != s_uly)
            or (s_box_lrx != s_lrx)
            or (s_box_lry != s_lry)
        ):
            crop_x0 = int(round((s_ulx - s_box_ulx) / wmts_resol))
            crop_y0 = int(round((s_box_uly - s_uly) / wmts_resol))
            crop_x1 = int(round((s_lrx - s_box_ulx) / wmts_resol))
            crop_y1 = int(round((s_box_uly - s_lry) / wmts_resol))
            s_ulx = s_box_ulx
            s_uly = s_box_uly
            s_lrx = s_box_lrx
            s_lry = s_box_lry
            crop_needed = True
        # A "downscale" of each piece used to be computed here, for a
        # mosaic much larger than the target. Its test used height /
        # t_sizey (no parts_y), always < 1 for a 4096 px texture, so it
        # never ran; had it run, its float sizes would have failed in
        # Image.new and its crop box would have been in the wrong pixels.
        # Removed (#91): resizing the whole mosaic once at the end (below)
        # is also better than shrinking each piece apart (seams).
        subt_size = None
    big_image = Image.new("RGB", (width * parts_x, height * parts_y))
    max_threads = _max_threads(provider)
    http_session = texture_session(max_threads)
    download_queue = queue.Queue()
    for monty in range(0, parts_y):
        for montx in range(0, parts_x):
            x0 = montx * width
            y0 = monty * height
            if provider["request_type"] == "wms":
                p_ulx = s_ulx + montx * x_range / parts_x
                p_uly = s_uly - monty * y_range / parts_y
                p_lrx = p_ulx + x_range / parts_x
                p_lry = p_uly - y_range / parts_y
                p_bbox = [p_ulx, p_uly, p_lrx, p_lry]
                fargs = [
                    p_bbox[:],
                    width,
                    height,
                    provider,
                    big_image,
                    x0,
                    y0,
                    http_session,
                    report,
                ]
            elif provider["request_type"] in ["wmts", "tms", "local_tms"]:
                fargs = [
                    wmts_tilematrix,
                    til_x_min + montx,
                    til_y_min + monty,
                    provider,
                    big_image,
                    x0,
                    y0,
                    http_session,
                    subt_size,
                    report,
                ]
            download_queue.put(fargs)
    # We execute the downloads and subimage pastes
    try:
        if provider["request_type"] == "wms":
            success = parallel_execute(
                get_and_paste_wms_part, download_queue, max_threads
            )
        elif provider["request_type"] in ["wmts", "tms", "local_tms"]:
            success = parallel_execute(
                get_and_paste_wmts_part, download_queue, max_threads
            )
    finally:
        http_session.close()
    # We modify big_image if necessary
    if warp_needed:
        UI.vprint(3, "Warp needed")
        big_image = gdalwarp_alternative(
            (s_ulx, s_uly, s_lrx, s_lry),
            provider["epsg_code"],
            big_image,
            t_bbox,
            t_epsg,
            t_size,
        )
    elif crop_needed:
        UI.vprint(3, "Crop needed")
        big_image = big_image.crop((crop_x0, crop_y0, crop_x1, crop_y1))
    if big_image.size != t_size:
        UI.vprint(
            3,
            "Resize needed:"
            + str(t_size[0] / big_image.size[0])
            + " "
            + str(t_size[1] / big_image.size[1]),
        )
        big_image = big_image.resize(t_size, Image.Resampling.BICUBIC)
    return (success, big_image)


################################################################################

################################################################################
def download_jpeg_ortho(
    file_dir,
    file_name,
    til_x_left,
    til_y_top,
    zoomlevel,
    provider_code,
    super_resol_factor=1,
    tile_coords=None,
):
    # tile_coords ("+66+014"): the tile whose records (#178, #185, #189)
    # this texture goes to. The JPG's folder names it only for "normal"
    # imagery_dir providers: a "grouped" one (Arc, Arc@, BI) keeps its JPGs
    # in the 10 x 10 degree block's folder.
    if tile_coords is None:
        tile_coords = Path(file_dir).parent.name
    provider = providers_dict[provider_code]
    if ("super_resol_factor" in provider) and (super_resol_factor == 1):
        super_resol_factor = int(provider["super_resol_factor"])
    if "max_zl" in provider:
        max_zl = int(provider["max_zl"])
        if zoomlevel > max_zl:
            super_resol_factor = 2 ** (max_zl - zoomlevel)
    width = height = int(4096 * super_resol_factor)
    report = ImageryReport()
    # we treat first the case of webmercator grid type servers
    if "grid_type" in provider and provider["grid_type"] == "webmercator":
        tilbox = [til_x_left, til_y_top, til_x_left + 16, til_y_top + 16]
        tilbox_mod = [int(round(p * super_resol_factor)) for p in tilbox]
        zoom_shift = round(log(super_resol_factor) / log(2))
        (success, big_image) = build_texture_from_tilbox(
            tilbox_mod, zoomlevel + zoom_shift, provider, report=report
        )
        fails = set()  # choices a failed candidate download left (#241)
        if (grey_placeholders and success and not UI.red_flag
                and super_resol_factor == 1):
            # before the snow and sharpness choices: the grain reads as
            # snow and as detail
            (_choice_state.fails, _choice_state.kind) = (
                fails, "grey_placeholders")
            try:
                used = _grey_pieces(
                    big_image, tilbox_mod, zoomlevel, provider,
                    grey_water(tile_coords, til_x_left, til_y_top,
                               zoomlevel),
                    land_too=not snow_possible(tile_coords))
            finally:
                _choice_state.fails = None
            if used:
                grey_pieces.setdefault(tile_coords, {})[file_name] = used
        if (snow_free_imagery and success and not UI.red_flag
                and snow_possible(tile_coords)):
            own_snow = snow_share(big_image)
            # specks of white make no region (#290); beside one they join
            # it as the light textures do
            flat = flat_land(tile_coords, til_x_left, til_y_top, zoomlevel)
            # a flat texture that shows its ground has no snow to speak of:
            # it is not swapped, makes no region and joins none (#292)
            # unless part of it is a winter capture (#300, #303)
            pale = (flat and bare_ground(big_image) > FLAT_GROUND_MAX
                    and winter_pieces(big_image).sum() < WINTER_PIECES)
            solid = solid_white(big_image)
            drifts = (own_snow >= SNOW_MIN and (pale or not solid)
                      and _snow_drifts(big_image, tile_coords, til_x_left,
                                       til_y_top, zoomlevel, fails))
            pale = pale and not drifts
            snowy = own_snow >= SNOW_MIN and not pale and (solid or drifts)
            used = None
            # measured on the own capture, before any piece is swapped
            blue = (own_snow < SNOW_MIN and super_resol_factor == 1
                    and winter_blue(big_image))
            alt = None if pale else _snow_free_texture(
                tilbox_mod, zoomlevel + zoom_shift, provider, big_image,
                fails, drifts)
            if alt:
                # The whole texture is the other provider's now: what the
                # own provider's pieces lacked no longer matters.
                (code, big_image) = alt
                report = ImageryReport()
                grey_pieces.get(tile_coords, {}).pop(file_name, None)
                snow_free_imgs.setdefault(
                    tile_coords, {})[file_name] = code
            elif not UI.red_flag:
                (_choice_state.fails, _choice_state.kind) = (
                    fails, "snow_free")
                try:
                    bits = ()
                    if super_resol_factor == 1 and zoomlevel <= 16:
                        bits = white_bits(big_image, lambda: _tile_reference(
                            tile_coords, til_x_left, til_y_top, zoomlevel,
                            fails))
                    used = _snow_free_pieces(big_image, tilbox_mod,
                                             zoomlevel + zoom_shift,
                                             provider, flat, bits)
                finally:
                    _choice_state.fails = None
                if used:
                    snow_free_pieces.setdefault(
                        tile_coords, {})[file_name] = used
            if super_resol_factor == 1 and not UI.red_flag:
                snow_seen.setdefault(tile_coords, {})[file_name] = {
                    "dir": file_dir,
                    "attrs": (til_x_left, til_y_top, zoomlevel,
                              provider_code),
                    "now": (snow_share(big_image) if (alt or used)
                            else own_snow),
                    "snowy": snowy, "blue": blue,
                    "light": (own_snow >= SNOW_JOIN_MIN and not snowy
                              and not pale)}
        if (sharpest_imagery and success and not UI.red_flag
                and file_name not in snow_free_imgs.get(tile_coords, {})):
            alt = _sharper_texture(
                tilbox_mod, zoomlevel + zoom_shift, provider, big_image,
                land_pieces(tile_coords, tilbox_mod[0], tilbox_mod[1],
                            zoomlevel + zoom_shift), fails)
            if alt:
                (code, big_image) = alt
                report = ImageryReport()
                grey_pieces.get(tile_coords, {}).pop(file_name, None)
                sharper_imgs.setdefault(tile_coords, {})[file_name] = code
        if fails and not UI.red_flag:
            choice_fails.setdefault(tile_coords, {})[file_name] = fails
    # if not we are in the world of epsg:3857 bboxes
    else:
        [latmax, lonmin] = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
        [latmin, lonmax] = GEO.gtile_to_wgs84(
            til_x_left + 16, til_y_top + 16, zoomlevel
        )
        [xmin, ymax] = GEO.geo_to_webm(lonmin, latmax)
        [xmax, ymin] = GEO.geo_to_webm(lonmax, latmin)
        (success, big_image) = build_texture_from_bbox_and_size(
            [xmin, ymax, xmax, ymin], "3857", (width, height), provider,
            report=report,
        )
    # if stop flag we do not wish to imprint a white texture
    if UI.red_flag:
        return 0
    if not success:
        UI.lvprint(
            1,
            "Part of image",
            file_name,
            "could not be obtained ",
            "(even at lower ZL), it was filled with white there.",
        )
        incomplete_imgs.setdefault(tile_coords, []).append(file_name)
        white_jpg_paths.setdefault(tile_coords, set()).add(
            os.path.join(file_dir, file_name))
        if report.only_no_data():
            no_data_imgs.setdefault(tile_coords, []).append(file_name)
    if report.down_sample >= COARSE_NOTE_FROM:
        coarse_imgs.setdefault(tile_coords, {})[file_name] = (
            report.coarsest_zl)
    if report.fallbacks:
        fallback_imgs.setdefault(tile_coords, {})[file_name] = sorted(
            report.fallbacks)
    out_file = os.path.join(file_dir, file_name)
    tmp_file = FNAMES.temp_path_for(out_file)
    try:
        os.makedirs(file_dir, exist_ok=True)
        if super_resol_factor == 1:
            big_image.save(tmp_file)
        else:
            big_image.resize(
                (
                    int(width / super_resol_factor),
                    int(height / super_resol_factor),
                ),
                Image.Resampling.BICUBIC,
            ).save(tmp_file)
        FNAMES.finish_temp_file(tmp_file, out_file)
    except Exception as e:
        try:
            os.remove(tmp_file)
        except OSError:
            pass
        UI.lvprint(
            0,
            "OS Error : could not save orthophoto on disk, ",
            "received message :",
            e,
        )
        return 0
    downloaded_imgs.setdefault(tile_coords, set()).add(file_name)
    return 1


################################################################################

################################################################################
def rules_tag():
    """What a JPG made now is made under (#236): IMAGERY_RULES and the
    settings that act at download (those acting at conversion, such as
    colour_field or remove_watermarks, leave the JPG as it is)."""
    return json.dumps([
        IMAGERY_RULES, bool(snow_free_imagery), bool(grey_placeholders),
        bool(sharpest_imagery),
        list(sharpest_candidates) if sharpest_imagery else [],
        list(imagery_fallback)])


def texture_tiles(til_x_left, til_y_top, zoomlevel):
    """[(lat, lon)] of the 1 x 1 degree tiles texture's area lies in."""
    (lat_top, lon_left) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
    (lat_bot, lon_right) = GEO.gtile_to_wgs84(til_x_left + 16, til_y_top + 16,
                                              zoomlevel)
    eps = 1e-9  # a texture edge on a tile edge reaches no further
    return [(lat, lon)
            for lat in range(floor(lat_bot + eps), floor(lat_top - eps) + 1)
            for lon in range(floor(lon_left + eps), floor(lon_right - eps) + 1)]


def _restore_entry(tile_coords, file_name, entry):
    """This run's notes for texture file_name as its imagery record entry
    (O4_Tile_Utils.imagery_entries) gives them."""
    for (key, d, conv) in (("fallback", fallback_imgs, list),
                           ("coarse", coarse_imgs, int),
                           ("snow_free", snow_free_imgs, str),
                           ("snow_pieces", snow_free_pieces, dict),
                           ("grey_pieces", grey_pieces, dict),
                           ("sharper", sharper_imgs, str)):
        if key in entry:
            d.setdefault(tile_coords, {})[file_name] = conv(entry[key])


def shared_from_neighbour(tile, file_dir, file_name, attrs):
    """Copy texture file_name's JPG into file_dir from a neighbour tile that
    finished it under this run's rules_tag (#236), with its record entry.
    Returns that tile's coords, or None (then it is downloaded)."""
    (til_x_left, til_y_top, zoomlevel, provider_code) = attrs
    provider = providers_dict[provider_code]
    key = os.path.splitext(file_name)[0]
    tag = rules_tag()
    own = os.path.normcase(os.path.abspath(file_dir))
    for (lat, lon) in texture_tiles(til_x_left, til_y_top, zoomlevel):
        if (lat, lon) == (tile.lat, tile.lon):
            continue
        n_dir = FNAMES.jpeg_file_dir_from_attributes(lat, lon, zoomlevel,
                                                     provider)
        if os.path.normcase(os.path.abspath(n_dir)) == own:
            continue  # one folder for both (a "grouped" provider)
        src = os.path.join(n_dir, file_name)
        record = FNAMES.imagery_record_file(
            FNAMES.build_dir(lat, lon, getattr(tile, "custom_build_dir", "")),
            lat, lon)
        try:
            with open(record, encoding="utf-8") as f:
                rec = json.load(f)
            # the record covers this JPG only if written after it: a run
            # that stopped or is still going wrote none, or an older one
            if (rec.get("rules", {}).get(key) != tag
                    or os.path.getmtime(src) > os.path.getmtime(record)):
                continue
            entry = rec.get("textures", {}).get(key, {})
            if not isinstance(entry, dict):
                continue
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        out_file = os.path.join(file_dir, file_name)
        tmp_file = FNAMES.temp_path_for(out_file)
        try:
            os.makedirs(file_dir, exist_ok=True)
            shutil.copyfile(src, tmp_file)
            FNAMES.finish_temp_file(tmp_file, out_file)
        except OSError:
            try:
                os.remove(tmp_file)
            except OSError:
                pass
            continue
        tile_coords = FNAMES.short_latlon(tile.lat, tile.lon)
        n_coords = FNAMES.short_latlon(lat, lon)
        with snow_region_lock:
            _restore_entry(tile_coords, file_name, entry)
            shared_imgs.setdefault(tile_coords, {})[file_name] = (
                n_coords, tuple(attrs))
            downloaded_imgs.setdefault(tile_coords, set()).add(file_name)
        return n_coords
    return None


def build_jpeg_ortho(
    tile, til_x_left, til_y_top, zoomlevel, provider_code, out_file_name=""
):
    texture_attributes = (til_x_left, til_y_top, zoomlevel, provider_code)
    if provider_code in local_combined_providers_dict:
        data_found = False
        for rlayer in local_combined_providers_dict[provider_code]:
            (y0, x0) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
            (y1, x1) = GEO.gtile_to_wgs84(
                til_x_left + 16, til_y_top + 16, zoomlevel
            )
            is_mask_layer = (
                (tile.lat, tile.lon, tile.mask_zl)
                if rlayer["priority"] == "mask"
                else False
            )
            accept_layer = len(
                local_combined_providers_dict[provider_code]
            ) == 1 or has_data(
                (x0, y0, x1, y1), rlayer["extent_code"], is_mask_layer
            )
            if accept_layer:
                data_found = True
                true_til_x_left = til_x_left
                true_til_y_top = til_y_top
                true_zl = zoomlevel
                if "max_zl" in providers_dict[rlayer["layer_code"]]:
                    max_zl = int(providers_dict[rlayer["layer_code"]]["max_zl"])
                    if max_zl < zoomlevel:
                        (latmed, lonmed) = GEO.gtile_to_wgs84(
                            til_x_left + 8, til_y_top + 8, zoomlevel
                        )
                        (
                            true_til_x_left,
                            true_til_y_top,
                        ) = GEO.wgs84_to_orthogrid(latmed, lonmed, max_zl)
                        true_zl = max_zl
                true_texture_attributes = (
                    true_til_x_left,
                    true_til_y_top,
                    true_zl,
                    rlayer["layer_code"],
                )
                true_file_name = FNAMES.jpeg_file_name_from_attributes(
                    true_til_x_left,
                    true_til_y_top,
                    true_zl,
                    rlayer["layer_code"],
                )
                true_file_dir = FNAMES.jpeg_file_dir_from_attributes(
                    tile.lat,
                    tile.lon,
                    true_zl,
                    providers_dict[rlayer["layer_code"]],
                )
                if not os.path.isfile(
                    os.path.join(true_file_dir, true_file_name)
                ):
                    UI.vprint(
                        1,
                        "   Downloading missing orthophoto "
                        + true_file_name
                        + " (for combining in "
                        + provider_code
                        + ")",
                    )
                    coords = FNAMES.short_latlon(tile.lat, tile.lon)
                    if not download_jpeg_ortho(
                        true_file_dir, true_file_name, *true_texture_attributes,
                        tile_coords=coords,
                    ):
                        return 0
                    if true_file_name in incomplete_imgs.get(coords, ()):
                        # the combined texture's DDS goes with it (#249)
                        white_dds_names.setdefault(coords, set()).add(
                            FNAMES.dds_file_name_from_attributes(
                                *texture_attributes))
                else:
                    UI.vprint(
                        2,
                        "   The orthophoto "
                        + true_file_name
                        + " (for combining in "
                        + provider_code
                        + ") "
                        + "is already present.",
                    )
        if not data_found:
            UI.lvprint(
                1,
                "     -> !!! Warning : No data found for building "
                + "the combined texture",
                FNAMES.dds_file_name_from_attributes(*texture_attributes),
                " !!!",
            )
            return 0
        if out_file_name:
            big_img = combine_textures(
                tile, til_x_left, til_y_top, zoomlevel, provider_code
            )
            big_img.convert("RGB").save(out_file_name)
        # In case one would like to save combined orthos as jpegs (this can be
        # useful to use different masks parameters for imagery masks layers and
        # actual masks.
        elif provider_code in providers_dict:
            file_name = FNAMES.jpeg_file_name_from_attributes(
                til_x_left, til_y_top, zoomlevel, provider_code
            )
            file_dir = FNAMES.jpeg_file_dir_from_attributes(
                tile.lat, tile.lon, zoomlevel, providers_dict[provider_code]
            )
            big_img = combine_textures(
                tile, til_x_left, til_y_top, zoomlevel, provider_code
            )
            out_file = os.path.join(file_dir, file_name)
            tmp_file = FNAMES.temp_path_for(out_file)
            try:
                os.makedirs(file_dir, exist_ok=True)
                big_img.convert("RGB").save(tmp_file)
                FNAMES.finish_temp_file(tmp_file, out_file)
            except Exception as e:
                try:
                    os.remove(tmp_file)
                except OSError:
                    pass
                UI.lvprint(
                    0,
                    "OS Error : could not save orthophoto on disk, "
                    + "received message :",
                    e,
                )
                return 0
    elif provider_code in providers_dict:
        file_name = FNAMES.jpeg_file_name_from_attributes(
            til_x_left, til_y_top, zoomlevel, provider_code
        )
        file_dir = FNAMES.jpeg_file_dir_from_attributes(
            tile.lat, tile.lon, zoomlevel, providers_dict[provider_code]
        )
        if not os.path.isfile(os.path.join(file_dir, file_name)):
            shared = shared_from_neighbour(tile, file_dir, file_name,
                                           texture_attributes)
            if shared:
                UI.vprint(1, f"   Orthophoto {file_name} taken from tile "
                             f"{shared}, which shares it.")
                return 1
            UI.vprint(1, "   Downloading missing orthophoto " + file_name)
            if not download_jpeg_ortho(
                file_dir, file_name, *texture_attributes,
                tile_coords=FNAMES.short_latlon(tile.lat, tile.lon),
            ):
                return 0
        else:
            UI.vprint(
                2, "   The orthophoto " + file_name + " is already present."
            )
    else:
        (tlat, tlon) = GEO.gtile_to_wgs84(
            til_x_left + 8, til_y_top + 8, zoomlevel
        )
        UI.vprint(
            1,
            "   Unknown provider",
            provider_code,
            "or it has no data around",
            tlat,
            tlon,
            ".",
        )
        return 0
    return 1


################################################################################

################################################################################
# Not used in Ortho4XP itself but useful for testing combined color filters at
# low zl
################################################################################


################################################################################

################################################################################
def build_geotiffs(tile, texture_attributes_list):
    UI.red_flag = False
    timer = time.time()
    initialize_color_filters_dict()
    initialize_providers_dict()
    initialize_combined_providers_dict()
    done = 0
    todo = len(texture_attributes_list)
    for texture_attributes in texture_attributes_list:
        (til_x_left, til_y_top, zoomlevel, provider_code) = texture_attributes
        if build_jpeg_ortho(
            tile, til_x_left, til_y_top, zoomlevel, provider_code
        ):
            convert_texture(
                tile,
                til_x_left,
                til_y_top,
                zoomlevel,
                provider_code,
                type="tif",
            )
        done += 1
        UI.progress_bar(1, int(100 * done / todo))
        if UI.red_flag:
            UI.exit_message_and_bottom_line()
    UI.timings_and_bottom_line(timer)
    return


################################################################################

################################################################################
def create_tile_preview(lat, lon, zoomlevel, provider_code):
    UI.red_flag = False
    if not os.path.exists(FNAMES.Preview_dir):
        os.makedirs(FNAMES.Preview_dir)
    filepreview = FNAMES.preview(lat, lon, zoomlevel, provider_code)
    if not os.path.isfile(filepreview):
        provider = providers_dict[provider_code]
        (til_x_min, til_y_min) = GEO.wgs84_to_gtile(lat + 1, lon, zoomlevel)
        (til_x_max, til_y_max) = GEO.wgs84_to_gtile(lat, lon + 1, zoomlevel)
        width = (til_x_max + 1 - til_x_min) * 256
        height = (til_y_max + 1 - til_y_min) * 256
        if "grid_type" in provider and provider["grid_type"] == "webmercator":
            tilbox = (til_x_min, til_y_min, til_x_max + 1, til_y_max + 1)
            dico_progress = {"done": 0, "bar": 1}
            (success, big_image) = build_texture_from_tilbox(
                tilbox, zoomlevel, provider, progress=dico_progress
            )
        # if not we are in the world of epsg:3857 bboxes
        else:
            (latmax, lonmin) = GEO.gtile_to_wgs84(
                til_x_min, til_y_min, zoomlevel
            )
            (latmin, lonmax) = GEO.gtile_to_wgs84(
                til_x_max + 1, til_y_max + 1, zoomlevel
            )
            (xmin, ymax) = GEO.geo_to_webm(lonmin, latmax)
            (xmax, ymin) = GEO.geo_to_webm(lonmax, latmin)
            (success, big_image) = build_texture_from_bbox_and_size(
                (xmin, ymax, xmax, ymin), "3857", (width, height), provider
            )
        if success:
            big_image.save(filepreview)
            return 1
        else:
            try:
                big_image.save(filepreview)
            except (AttributeError, OSError):
                pass
            return 0
    return 1


################################################################################

################################################################################
#
#  PART II : Methods to transform textures (warp, color transform, combine)
#
################################################################################

################################################################################
def gdalwarp_alternative(s_bbox, s_epsg, s_im, t_bbox, t_epsg, t_size):
    [s_ulx, s_uly, s_lrx, s_lry] = s_bbox
    [t_ulx, t_uly, t_lrx, t_lry] = t_bbox
    (s_w, s_h) = s_im.size
    (t_w, t_h) = t_size
    t_quad = (0, 0, t_w, t_h)
    meshes = []

    def cut_quad_into_grid(quad, steps):
        w = quad[2] - quad[0]
        h = quad[3] - quad[1]
        x_step = w / float(steps)
        y_step = h / float(steps)
        y = quad[1]
        for k in range(steps):
            x = quad[0]
            for l in range(steps):
                yield (int(x), int(y), int(x + x_step), int(y + y_step))
                x += x_step
            y += y_step

    inv_proj = GEO.transformer(t_epsg, s_epsg)
    
    for quad in cut_quad_into_grid(t_quad, 8):
        s_quad = []
        for (t_pixx, t_pixy) in [
            (quad[0], quad[1]),
            (quad[0], quad[3]),
            (quad[2], quad[3]),
            (quad[2], quad[1]),
        ]:
            t_x = t_ulx + t_pixx / t_w * (t_lrx - t_ulx)
            t_y = t_uly - t_pixy / t_h * (t_uly - t_lry)
            (s_x, s_y) = inv_proj.transform(t_x, t_y)
            s_pixx = int(round((s_x - s_ulx) / (s_lrx - s_ulx) * s_w))
            s_pixy = int(round((s_uly - s_y) / (s_uly - s_lry) * s_h))
            s_quad.extend((s_pixx, s_pixy))
        meshes.append((quad, s_quad))
    return s_im.transform(t_size, Image.MESH, meshes, Image.Resampling.BICUBIC)


################################################################################

################################################################################
def color_transform(im, color_code):
    try:
        for color_filter in color_filters_dict[color_code]:
            # both range from -127 to 127,
            # http://gimp.sourcearchive.com/documentation/2.6.1/\
            # gimpbrightnesscontrastconfig_8c-source.html
            if color_filter[0] == "brightness-contrast":
                (brightness, contrast) = color_filter[1:3]
                if brightness >= 0:
                    im = im.point(
                        lambda i: 128
                        + tan(pi / 4 * (1 + contrast / 128))
                        * (brightness + (255 - brightness) / 255 * i - 128)
                    )
                else:
                    im = im.point(
                        lambda i: 128
                        + tan(pi / 4 * (1 + contrast / 128))
                        * ((255 + brightness) / 255 * i - 128)
                    )
            elif color_filter[0] == "saturation":
                saturation = color_filter[1]
                im = ImageEnhance.Color(im).enhance(1 + saturation / 100)
            elif color_filter[0] == "sharpness":
                im = ImageEnhance.Sharpness(im).enhance(color_filter[1])
            elif color_filter[0] == "blur":
                im = im.filter(ImageFilter.GaussianBlur(color_filter[1]))
            # levels range between 0 and 255, gamma is neutral at 1
            # https://pippin.gimp.org/image-processing/chap_point.html
            elif color_filter[0] == "levels":
                bands = im.split()
                for j in [0, 1, 2]:
                    in_min, gamma, in_max, out_min, out_max = color_filter[
                        5 * j + 1 : 5 * j + 6
                    ]
                    bands[j].paste(
                        bands[j].point(
                            lambda i: out_min
                            + (out_max - out_min)
                            * (
                                (max(in_min, min(i, in_max)) - in_min)
                                / (in_max - in_min)
                            )
                            ** (1 / gamma)
                        )
                    )
                im = Image.merge(im.mode, bands)
        return im
    except Exception as e:
        # Keep the unfiltered image rather than failing the texture, but say
        # so (once per filter): silently wrong colours are hard to trace.
        if color_code not in _failed_color_filters:
            _failed_color_filters.add(color_code)
            UI.lvprint(
                1, "WARNING: color filter", color_code, "could not be applied",
                f"({type(e).__name__}: {e}), using unfiltered imagery.",
            )
        return im


################################################################################

################################################################################
def combine_textures(tile, til_x_left, til_y_top, zoomlevel, provider_code):
    big_image = Image.new("RGBA", (4096, 4096))
    (y0, x0) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
    (y1, x1) = GEO.gtile_to_wgs84(til_x_left + 16, til_y_top + 16, zoomlevel)
    mask_weight_below = numpy.zeros((4096, 4096), dtype=numpy.uint16)
    # we do not need to bother with masks then
    if len(local_combined_providers_dict[provider_code]) == 1:
        rlayer = local_combined_providers_dict[provider_code][0]
        true_til_x_left = til_x_left
        true_til_y_top = til_y_top
        true_zl = zoomlevel
        crop = False
        if "max_zl" in providers_dict[rlayer["layer_code"]]:
            max_zl = int(providers_dict[rlayer["layer_code"]]["max_zl"])
            if max_zl < zoomlevel:
                (latmed, lonmed) = GEO.gtile_to_wgs84(
                    til_x_left + 8, til_y_top + 8, zoomlevel
                )
                (true_til_x_left, true_til_y_top) = GEO.wgs84_to_orthogrid(
                    latmed, lonmed, max_zl
                )
                true_zl = max_zl
                crop = True
                pixx0 = round(
                    256
                    * (til_x_left * 2 ** (max_zl - zoomlevel) - true_til_x_left)
                )
                pixy0 = round(
                    256
                    * (til_y_top * 2 ** (max_zl - zoomlevel) - true_til_y_top)
                )
                pixx1 = round(pixx0 + 2 ** (12 - zoomlevel + max_zl))
                pixy1 = round(pixy0 + 2 ** (12 - zoomlevel + max_zl))
        true_file_name = FNAMES.jpeg_file_name_from_attributes(
            true_til_x_left, true_til_y_top, true_zl, rlayer["layer_code"]
        )
        true_file_dir = FNAMES.jpeg_file_dir_from_attributes(
            tile.lat, tile.lon, true_zl, providers_dict[rlayer["layer_code"]]
        )
        true_im = Image.open(os.path.join(true_file_dir, true_file_name))
        true_im = _remove_watermarks(tile, true_im,
                                     providers_dict[rlayer["layer_code"]],
                                     true_file_name)
        UI.vprint(2, "Imprinting for provider", rlayer, til_x_left, til_y_top)
        true_im = color_transform(true_im, rlayer["color_code"])
        if rlayer["priority"] == "mask" and tile.sea_texture_blur:
            UI.vprint(2, "Blur of a mask !")
            true_im = true_im.filter(
                ImageFilter.GaussianBlur(
                    tile.sea_texture_blur * 2 ** (true_zl - 17)
                )
            )
        if crop:
            true_im = true_im.crop((pixx0, pixy0, pixx1, pixy1)).resize(
                (4096, 4096), Image.Resampling.BICUBIC
            )
        UI.vprint(2, "Finished imprinting", til_x_left, til_y_top)
        return true_im
    # the real situation now where there are more than one layer with data
    for rlayer in local_combined_providers_dict[provider_code][::-1]:
        mask = has_data(
            (x0, y0, x1, y1),
            rlayer["extent_code"],
            return_mask=True,
            is_mask_layer=(tile.lat, tile.lon, tile.mask_zl)
            if rlayer["priority"] == "mask"
            else False,
        )
        if not mask:
            continue
        # we turn the image mask into an array
        mask = numpy.array(mask, dtype=numpy.uint16)
        true_til_x_left = til_x_left
        true_til_y_top = til_y_top
        true_zl = zoomlevel
        crop = False
        if "max_zl" in providers_dict[rlayer["layer_code"]]:
            max_zl = int(providers_dict[rlayer["layer_code"]]["max_zl"])
            if max_zl < zoomlevel:
                (latmed, lonmed) = GEO.gtile_to_wgs84(
                    til_x_left + 8, til_y_top + 8, zoomlevel
                )
                (true_til_x_left, true_til_y_top) = GEO.wgs84_to_orthogrid(
                    latmed, lonmed, max_zl
                )
                true_zl = max_zl
                crop = True
                pixx0 = round(
                    256
                    * (til_x_left * 2 ** (max_zl - zoomlevel) - true_til_x_left)
                )
                pixy0 = round(
                    256
                    * (til_y_top * 2 ** (max_zl - zoomlevel) - true_til_y_top)
                )
                pixx1 = round(pixx0 + 2 ** (12 - zoomlevel + max_zl))
                pixy1 = round(pixy0 + 2 ** (12 - zoomlevel + max_zl))
        true_file_name = FNAMES.jpeg_file_name_from_attributes(
            true_til_x_left, true_til_y_top, true_zl, rlayer["layer_code"]
        )
        true_file_dir = FNAMES.jpeg_file_dir_from_attributes(
            tile.lat, tile.lon, true_zl, providers_dict[rlayer["layer_code"]]
        )
        true_im = Image.open(os.path.join(true_file_dir, true_file_name))
        true_im = _remove_watermarks(tile, true_im,
                                     providers_dict[rlayer["layer_code"]],
                                     true_file_name)
        UI.vprint(2, "Imprinting for provider", rlayer, til_x_left, til_y_top)
        true_im = color_transform(true_im, rlayer["color_code"])
        if rlayer["priority"] == "mask" and tile.sea_texture_blur:
            UI.vprint(2, "Blur of a mask !")
            true_im = true_im.filter(
                ImageFilter.GaussianBlur(
                    tile.sea_texture_blur * 2 ** (true_zl - 17)
                )
            )
        if crop:
            true_im = true_im.crop((pixx0, pixy0, pixx1, pixy1)).resize(
                (4096, 4096), Image.Resampling.BICUBIC
            )
        # in case the smoothing of the extent mask was too strong we remove the
        # the mask (where it is nor 0 nor 255) the pixels for which the true_im
        # is all white or all black
        true_arr = numpy.array(true_im).astype(numpy.uint16)
        mask[
            (numpy.sum(true_arr, axis=2) >= 735) * (mask >= 1) * (mask <= 253)
        ] = 0
        mask[
            (numpy.sum(true_arr, axis=2) <= 35) * (mask >= 1) * (mask <= 253)
        ] = 0
        if rlayer["priority"] == "low":
            # low priority layers, do not increase mask_weight_below
            wasnt_zero = (mask_weight_below + mask) != 0
            mask[wasnt_zero] = (
                255 * mask[wasnt_zero] / (mask_weight_below + mask)[wasnt_zero]
            )
        elif rlayer["priority"] in ["high", "mask"]:
            mask_weight_below += mask
        elif rlayer["priority"] == "medium":
            not_zero = mask != 0
            mask_weight_below += mask
            mask[not_zero] = 255 * mask[not_zero] / mask_weight_below[not_zero]
            # undecided about the next two lines
            # was_zero=mask_weight_below==0
            # mask[was_zero]=255
        # we turn back the array mask into an image
        mask = Image.fromarray(mask.astype(numpy.uint8))
        big_image = Image.composite(true_im, big_image, mask)
    UI.vprint(2, "Finished imprinting", til_x_left, til_y_top)
    return big_image


def _lake_seams(tile, big_image, til_x_left, til_y_top, zoomlevel):
    """big_image with GO2's capture seams on its inland water levelled out
    (#183), or as it was when the setting is off, there is no seam or the
    step's DSF build gave no triangles (a texture converted outside step
    3)."""
    if not lake_seams:
        return big_image
    coords = FNAMES.short_latlon(tile.lat, tile.lon)
    tris = CF.inland_water.get(coords)
    if tris is None:
        return big_image
    beyond = CF.border_water.get(coords)
    n = big_image.size[0]
    (lat, _) = GEO.gtile_to_wgs84(til_x_left + 8, til_y_top + 8, zoomlevel)
    m_px = GEO.webmercator_pixel_size(lat, zoomlevel) * 4096 / n
    # Where the lakes' shapes beyond the tile's border are not known the
    # lake goes on there as at the border: no shore there, and the pieces
    # that go on into the next tile are faded out at the border
    # (SEAMS._border_fade). Known (#284), both tiles find the same pieces.
    inside = None if beyond is not None else CF.tile_box(
        n, tile.lat, tile.lon, til_x_left, til_y_top, zoomlevel, 16)
    out = big_image
    for group in CF.lake_groups(beyond):
        water = CF.lake_mask(group, tris, beyond, tile.lat, tile.lon,
                             til_x_left, til_y_top, zoomlevel, SEAMS.WORK_PX,
                             16)
        if water is None:
            continue
        rgb = out if out.mode == "RGB" else out.convert("RGB")
        levelled = SEAMS.level_seams(rgb, water, m_px, inside)
        if levelled is not rgb:
            out = levelled
    if out is not big_image and big_image.mode == "RGBA":
        out.putalpha(big_image.getchannel("A"))
    return out


def _sea_seams(tile, big_image, til_x_left, til_y_top, zoomlevel):
    """big_image with GO2's capture seams on its sea levelled out (#192),
    or as it was when the setting is off, there is no seam or the step's
    DSF build gave no triangles (a texture converted outside step 3)."""
    if not sea_seams:
        return big_image
    coords = FNAMES.short_latlon(tile.lat, tile.lon)
    size = SEAMS.WORK_PX
    water = None
    ice = snow_possible(coords)
    tiles = texture_tiles(til_x_left, til_y_top, zoomlevel)
    if len(tiles) > 1 and CF.all_water.get(coords) is not None:
        # A texture over the tile's border: the next tile levels its own
        # copy and must see the same sea. Each took its own triangles and
        # copied the border's pixels beyond, found other seams and moved
        # the water along the border by up to 18 levels (46.895 S, 168 E;
        # #286). The mask shows the sea on both sides. Whether ice is
        # possible is asked of the latitude, not of one tile's summits.
        water = XPW.sea_of_mask(tile, til_x_left, til_y_top, zoomlevel, size)
        ice = any(lat >= SNOW_LAT or lat + 1 <= -SNOW_LAT
                  for (lat, _) in tiles)
    if water is None:
        water = CF.water_raster(CF.all_water.get(coords), til_x_left,
                                til_y_top, zoomlevel, size)
        if water is None:
            return big_image
        # inland water is lake_seams' (#183): the sea is all water but that
        inland = CF.water_raster(CF.inland_water.get(coords), til_x_left,
                                 til_y_top, zoomlevel, size)
        if inland is not None:
            water = numpy.clip(water - inland, 0, 1)
        # no mask (none was made: no shore in this texture, or masks are
        # not in use): the sea goes on beyond the tile's border as at it
        water = CF.beyond_tile(water, tile.lat, tile.lon, til_x_left,
                               til_y_top, zoomlevel, 16)
    if not water.any():
        return big_image
    n = big_image.size[0]
    (lat, _) = GEO.gtile_to_wgs84(til_x_left + 8, til_y_top + 8, zoomlevel)
    m_px = GEO.webmercator_pixel_size(lat, zoomlevel) * 4096 / n
    alpha = big_image.getchannel("A") if big_image.mode == "RGBA" else None
    out = SEA_SEAMS.level_seams(big_image.convert("RGB"), water, m_px,
                                ice=ice)
    if out is big_image or alpha is None:
        return out
    out.putalpha(alpha)
    return out


def _lake_fade(tile, big_image, til_x_left, til_y_top, zoomlevel):
    """big_image with its inland water faded (#181), or as it was when the
    setting is off, the texture has no inland water or the step's DSF build
    gave no triangles (a texture converted outside step 3)."""
    if not lake_fade:
        return big_image
    coords = FNAMES.short_latlon(tile.lat, tile.lon)
    tris = CF.inland_water.get(coords)
    if tris is None:
        return big_image
    beyond = CF.border_water.get(coords)
    (lat, _) = GEO.gtile_to_wgs84(til_x_left + 8, til_y_top + 8, zoomlevel)
    m_px = GEO.webmercator_pixel_size(lat, zoomlevel)
    ref3 = None
    out = big_image
    for group in CF.lake_groups(beyond):
        # 1024 px for the texture and 128 (2 ZL tiles, > 3 sigma of the
        # shore blur) of the ground around it on each side
        water = CF.lake_mask(group, tris, beyond, tile.lat, tile.lon,
                             til_x_left - 2, til_y_top - 2, zoomlevel, 1280,
                             20)
        if water is None or not water[128:1152, 128:1152].any():
            continue
        # the water colour from the 3x3 reference pieces around the texture,
        # so that it is the same on both sides of a texture border
        if ref3 is None:
            ref3 = colour_reference3(tile, til_x_left, til_y_top, zoomlevel,
                                     "lake_fade")
        # 768 px for 48 ZL tiles: 16 texture pixels each
        water3 = CF.lake_mask(group, tris, beyond, tile.lat, tile.lon,
                              til_x_left - 16, til_y_top - 16, zoomlevel, 768,
                              48, reach=CF.BEYOND_M / (16 * m_px))
        if water3 is None:
            continue
        inside = None if group != "all" else CF.tile_box(
            ref3.size[0], tile.lat, tile.lon, til_x_left - 16,
            til_y_top - 16, zoomlevel, 48)
        (colour, known) = CF.water_colour(ref3, water3, m_px, inside)
        third = ref3.size[0] // 3
        middle = ref3.crop((third, third, 2 * third, 2 * third))
        out = CF.lake_fade(out if out.mode == "RGB" else out.convert("RGB"),
                           colour, water, m_px, margin=128, known=known,
                           ref=middle)
    if out is not big_image and big_image.mode == "RGBA":
        out.putalpha(big_image.getchannel("A"))
    return out


################################################################################

def _fetch_reference(ref_zl, x, y, ref):
    """COLOUR_REF's piece from its server, asked again after
    REFERENCE_WAITS (#288: one refused picture failed the whole tile)."""
    for wait in REFERENCE_WAITS + (None,):
        (ok, image) = get_wmts_image(ref_zl, x, y, ref, texture_session(1),
                                     fallback=False, max_down_sample=0)
        if ok:
            _reference_down[0] = 0.0
            return image
        if UI.red_flag or time.time() < _reference_down[0]:
            return None
        if wait is None:
            _reference_down[0] = time.time() + REFERENCE_NO_WAIT
            return None
        UI.vprint(1, f"   {ref.get('code', COLOUR_REF)} did not send a colour reference "
                  f"(ZL{ref_zl} {x} {y}), asking again in {wait} s.")
        if not _sleep_unless_stopped(wait):
            return None


def colour_reference(tile, til_x_left, til_y_top, zoomlevel):
    """The reference image of a texture's ground, or None: COLOUR_REF's, in
    the far north and under Greenland's white mask COLOUR_REF_NORTH's
    (#296). Worked out per pixel row, so that textures meet."""
    if COLOUR_REF_NORTH not in providers_dict:
        return _reference_piece(tile, til_x_left, til_y_top, zoomlevel,
                                COLOUR_REF)
    (lat1, lon0) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
    (lat0, lon1) = GEO.gtile_to_wgs84(til_x_left + 16, til_y_top + 16,
                                      zoomlevel)
    if lat0 >= NORTH_LAT[1]:
        return _reference_piece(tile, til_x_left, til_y_top, zoomlevel,
                                COLOUR_REF_NORTH)
    image = _reference_piece(tile, til_x_left, til_y_top, zoomlevel,
                             COLOUR_REF)
    if image is None:
        return None
    own = numpy.asarray(image.convert("RGB"), dtype=numpy.float32)
    n = own.shape[0]
    share = numpy.zeros((n, own.shape[1]), numpy.float32)
    if (MASK_BOX[0] <= lat0 <= MASK_BOX[1]
            and MASK_BOX[2] <= lon0 and lon1 <= MASK_BOX[3]):
        share[own.min(axis=2) >= MASK_WHITE] = 1
    lats = lat1 + (lat0 - lat1) * (numpy.arange(n) + 0.5) / n
    north = numpy.clip((lats - NORTH_LAT[0]) / (NORTH_LAT[1] - NORTH_LAT[0]),
                       0, 1)
    share = numpy.maximum(share, north[:, None].astype(numpy.float32))
    if not share.any():
        return image
    older = _reference_piece(tile, til_x_left, til_y_top, zoomlevel,
                             COLOUR_REF_NORTH)
    if older is None:
        return None
    older = numpy.asarray(older.convert("RGB").resize(
        (own.shape[1], n)), dtype=numpy.float32)
    out = own + (older - own) * share[..., None]
    return Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8))


def _reference_piece(tile, til_x_left, til_y_top, zoomlevel, code):
    """Reference provider code's image of a texture's ground, or None. Its
    piece at zoomlevel - 4 (or at its max_zl, cropped) is kept on disk: a
    texture converted again (refresh, step 3 again) needs no download."""
    ref = providers_dict.get(code)
    if ref is None or zoomlevel < 4:
        return None
    ref_zl = min(zoomlevel - 4, int(ref.get("max_zl", zoomlevel - 4)))
    shift = zoomlevel - ref_zl
    (x, y) = (til_x_left >> shift, til_y_top >> shift)
    file_dir = FNAMES.jpeg_file_dir_from_attributes(tile.lat, tile.lon,
                                                    ref_zl, ref)
    path = os.path.join(file_dir, "ref_" + FNAMES.jpeg_file_name_from_attributes(
        x, y, ref_zl, code))
    try:
        image = Image.open(path)
        image.load()
    except (OSError, ValueError):
        image = _fetch_reference(ref_zl, x, y, ref)
        if image is None:
            return None
        os.makedirs(file_dir, exist_ok=True)
        tmp = FNAMES.temp_path_for(path)
        image.convert("RGB").save(tmp, quality=92)
        FNAMES.finish_temp_file(tmp, path)
    if shift == 4:
        return image
    # the texture is a part of the piece: its 16 tiles at zoomlevel
    n = image.size[0] / 2 ** shift
    (px, py) = ((til_x_left - (x << shift)) * n, (til_y_top - (y << shift)) * n)
    return image.crop((round(px), round(py), round(px + 16 * n),
                       round(py + 16 * n)))


def colour_reference3(tile, til_x_left, til_y_top, zoomlevel, why):
    """The 3 x 3 mosaic of COLOUR_REF's images around a texture (each kept
    on disk, shared by the neighbours); OSError if one is missing."""
    ref3 = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            ref = colour_reference(tile, til_x_left + 16 * dx,
                                   til_y_top + 16 * dy, zoomlevel)
            if ref is None:
                raise ReferenceMissing(
                    f"no {COLOUR_REF} colour reference ({why})")
            if ref3 is None:
                n = ref.size[0]
                ref3 = Image.new("RGB", (3 * n, 3 * n))
            ref3.paste(ref.convert("RGB").resize((n, n)),
                       ((dx + 1) * n, (dy + 1) * n))
    return ref3


def _outdated(path):
    """True during a rebuild (O4_REBUILD_SINCE) for a JPG made before it: its
    tile is still to be built and fetches it again."""
    import O4_Tile_Utils as TILE  # it imports this module
    since = TILE._rebuild_since()
    try:
        return since is not None and os.path.getmtime(path) < since
    except OSError:
        return False


def _near_path(tile, til_x_left, til_y_top, zoomlevel, provider):
    """Where fetch_near_textures keeps its small copy of a texture. The name
    holds the rules it was made by: older ones are not used."""
    tag = hashlib.sha1(rules_tag().encode()).hexdigest()[:8]
    return os.path.join(
        FNAMES.jpeg_file_dir_from_attributes(tile.lat, tile.lon, zoomlevel,
                                             provider),
        "near_" + tag + "_" + FNAMES.jpeg_file_name_from_attributes(
            til_x_left, til_y_top, zoomlevel, provider["code"]))


def _neighbour_path(tile, til_x_left, til_y_top, zoomlevel, provider):
    """The JPG on disk that shows texture (til_x_left, til_y_top) to its
    neighbours' colour field, or None: this tile's own, that of a tile it
    lies in (not one the rebuild makes again), or fetch_near_textures'."""
    name = FNAMES.jpeg_file_name_from_attributes(til_x_left, til_y_top,
                                                 zoomlevel, provider["code"])
    own = os.path.join(FNAMES.jpeg_file_dir_from_attributes(
        tile.lat, tile.lon, zoomlevel, provider), name)
    if os.path.isfile(own):
        return own
    for (lat, lon) in texture_tiles(til_x_left, til_y_top, zoomlevel):
        path = os.path.join(FNAMES.jpeg_file_dir_from_attributes(
            lat, lon, zoomlevel, provider), name)
        if os.path.isfile(path) and not _outdated(path):
            return path
    path = _near_path(tile, til_x_left, til_y_top, zoomlevel, provider)
    return path if os.path.isfile(path) else None


NEAR_PX = 512  # size of the copies kept: the colour field reads STAT_PX


def near_textures_missing(tile, textures):
    """[attributes] of the textures around tile's border textures (among
    textures, attributes) that are not on disk (#285), of those in a tile
    that has a build folder: one that is, or will be, built."""
    custom = getattr(tile, "custom_build_dir", "")
    built = {}
    missing = set()
    for (x0, y0, zl, code) in textures:
        provider = providers_dict.get(code)
        if provider is None or len(texture_tiles(x0, y0, zl)) < 2:
            continue
        for dy in (-16, 0, 16):
            for dx in (-16, 0, 16):
                (x, y) = (x0 + dx, y0 + dy)
                if (x, y) == (x0, y0) or (x, y, zl, code) in missing:
                    continue
                here = texture_tiles(x, y, zl)
                for t in here:
                    if t not in built:
                        built[t] = os.path.isdir(
                            FNAMES.build_dir(t[0], t[1], custom))
                if any(built[t] for t in here) and _neighbour_path(
                        tile, x, y, zl, provider) is None:
                    missing.add((x, y, zl, code))
    return sorted(missing)


def fetch_near_textures(tile, textures, workers=1):
    """Fetches what near_textures_missing lists, as small copies (#285).

    A texture over the tile's border is in both tiles, each with its own
    copy. The colour field takes its 8 neighbours, and the tile built first
    had none of the next one's: the two copies had other colours along the
    border, up to 15 levels on the glaciers at 49 S. Both now see the same
    neighbours whichever is built first. Kept apart (near_...), so that the
    next tile makes its own choices (snow regions) for its textures. One
    that cannot be had is left out, as before, with a NOTE."""
    todo = near_textures_missing(tile, textures)
    if not todo or UI.red_flag:
        return 0
    UI.vprint(1, f"-> Fetching {len(todo)} texture(s) beyond the tile's border"
                 " for the colours along it.")
    failed = []

    def fetch(attrs):
        if UI.red_flag:
            return 0
        (x, y, zl, code) = attrs
        (lat, lon) = texture_tiles(x, y, zl)[0]
        # its records must not mix with a tile's that is built
        key = FNAMES.short_latlon(lat, lon) + " near"
        path = _near_path(tile, x, y, zl, providers_dict[code])
        full = FNAMES.temp_path_for(path)
        try:
            ok = download_jpeg_ortho(
                os.path.dirname(full), os.path.basename(full), x, y, zl,
                code, tile_coords=key)
            if ok and os.path.basename(full) not in incomplete_imgs.get(
                    key, ()):
                with Image.open(full) as im:
                    small = im.convert("RGB").resize(
                        (NEAR_PX, NEAR_PX), Image.Resampling.BOX)
                FNAMES.write_atomic(
                    path, lambda f: small.save(f, "JPEG", quality=95))
                return 1
        except Exception as e:
            UI.vprint(2, f"   {type(e).__name__}: {e}")
        finally:
            try:
                os.remove(full)
            except OSError:
                pass
        if not UI.red_flag:
            failed.append(attrs)
        return 0

    with ThreadPoolExecutor(max(1, workers)) as pool:
        done = sum(pool.map(fetch, todo))
    for d in (downloaded_imgs, grey_pieces, snow_free_imgs, snow_free_pieces,
              snow_seen, sharper_imgs, choice_fails, incomplete_imgs,
              white_jpg_paths, no_data_imgs, coarse_imgs, fallback_imgs):
        for key in [k for k in d if str(k).endswith(" near")]:
            d.pop(key, None)
    if failed:
        UI.lvprint(1, f"   NOTE: {len(failed)} texture(s) beyond the border of"
                      f" tile {FNAMES.short_latlon(tile.lat, tile.lon)} could"
                      " not be fetched: the colours along it may differ a"
                      " little from the next tile's.")
    return done


def _neighbour_images(tile, til_x_left, til_y_top, zoomlevel, provider_code):
    """{(dx, dy): the 8 neighbour textures' JPGs, small, or None where not on
    disk} for the colour field (#180). Step 3 converts once all its
    downloads are done (O4_Tile_Utils), so inside a tile every neighbour is
    there; for those past the tile's edge see _neighbour_path (#265) and
    fetch_near_textures (#285)."""
    provider = providers_dict.get(provider_code)
    out = {}
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if (dx, dy) == (0, 0):
                continue
            out[(dx, dy)] = None
            if provider is None:
                continue
            path = _neighbour_path(tile, til_x_left + 16 * dx,
                                   til_y_top + 16 * dy, zoomlevel, provider)
            if path is None:
                continue
            try:
                with Image.open(path) as im:
                    im.draft("RGB", (CF.STAT_PX * 2, CF.STAT_PX * 2))
                    out[(dx, dy)] = im.convert("RGB")
            except (OSError, ValueError):
                pass
    return out


def _colour_field(tile, big_image, til_x_left, til_y_top, zoomlevel,
                  provider_code=None):
    """big_image with the colour field applied (#180), or as it was when
    the setting is off or nothing could be compared (snow, ice).

    Worked out with the neighbour textures (their cached JPGs) and the
    reference around, so that textures meet without a step.

    Without the reference the conversion fails (OSError): a texture in its
    own colour among corrected ones is the patch this removes, and a DDS
    on disk is not converted again by a rerun of step 3, a failed one is.
    """
    if not colour_field:
        return big_image
    (top, _) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
    (bottom, _) = GEO.gtile_to_wgs84(til_x_left, til_y_top + 16, zoomlevel)
    if bottom >= NORTH_END[1]:
        return big_image
    share = [min(max((NORTH_END[1] - lat) / (NORTH_END[1] - NORTH_END[0]), 0),
                 1) for lat in (top, bottom)]
    ref3 = colour_reference3(tile, til_x_left, til_y_top, zoomlevel,
                             "colour_field")
    neighbours = _neighbour_images(tile, til_x_left, til_y_top, zoomlevel,
                                   provider_code)
    alpha = big_image.getchannel("A") if big_image.mode == "RGBA" else None
    out = CF.apply(big_image.convert("RGB"), ref3, neighbours, ice=True,
                   share=share)
    if out is None:
        return big_image
    if alpha is not None:
        out.putalpha(alpha)
    return out


def _imprint_mask(tile, big_image, mask_im, til_x_left, til_y_top,
                  zoomlevel, type):
    """big_image with mask_im as its alpha. For a DDS with XP12 water its
    colour under the water is first faded into X-Plane's own water colour
    away from the shore (#173): X-Plane draws that colour as the water's,
    and plain water triangles next to it take X-Plane's."""
    if type == "dds" and tile.water_tech == "XP12":
        # the fade from step 2.5's masks around the texture, so it goes
        # on across the texture's edge (#174)
        fade = XPW.shore_fade(tile, til_x_left, til_y_top, zoomlevel,
                              min(XPW.GRID, big_image.size[0]))
        ref3 = None
        (north, _) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
        if XPW.DEPTH.sea_depth_fade and colour_field and north < NORTH_END[1]:
            ref3 = colour_reference3(tile, til_x_left, til_y_top, zoomlevel,
                                     "sea_depth_fade")
        big_image = XPW.blend_water_colour(
            big_image.convert("RGB"), mask_im, tile.lat, tile.lon,
            til_x_left, til_y_top, zoomlevel, fade=fade, ref3=ref3,
            water3=(XPW._water3(tile, til_x_left, til_y_top, zoomlevel)
                    if XPW.big_lake(tile.lat, tile.lon, til_x_left, til_y_top,
                                    zoomlevel) else None))
    big_image.putalpha(mask_im.resize((4096, 4096), Image.Resampling.BICUBIC))
    return big_image


################################################################################
def convert_texture(
    tile, til_x_left, til_y_top, zoomlevel, provider_code, type="dds"
):
    if type == "dds":
        out_file_name = FNAMES.dds_file_name_from_attributes(
            til_x_left, til_y_top, zoomlevel, provider_code
        )
    elif type == "tif":
        out_file_name = FNAMES.geotiff_file_name_from_attributes(
            til_x_left, til_y_top, zoomlevel, provider_code
        )
        if os.path.exists(os.path.join(FNAMES.Geotiff_dir, out_file_name)):
            try:
                os.remove(os.path.join(FNAMES.Geotiff_dir, out_file_name))
            except OSError:
                pass
        tmp_tif_file_name = FNAMES.temp_path_for(os.path.join(
            FNAMES.resource_path("tmp"), out_file_name.replace("4326", "3857")))
    # A processed image is handed to the converter in tmp/. Its name is
    # unique to this process and thread (#219): neighbouring tiles of a
    # parallel batch convert the border textures of the same name at the
    # same time, and each wrote, read and deleted tmp/<texture>.png. TGA,
    # not PNG, for nvcompress (#220): the same DDS, byte for byte, without
    # PNG's deflate (1-1.5 s per 4096 px texture). DDSTool (macOS) and gdal
    # (GeoTIFF) keep PNG.
    tmp_ext = "tga" if type == "dds" and "dar" not in sys.platform else "png"
    tmp_image = FNAMES.temp_path_for(os.path.join(
        FNAMES.resource_path("tmp"),
        os.path.splitext(out_file_name)[0] + "." + tmp_ext))
    UI.vprint(
        1, "   Converting orthophoto(s) to build texture " + out_file_name + "."
    )
    erase_tmp_png = False
    erase_tmp_tif = False
    dxt5 = False
    masked_texture = False
    if tile.imprint_masks_to_dds and type == "dds":
        masked_texture = os.path.exists(
            os.path.join(
                tile.build_dir,
                "textures",
                FNAMES.mask_file(
                    til_x_left, til_y_top, zoomlevel, provider_code
                ),
            )
        )
        if masked_texture:
            mask_im = Image.open(
                os.path.join(
                    tile.build_dir,
                    "textures",
                    FNAMES.mask_file(
                        til_x_left, til_y_top, zoomlevel, provider_code
                    ),
                )
            ).convert("L")
    elif tile.imprint_masks_to_dds:  # type = 'tif'
        if int(zoomlevel) >= tile.mask_zl:
            factor = 2 ** (zoomlevel - tile.mask_zl)
            m_til_x = (int(til_x_left / factor) // 16) * 16
            m_til_y = (int(til_y_top / factor) // 16) * 16
            rx = int((til_x_left - factor * m_til_x) / 16)
            ry = int((til_y_top - factor * m_til_y) / 16)
            mask_file = os.path.join(
                FNAMES.mask_dir(tile.lat, tile.lon),
                FNAMES.legacy_mask(m_til_x, m_til_y),
            )
            if os.path.isfile(mask_file):
                big_img = Image.open(mask_file)
                x0 = int(rx * 4096 / factor)
                y0 = int(ry * 4096 / factor)
                mask_im = big_img.crop(
                    (x0, y0, x0 + 4096 // factor, y0 + 4096 // factor)
                )
                small_array = numpy.array(mask_im, dtype=numpy.uint8)
                if small_array.max() > 30:
                    masked_texture = True

    if provider_code in providers_dict:
        jpeg_file_name = FNAMES.jpeg_file_name_from_attributes(
            til_x_left, til_y_top, zoomlevel, provider_code
        )
        file_dir = FNAMES.jpeg_file_dir_from_attributes(
            tile.lat, tile.lon, zoomlevel, providers_dict[provider_code]
        )
    if (provider_code in local_combined_providers_dict) and (
        (provider_code not in providers_dict)
        or not os.path.exists(os.path.join(file_dir, jpeg_file_name))
    ):
        big_image = combine_textures(
            tile, til_x_left, til_y_top, zoomlevel, provider_code
        )
        big_image = _sea_seams(tile, big_image, til_x_left, til_y_top,
                               zoomlevel)
        big_image = _lake_seams(tile, big_image, til_x_left, til_y_top,
                                zoomlevel)
        big_image = _colour_field(tile, big_image, til_x_left, til_y_top,
                                  zoomlevel, provider_code)
        big_image = _lake_fade(tile, big_image, til_x_left, til_y_top,
                               zoomlevel)
        if masked_texture:
            UI.vprint(2, "      Applying alpha mask directly to orthophoto.")
            big_image = _imprint_mask(tile, big_image, mask_im, til_x_left,
                                      til_y_top, zoomlevel, type)
            if type == "dds":
                try:
                    os.remove(
                        os.path.join(
                            tile.build_dir,
                            "textures",
                            FNAMES.mask_file(
                                til_x_left, til_y_top, zoomlevel, provider_code
                            ),
                        )
                    )
                except OSError:
                    pass
            dxt5 = True
        file_to_convert = tmp_image
        erase_tmp_png = True
        big_image.save(file_to_convert)
        # If one wanted to distribute jpegs instead of dds, uncomment the
        # next line.
        # big_image.convert('RGB').save(os.path.join(tile.build_dir,
        #     'textures', out_file_name.replace('dds', 'jpg')), quality=70)
    # now if provider_code was not in local_combined_providers_dict but
    # color correction is required.
    elif (
        providers_dict[provider_code]["color_filters"] != "none"
    ) or masked_texture or colour_field or lake_fade or lake_seams or (
        sea_seams
    ) or (
        remove_watermarks and has_watermark(providers_dict[provider_code])
    ):
        big_image = Image.open(
            os.path.join(file_dir, jpeg_file_name), "r"
        ).convert("RGB")
        big_image = _remove_watermarks(tile, big_image,
                                       providers_dict[provider_code],
                                       jpeg_file_name)
        if providers_dict[provider_code]["color_filters"] != "none":
            big_image = color_transform(
                big_image, providers_dict[provider_code]["color_filters"]
            )
        big_image = _sea_seams(tile, big_image, til_x_left, til_y_top,
                               zoomlevel)
        big_image = _lake_seams(tile, big_image, til_x_left, til_y_top,
                                zoomlevel)
        big_image = _colour_field(tile, big_image, til_x_left, til_y_top,
                                  zoomlevel, provider_code)
        big_image = _lake_fade(tile, big_image, til_x_left, til_y_top,
                               zoomlevel)
        if masked_texture:
            UI.vprint(2, "      Applying alpha mask directly to orthophoto.")
            big_image = _imprint_mask(tile, big_image, mask_im, til_x_left,
                                      til_y_top, zoomlevel, type)
            if type == "dds":
                try:
                    os.remove(
                        os.path.join(
                            tile.build_dir,
                            "textures",
                            FNAMES.mask_file(
                                til_x_left, til_y_top, zoomlevel, provider_code
                            ),
                        )
                    )
                except OSError:
                    pass
            dxt5 = True
        file_to_convert = tmp_image
        erase_tmp_png = True
        big_image.save(file_to_convert)
    # finally if nothing needs to be done prior to the conversion
    else:
        file_to_convert = os.path.join(file_dir, jpeg_file_name)
    # eventually the dds conversion
    if type == "dds":
        # Written under a temporary name and moved into place after a
        # successful run (#49): a DDS cut off mid-write (Stop in a parallel
        # batch kills nvcompress, a crash) used to stay, and an existing
        # DDS is reused by every later run.
        dds_target = os.path.join(tile.build_dir, "textures", out_file_name)
        dds_tmp = FNAMES.temp_path_for(dds_target)
        if not dxt5:
            if "dar" in sys.platform:
                conv_cmd = [
                    dds_convert_cmd,
                    "--png2dxt1",
                    file_to_convert,
                    dds_tmp
                ]
            else:
                conv_cmd = [
                    dds_convert_cmd,
                    "-bc1",
                    "-fast",
                    file_to_convert,
                    dds_tmp
                ]
        else:
            if "dar" in sys.platform:
                conv_cmd = [
                    dds_convert_cmd,
                    "--png2dxt5",
                    file_to_convert,
                    dds_tmp
                ]
            else:
                conv_cmd = [
                    dds_convert_cmd,
                    "-bc3",
                    "-fast",
                    file_to_convert,
                    dds_tmp
                ]
    else:
        (latmax, lonmin) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
        (latmin, lonmax) = GEO.gtile_to_wgs84(
            til_x_left + 16, til_y_top + 16, zoomlevel
        )
        (xmin, ymin) = GEO.geo_to_webm(lonmin, latmin)
        (xmax, ymax) = GEO.geo_to_webm(lonmax, latmax)
        if latmax - latmin < 0.04:
            conv_cmd = [
                gdal_transl_cmd,
                "-of",
                "Gtiff",
                "-co",
                "COMPRESS=JPEG",
                "-a_ullr",
                str(lonmin),
                str(latmax),
                str(lonmax),
                str(latmin),
                "-a_srs",
                "epsg:4326",
                file_to_convert,
                os.path.join(FNAMES.Geotiff_dir, out_file_name),
            ]
        else:
            geotag_cmd = [
                gdal_transl_cmd,
                "-of",
                "Gtiff",
                "-co",
                "COMPRESS=JPEG",
                "-a_ullr",
                str(xmin),
                str(ymax),
                str(xmax),
                str(ymin),
                "-a_srs",
                "epsg:3857",
                file_to_convert,
                tmp_tif_file_name,
            ]
            erase_tmp_tif = True
            if subprocess.call(
                geotag_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                env=UI.subprocess_env()
            ):
                UI.lvprint(
                    1,
                    "ERROR: Could not geotag texture (gdal not present ?) ",
                    os.path.join(tile.build_dir, "textures", out_file_name),
                )
                try:
                    os.remove(tmp_image)
                except OSError:
                    pass
                return
            conv_cmd = [
                gdalwarp_cmd,
                "-of",
                "Gtiff",
                "-co",
                "COMPRESS=JPEG",
                "-s_srs",
                "epsg:3857",
                "-t_srs",
                "epsg:4326",
                "-ts",
                "4096",
                "4096",
                "-rb",
                tmp_tif_file_name,
                os.path.join(FNAMES.Geotiff_dir, out_file_name),
            ]
    tentative = 0
    converted = False
    while True:
        if not subprocess.call(
            conv_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
            env=UI.subprocess_env()
        ):
            converted = True
            break
        tentative += 1
        if tentative == 10:
            UI.lvprint(
                1,
                "ERROR: Could not convert texture",
                os.path.join(tile.build_dir, "textures", out_file_name),
                "(10 tries)",
            )
            # build_tile() checks this list before activating the DSF.
            failed_conversions.append(out_file_name)
            break
        UI.lvprint(
            1,
            "WARNING: Could not convert texture",
            os.path.join(tile.build_dir, "textures", out_file_name),
        )
        time.sleep(1)
    if type == "dds":
        try:
            if converted:
                os.replace(dds_tmp, dds_target)
            else:
                os.remove(dds_tmp)
        except FileNotFoundError:
            if converted:  # the converter said it worked, but wrote nothing
                UI.lvprint(1, "ERROR: Converter wrote no file for", dds_target)
                failed_conversions.append(out_file_name)
        except OSError as e:
            # Most likely the old DDS is open elsewhere; keeping it would
            # leave a texture that does not match this build.
            UI.lvprint(
                1, "ERROR: Could not move the new texture into place",
                dds_target, f"({e.strerror or e}).",
            )
            failed_conversions.append(out_file_name)
            try:
                os.remove(dds_tmp)
            except OSError:
                pass
    if erase_tmp_png:
        try:
            os.remove(tmp_image)
        except OSError:
            pass
    if erase_tmp_tif:
        try:
            os.remove(tmp_tif_file_name)
        except OSError:
            pass
    return


################################################################################

################################################################################
def geotag(input_file_name):
    suffix = input_file_name.split(".")[-1]
    out_file_name = input_file_name.replace(suffix, "tiff")
    items = input_file_name.split("_")
    til_y_top = int(items[0])
    til_x_left = int(items[1])
    zoomlevel = int(items[-1][-6:-4])
    (latmax, lonmin) = GEO.gtile_to_wgs84(til_x_left, til_y_top, zoomlevel)
    (latmin, lonmax) = GEO.gtile_to_wgs84(
        til_x_left + 16, til_y_top + 16, zoomlevel
    )
    conv_cmd = [
        gdal_transl_cmd,
        "-of",
        "Gtiff",
        "-co",
        "COMPRESS=JPEG",
        "-a_ullr",
        str(lonmin),
        str(latmax),
        str(lonmax),
        str(latmin),
        "-a_srs",
        "epsg:4326",
        input_file_name,
        out_file_name,
    ]
    tentative = 0
    while True:
        if not subprocess.call(conv_cmd, env=UI.subprocess_env()):
            break
        tentative += 1
        if tentative == 10:
            UI.lvprint(
                0, "ERROR: Could not convert texture", out_file_name,
                "(10 tries)",
            )
            break
        UI.vprint(1, "WARNING: Could not convert texture", out_file_name)
        time.sleep(1)


################################################################################
