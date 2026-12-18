"""The command-line tools in tools/: arguments, lists, empty cases."""
import importlib.util
import os

import pytest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))), "tools")


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_batch_run_reads_a_list(tmp_path):
    batch = _load("batch_run")
    lst = tmp_path / "list.txt"
    lst.write_text("﻿+55+012 # Copenhagen\n# a comment\n\n-08+072\n"
                   "  +64-052  Nuuk\nnot a tile\n", encoding="utf-8")
    assert batch.read_list(str(lst)) == [(55, 12), (-8, 72), (64, -52)]


def test_batch_run_arguments():
    batch = _load("batch_run")
    a = batch.parse(["l.txt"])
    assert (a.provider, a.zl, a.steps, a.override_cfg) == (
        "GO2", 16, list(batch.STEPS), False)
    a = batch.parse(["l.txt", "--steps", "dsf, ovl", "--zl", "17",
                     "--override-cfg"])
    assert (a.steps, a.zl, a.override_cfg) == (["dsf", "ovl"], 17, True)
    with pytest.raises(SystemExit):
        batch.parse(["l.txt", "--steps", "dsf,paint"])


def test_batch_run_empty_list(tmp_path, capsys):
    batch = _load("batch_run")
    lst = tmp_path / "list.txt"
    lst.write_text("# nothing\n", encoding="utf-8")
    assert batch.main([str(lst)]) == 1
    assert "no tiles" in capsys.readouterr().out


def test_tile_lint_usage_and_missing_dsf(tmp_path, capsys):
    lint = _load("tile_lint")
    assert lint.main([]) == 2
    assert lint.main(["--help"]) == 0
    capsys.readouterr()
    (tmp_path / "zOrtho4XP_+55+012").mkdir()
    assert lint.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "+55+012: FLAGGED no_dsf" in out and "1 tiles, 1 flagged" in out


def test_unused_textures_usage_and_unreadable_dsf(tmp_path, capsys):
    unused = _load("unused_textures")
    assert unused.main([]) == 2
    lst = tmp_path / "list.txt"
    lst.write_text("+55+012\n", encoding="utf-8")
    assert unused.main([str(tmp_path), str(lst)]) is None
    out = capsys.readouterr().out
    assert "0 unused files" in out and "skipped" in out


def test_refetch_plan_takes_old_textures_and_their_jpgs(tmp_path):
    refetch = _load("refetch_textures")
    tex = tmp_path / "Tiles" / "zOrtho4XP_+55+012" / "textures"
    tex.mkdir(parents=True)
    jpgs = tmp_path / "jpg"
    jpgs.mkdir()
    old, new = 1_700_000_000, 1_800_000_000
    for (name, when) in (("100_200_GO216.dds", old), ("100_216_GO216.dds",
                                                      new),
                         ("400_800_BI18.dds", old), ("water.dds", old)):
        p = tex / name
        p.write_bytes(b"x" * 10)
        os.utime(p, (when, when))
    for (name, when) in (("100_200_GO216.jpg", old),
                         ("400_800_BI18.jpg", new)):
        p = jpgs / name
        p.write_bytes(b"y" * 5)
        os.utime(p, (when, when))
    asked = []

    def jpg_dir_of(lat, lon, zl, code):
        asked.append((lat, lon, zl, code))
        return str(jpgs)

    todo = refetch.plan(str(tmp_path / "Tiles"), ["+55+012", "+56+012"],
                        1_750_000_000, jpg_dir_of)
    names = sorted((os.path.basename(p), j) for (p, j, _) in todo)
    # the new DDS, a JPG fetched again since and a non-texture DDS stay
    assert names == [("100_200_GO216.dds", False),
                     ("100_200_GO216.jpg", True),
                     ("400_800_BI18.dds", False)]
    assert sorted(asked) == [(55, 12, 16, "GO2"), (55, 12, 18, "BI")]


