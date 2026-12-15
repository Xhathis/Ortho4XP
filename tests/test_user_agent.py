"""The data services are told who asks: Ortho4XP, its version, this fork."""
import O4_ArcticDEM as ARCTIC
import O4_DEM_Utils as DEM
import O4_Geofabrik as GEOFABRIK
import O4_OSM_Utils as OSM
from O4_Version import user_agent, version


def test_user_agent_names_the_fork():
    assert user_agent == (f"Ortho4XP/{version}"
                          " (https://github.com/Xhathis/Ortho4XP)")
    assert OSM.user_agent == user_agent


def test_geofabrik_session(monkeypatch):
    monkeypatch.setattr(OSM, "_prefer_ipv4_without_ipv6_route", lambda: None)
    assert GEOFABRIK._session().headers["User-Agent"] == user_agent


def test_dem_sessions(monkeypatch):
    assert ARCTIC._session().headers["User-Agent"] == user_agent
    seen = []

    class Answer:
        def __str__(self):
            return "<Response [200]>"

    class Session:
        def __init__(self):
            self.headers = {}

        def get(self, url, timeout):
            seen.append(self.headers.get("User-Agent"))
            return Answer()

    monkeypatch.setattr(DEM.requests, "Session", Session)
    DEM.http_request("https://example.invalid/x.zip", "test")
    assert seen == [user_agent]
