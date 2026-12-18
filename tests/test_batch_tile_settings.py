"""#221: each tile of a batch starts from the batch's settings."""
import os

import O4_Config_Utils as CFG
import O4_File_Names as FNAMES
import O4_Tile_Utils as TILE
import O4_UI_Utils as UI


def _setup(tmp_path, monkeypatch, global_cfg="curvature_tol=2.0\n"):
    cfg = tmp_path / "Ortho4XP.cfg"
    if global_cfg is not None:
        cfg.write_text(global_cfg)
    monkeypatch.setattr(CFG, "global_cfg_file", str(cfg))
    monkeypatch.setattr(
        FNAMES, "build_dir",
        lambda lat, lon, custom: str(tmp_path / FNAMES.short_latlon(lat, lon)))
    monkeypatch.setattr(UI, "lvprint", lambda *a: None)
    seen = []

    def step1(tile):
        seen.append((FNAMES.short_latlon(tile.lat, tile.lon),
                     tile.default_website, tile.default_zl,
                     len(tile.zone_list), tile.curvature_tol))
        return 1

    monkeypatch.setattr(TILE.VMAP, "build_poly_file", step1)
    return seen


def _batch_template():
    # As the GUI or batch_run.py hand it over: the batch's provider and ZL.
    template = CFG.Tile(47, 10, "")
    (template.default_website, template.default_zl) = ("GO2", 17)
    template.zone_list = []
    return template


def test_tile_without_config_gets_the_batch_provider(tmp_path, monkeypatch):
    seen = _setup(tmp_path, monkeypatch)
    own = CFG.Tile(47, 10, "")
    os.makedirs(own.build_dir)
    (own.default_website, own.default_zl, own.curvature_tol) = ("BI", 15, 0.5)
    own.zone_list = [[[47.1, 10.1, 47.2, 10.1, 47.2, 10.2, 47.1, 10.1],
                      18, "FOA"]]
    assert own.write_to_config()
    template = _batch_template()
    # The sequential batch hands the same object to every tile.
    for lon in (10, 11):
        assert TILE._build_one_tile(template, 47, lon,
                                    1, 0, 0, 0, 0, 0) is None
    assert seen == [("+47+010", "BI", 15, 1, 0.5),
                    ("+47+011", "GO2", 17, 0, 2.0)]
    # The template is left as it was.
    assert (template.default_website, template.zone_list) == ("GO2", [])


def test_unreadable_configs_fail_the_tile(tmp_path, monkeypatch):
    seen = _setup(tmp_path, monkeypatch, global_cfg=None)
    failed = TILE._build_one_tile(_batch_template(), 47, 11,
                                  1, 0, 0, 0, 0, 0)
    assert failed == "tile setup"
    assert seen == []
