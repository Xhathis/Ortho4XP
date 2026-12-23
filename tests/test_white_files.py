"""A partly white texture is deleted where it was written, also for a
provider filing by code and a combined provider's DDS (#249)."""
import os
import types

import O4_Tile_Utils as TILE


def test_code_filed_jpg_and_combined_dds_are_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a, **k: None)
    build = tmp_path / "zOrtho4XP_+55+012"
    (build / "textures").mkdir(parents=True)
    dds = build / "textures" / "35248_17616_DFA16.dds"
    dds.write_bytes(b"dds")
    code_dir = tmp_path / "Orthophotos" / "DF" / "16"
    code_dir.mkdir(parents=True)
    jpg = code_dir / "35248_17616_DF16.jpg"
    jpg.write_bytes(b"jpg")
    keep = code_dir / "35264_17616_DF16.jpg"
    keep.write_bytes(b"jpg")
    tile = types.SimpleNamespace(lat=55, lon=12, build_dir=str(build))
    monkeypatch.setattr(TILE.FNAMES, "Imagery_dir",
                        str(tmp_path / "Orthophotos"))
    TILE._delete_white_files(tile, ["35248_17616_DF16.jpg"], [str(jpg)],
                             ["35248_17616_DFA16.dds"])
    assert not jpg.exists() and not dds.exists()
    assert keep.exists()


def test_old_call_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a, **k: None)
    monkeypatch.setattr(TILE.FNAMES, "Imagery_dir", str(tmp_path / "O"))
    tile = types.SimpleNamespace(lat=55, lon=12, build_dir=str(tmp_path))
    TILE._delete_white_files(tile, ["x.jpg"])
