"""#165: the airport pickle (.apt) and the masks are written atomically.

Both were written in place, and a later run reads them: a cut .apt made
steps 2 and 3 go on without airports (step 3 then dropped the ZL18
airport covers with only a WARNING), a cut mask PNG broke step 3.
"""
import os
import pickle
from types import SimpleNamespace

import numpy
import pytest
from PIL import Image

import O4_Airport_Utils as APT
import O4_File_Names as FNAMES


def _write_text(text):
    def write(path):
        with open(path, "w") as f:
            f.write(text)
    return write


def test_write_atomic_replaces_the_file(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("old")
    FNAMES.write_atomic(str(target), _write_text("new"))
    assert target.read_text() == "new"
    assert os.listdir(tmp_path) == ["a.txt"]


def test_a_failed_write_keeps_the_old_file(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("old")

    def broken(path):
        with open(path, "w") as f:
            f.write("half")
        raise OSError("disk full")
    with pytest.raises(OSError):
        FNAMES.write_atomic(str(target), broken)
    assert target.read_text() == "old"
    assert os.listdir(tmp_path) == ["a.txt"]


def test_pil_saves_under_the_temp_name_by_extension(tmp_path):
    target = tmp_path / "mask.png"
    img = Image.fromarray(numpy.full((8, 8), 7, dtype=numpy.uint8))
    FNAMES.write_atomic(str(target), img.save)
    with Image.open(target) as im:
        assert im.format == "PNG" and im.getpixel((0, 0)) == 7


def test_apt_file_survives_an_interrupted_pickle(tmp_path, monkeypatch):
    tile = SimpleNamespace(build_dir=str(tmp_path), lat=55, lon=12)
    apt = FNAMES.apt_file(tile)
    with open(apt, "wb") as f:
        pickle.dump({"EKCH": "old"}, f)

    def cut(obj, f):
        f.write(b"\x80\x04cut")
        raise OSError("killed")
    monkeypatch.setattr(APT.pickle, "dump", cut)
    APT.update_airport_boundaries(tile, {})  # logs a WARNING, no raise
    with open(apt, "rb") as f:
        assert pickle.load(f) == {"EKCH": "old"}
    assert sorted(os.listdir(tmp_path)) == [os.path.basename(apt)]
