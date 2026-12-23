"""GDAL's remote reads get time limits (#244)."""
import O4_Version as VERSION


def test_sets_every_option_without_overriding():
    env = {"GDAL_HTTP_TIMEOUT": "999"}
    VERSION.set_gdal_http_options(env)
    assert env["GDAL_HTTP_TIMEOUT"] == "999"  # the user's own value stays
    for key in VERSION.GDAL_HTTP_OPTIONS:
        assert key in env
    assert int(env["GDAL_HTTP_LOW_SPEED_TIME"]) > 0
    assert int(env["GDAL_HTTP_CONNECTTIMEOUT"]) > 0


def test_entry_point_sets_them_before_gdal():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "Ortho4XP.py"), encoding="utf-8") as f:
        text = f.read()
    call = text.index("VERSION.set_gdal_http_options()")
    assert call < text.index("import O4_Imagery_Utils")
