"""#265: colour_field's neighbour textures past the tile's edge are looked
up in the folder of the tile they lie in too (only the tile's own folder
was searched, so a border texture was corrected with other neighbours in
each of the two tiles)."""
import os
import types

from PIL import Image

import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Imagery_Utils as IMG


def test_neighbour_texture_found_in_the_neighbour_tile(monkeypatch):
    prov = {"code": "T", "imagery_dir": "normal"}
    monkeypatch.setattr(IMG, "providers_dict", {"T": prov})
    zl = 16
    # the texture whose east neighbour lies in tile +55+013
    (x, y) = GEO.wgs84_to_orthogrid(55.5, 12.999, zl)
    while IMG.texture_tiles(x + 16, y, zl) != [(55, 13)]:
        x -= 16
    tile = types.SimpleNamespace(lat=55, lon=12)
    d = FNAMES.jpeg_file_dir_from_attributes(55, 13, zl, prov)
    os.makedirs(d, exist_ok=True)
    Image.new("RGB", (64, 64), (1, 2, 3)).save(
        os.path.join(d, FNAMES.jpeg_file_name_from_attributes(
            x + 16, y, zl, "T")))
    got = IMG._neighbour_images(tile, x, y, zl, "T")
    assert got[(1, 0)] is not None and max(abs(a - b) for (a, b) in zip(got[(1, 0)].getpixel((0, 0)), (1, 2, 3))) <= 2
    assert got[(-1, 0)] is None
