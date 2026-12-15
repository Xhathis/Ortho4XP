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
