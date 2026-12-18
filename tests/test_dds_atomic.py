"""#49: a DDS is written under a temporary name and moved into place."""
import os
from pathlib import Path
import time
import types

import pytest
from PIL import Image

import O4_File_Names as FNAMES
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
import O4_UI_Utils as UI

ATTRS = (69952, 40576, 17, "TST")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    jpeg_dir = tmp_path / "imagery"
    jpeg_dir.mkdir()
    Image.new("RGB", (64, 64), "green").save(
        jpeg_dir / FNAMES.jpeg_file_name_from_attributes(*ATTRS)
    )
    (tmp_path / "tile" / "textures").mkdir(parents=True)
    monkeypatch.setitem(IMG.providers_dict, "TST",
                        {"code": "TST", "color_filters": "none"})
    monkeypatch.setattr(FNAMES, "jpeg_file_dir_from_attributes",
                        lambda *a: str(jpeg_dir))
    monkeypatch.setattr(IMG, "failed_conversions", [])
    monkeypatch.setattr(IMG.time, "sleep", lambda s: None)
    monkeypatch.setattr(UI, "lvprint", lambda *a: None)
    tile = types.SimpleNamespace(
        build_dir=str(tmp_path / "tile"), lat=55, lon=12,
        imprint_masks_to_dds=False, mask_zl=14,
    )
    target = os.path.join(tile.build_dir, "textures",
                          FNAMES.dds_file_name_from_attributes(*ATTRS))
    return tile, target


def _textures(tile):
    return sorted(os.listdir(os.path.join(tile.build_dir, "textures")))


def _fake_converter(monkeypatch, exit_code, content=b"DDS complete"):
    calls = []

    def call(cmd, **kwargs):
        calls.append(cmd)
        with open(cmd[-1], "wb") as f:
            f.write(content)
        return exit_code

    monkeypatch.setattr(IMG.subprocess, "call", call)
    return calls


def test_success_puts_the_dds_in_place(setup, monkeypatch):
    tile, target = setup
    calls = _fake_converter(monkeypatch, 0)
    IMG.convert_texture(tile, *ATTRS)
    assert calls[0][-1] != target  # written under another name
    assert Path(target).read_bytes() == b"DDS complete"
    assert _textures(tile) == [os.path.basename(target)]
    assert IMG.failed_conversions == []


def test_failed_converter_leaves_no_partial_dds(setup, monkeypatch):
    tile, target = setup
    _fake_converter(monkeypatch, 1, b"DDS cut off")
    IMG.convert_texture(tile, *ATTRS)
    assert _textures(tile) == []
    assert IMG.failed_conversions == [os.path.basename(target)]


def test_failed_converter_keeps_the_old_dds(setup, monkeypatch):
    tile, target = setup
    with open(target, "wb") as f:
        f.write(b"old DDS")
    _fake_converter(monkeypatch, 1, b"DDS cut off")
    IMG.convert_texture(tile, *ATTRS)
    assert Path(target).read_bytes() == b"old DDS"
    assert _textures(tile) == [os.path.basename(target)]


def test_converter_that_writes_nothing_counts_as_failed(setup, monkeypatch):
    tile, target = setup
    monkeypatch.setattr(IMG.subprocess, "call", lambda cmd, **kw: 0)
    IMG.convert_texture(tile, *ATTRS)
    assert not os.path.exists(target)
    assert IMG.failed_conversions == [os.path.basename(target)]


def test_stale_temp_files_are_removed_fresh_ones_kept(tmp_path):
    old = tmp_path / ".tmp123_456_a.dds"
    new = tmp_path / ".tmp123_789_b.dds"
    keep = tmp_path / "c.dds"
    for p in (old, new, keep):
        p.write_bytes(b"x")
    past = time.time() - 7200
    os.utime(old, (past, past))
    TILE._remove_stale_temp_files(str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == [".tmp123_789_b.dds", "c.dds"]


def test_stale_config_temps_in_the_program_folder(tmp_path):
    # An empty temp file of .last_gui_params.txt stayed after the GUI was
    # closed (2026-11-16, #111); only temp files of the named configs go.
    past = time.time() - 7200
    files = {".tmp1_2_.last_gui_params.txt": past,
             ".tmp1_3_Ortho4XP.cfg": past,
             ".tmp1_4_.last_batch_tiles.txt": time.time(),  # being written
             ".tmp1_5_other.txt": past,
             ".last_gui_params.txt": past}
    for (name, t) in files.items():
        (tmp_path / name).write_text("")
        os.utime(tmp_path / name, (t, t))
    FNAMES.remove_stale_temp_files(str(tmp_path),
                                   names=FNAMES.ROOT_TEXT_FILES)
    assert sorted(os.listdir(tmp_path)) == [
        ".last_gui_params.txt", ".tmp1_4_.last_batch_tiles.txt",
        ".tmp1_5_other.txt"]
    FNAMES.remove_stale_temp_files(str(tmp_path / "missing"))  # no error


def test_processed_image_has_a_name_of_its_own(setup, monkeypatch):
    # #219/#220: neighbouring tiles of a parallel batch convert border
    # textures of the same name; the processed image handed to nvcompress
    # was tmp/<texture>.png for all of them. Now one per process and
    # thread, TGA for nvcompress, and gone afterwards.
    import sys
    import threading
    tile, target = setup
    os.makedirs(FNAMES.resource_path("tmp"), exist_ok=True)
    monkeypatch.setitem(IMG.providers_dict, "TST",
                        {"code": "TST", "color_filters": "test"})
    monkeypatch.setattr(IMG, "color_transform", lambda im, f: im)
    seen = []

    def call(cmd, **kwargs):
        src = cmd[-2]
        seen.append((os.path.basename(src), Image.open(src).size))
        with open(cmd[-1], "wb") as f:
            f.write(b"DDS")
        return 0

    monkeypatch.setattr(IMG.subprocess, "call", call)
    IMG.convert_texture(tile, *ATTRS)
    worker = threading.Thread(target=IMG.convert_texture, args=(tile, *ATTRS))
    worker.start()
    worker.join()
    names = [name for (name, size) in seen]
    assert [size for (name, size) in seen] == [(64, 64), (64, 64)]
    assert len(set(names)) == 2
    for name in names:
        assert name.startswith(f".tmp{os.getpid()}_")
        assert name.endswith(".tga" if "dar" not in sys.platform else ".png")
    assert os.listdir(FNAMES.resource_path("tmp")) == []
    assert Path(target).read_bytes() == b"DDS"