def test_refetch_plan_takes_older_jpgs_no_dds_uses(tmp_path):
    # a JPG cached for a texture the old mesh did not use would be
    # converted by the new one without the download-time settings
    refetch = _load("refetch_textures")
    tex = tmp_path / "Tiles" / "zOrtho4XP_+55+012" / "textures"
    tex.mkdir(parents=True)
    root = tmp_path / "jpg" / "+55+012"
    (root / "GO2_16").mkdir(parents=True)
    (root / "BI_18").mkdir()
    (root / "misc").mkdir()
    old, new = 1_700_000_000, 1_800_000_000
    files = {
        tex / "100_216_GO216.dds": new,
        root / "GO2_16" / "100_200_GO216.jpg": old,   # no DDS: goes
        root / "GO2_16" / "100_216_GO216.jpg": old,   # newer DDS: stays
        root / "GO2_16" / "100_232_GO216.jpg": new,   # newer: stays
        root / "GO2_16" / "ref_6_12_GO212.jpg": old,  # colour ref: stays
        root / "BI_18" / "400_800_GO216.jpg": old,    # not its folder's
        root / "misc" / "1_2_GO216.jpg": old,         # not a texture folder
    }
    for (p, when) in files.items():
        p.write_bytes(b"z" * 3)
        os.utime(p, (when, when))
    todo = refetch.plan(str(tmp_path / "Tiles"), ["+55+012"], 1_750_000_000,
                        lambda *a: str(root / "GO2_16"),
                        lambda lat, lon: [str(root), str(tmp_path / "none")])
    assert [(os.path.basename(p), j) for (p, j, _) in todo] == \
        [("100_200_GO216.jpg", True)]


def test_refetch_plan_lists_a_jpg_once(tmp_path):
    refetch = _load("refetch_textures")
    tex = tmp_path / "Tiles" / "zOrtho4XP_+55+012" / "textures"
    tex.mkdir(parents=True)
    jdir = tmp_path / "jpg" / "+55+012" / "GO2_16"
    jdir.mkdir(parents=True)
    old = 1_700_000_000
    for p in (tex / "100_200_GO216.dds", jdir / "100_200_GO216.jpg"):
        p.write_bytes(b"z")
        os.utime(p, (old, old))
    todo = refetch.plan(str(tmp_path / "Tiles"), ["+55+012"], 1_750_000_000,
                        lambda *a: str(jdir),
                        lambda lat, lon: [str(jdir.parent)])
    assert sorted(os.path.basename(p) for (p, _, _) in todo) == \
        ["100_200_GO216.dds", "100_200_GO216.jpg"]


def test_refetch_needs_a_valid_date():
    refetch = _load("refetch_textures")
    assert refetch.parse(["l.txt", "--before", "2026-12-16T12:00"]).cutoff > 0
    with pytest.raises(SystemExit):
        refetch.parse(["l.txt"])
    with pytest.raises(SystemExit):
        refetch.parse(["l.txt", "--before", "16.12.2026"])


@pytest.mark.parametrize("not_built, built, failed", [
    ([], 3, 0),
    ([("+55+012", "1 (vector data)")], 2, 1),
    ([("+02+000", "sea only")], 2, 0),
    ([("+02+000", "sea only"), ("+03+000", "1 (vector data)")], 1, 1),
])
def test_run_chunks_reads_the_batch_summary(
    monkeypatch, not_built, built, failed
):
    # run_chunks.ps1 finds the summary line with this pattern; an open-sea
    # tile adds a field to that line, which stopped every chunk run that
    # held one ("batch did not end normally").
    import re
    import O4_Tile_Utils as TILE
    import O4_UI_Utils as UI
    with open(os.path.join(TOOLS, "run_chunks.ps1")) as f:
        pattern = re.search(
            r"-Pattern '(Tiles built:[^']*)'", f.read()).group(1)
    lines = []
    monkeypatch.setattr(
        UI, "lvprint", lambda level, *a: lines.append(" ".join(map(str, a))))
    assert TILE.SEA_SKIPPED == "sea only"
    TILE._batch_summary(0, 3, not_built)
    found = [m for m in map(re.compile(pattern).search, lines) if m]
    assert len(found) == 1
    assert (int(found[0].group(1)), int(found[0].group(2))) == (
        built, failed)
