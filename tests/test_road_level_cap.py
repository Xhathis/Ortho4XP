"""Road levelling cap max_levelled_segs.

#150: the roads the cap leaves out are counted and logged.
#168: the budget goes to the most important roads first. It used to go in
file order, so on +47+011 forest and farm tracks took 72 % of it, and 69 %
of the tilted tertiary roads and 84 % of the residential ones followed the
terrain.
"""
import numpy
from shapely import geometry

import O4_Vector_Map as VMAP


class FakeDem:
    """Altitude x * y * k: a road along y, shifted sideways (in x), changes
    altitude in proportion to its y, so each way has its own banking."""

    def __init__(self, k):
        self.k = k

    def alt_vec(self, way):
        way = numpy.asarray(way)
        return way[:, 0] * way[:, 1] * self.k


class FakeTile:
    def __init__(self, k=1e7, cap=10):
        self.lat, self.lon = 0, 0
        self.dem = FakeDem(k)
        self.lane_width = 4.0
        self.road_banking_limit = 0.5
        self.max_levelled_segs = cap


class FakeLayer:
    """An OSM_layer with the ways given as (tags, [(x, y), ...])."""

    def __init__(self, ways):
        self.dicosmfirst = {"w": [], "r": []}
        self.dicosmtags = {"w": {}}
        self.dicosmw = {}
        self.dicosmn = {}
        for i, (tags, pts) in enumerate(ways):
            wid = str(i)
            self.dicosmfirst["w"].append(wid)
            if tags:
                self.dicosmtags["w"][wid] = tags
            self.dicosmw[wid] = []
            for j, p in enumerate(pts):
                nid = f"{i}.{j}"
                self.dicosmn[nid] = p
                self.dicosmw[wid].append(nid)


NO_AIRPORT = numpy.zeros((1001, 1001), dtype=bool)


def _way(y, x=0.5, n=5):
    # n nodes northwards from y: its banking grows with y
    return [(x, y + 0.001 * j) for j in range(n)]


def _split(ways, cap=10, k=1e7, apt=NO_AIRPORT, exclude=frozenset()):
    f = VMAP.RoadBankingFilter(FakeTile(k=k, cap=cap), apt)
    (lev, rest) = f.split(FakeLayer(ways), set(exclude))
    return f, [tuple(numpy.round(g.coords[0], 3)) for g in lev.geoms], rest


# ---- the budget choice -----------------------------------------------------

def test_within_budget_takes_rank_then_tilt_then_file_order():
    # (rank, banking, nodes), in file order
    cands = [(8, 9.0, 4), (4, 1.0, 4), (4, 3.0, 4), (5, 2.0, 4)]
    # cap 8: the 3 m tertiary, then the 1 m one; the rest left out
    assert VMAP.within_budget(cands, 8) == [False, True, True, False]


def test_within_budget_overshoots_by_the_last_way_like_before():
    # A way is taken while the count is under the cap (#150's rule)
    assert VMAP.within_budget([(4, 1.0, 5), (4, 1.0, 5)], 6) == [True, True]
    assert VMAP.within_budget([(4, 1.0, 5), (4, 1.0, 5)], 5) == [True, False]


def test_within_budget_airport_roads_always_and_first():
    # rank -1: an airport road, taken past the cap, and counted first
    cands = [(4, 1.0, 4), (-1, 0.0, 4), (-1, 0.0, 4)]
    assert VMAP.within_budget(cands, 4) == [False, True, True]


def test_within_budget_under_the_cap_takes_everything():
    cands = [(8, 0.6, 3), (0, 0.7, 3), (6, 5.0, 3)]
    assert VMAP.within_budget(cands, 100) == [True, True, True]


def test_road_rank_order():
    r = [VMAP.road_rank(VMAP.road_class(t)) for t in (
        {"highway": "motorway"}, {"highway": "primary_link"},
        {"railway": "rail"}, {"highway": "tertiary"},
        {"highway": "residential"}, {"highway": "service"},
        {"highway": "track"}, {"highway": "path"}, {})]
    assert r == sorted(r)
    assert VMAP.road_rank("tertiary") < VMAP.road_rank("track")
    assert VMAP.road_rank("unclassified") == VMAP.road_rank("residential")


# ---- split, on a layer -----------------------------------------------------

def test_banked_road_is_levelled():
    (f, lev, rest) = _split([({"highway": "tertiary"}, _way(0.2))])
    assert lev == [(0.5, 0.2)]
    assert not f.left_out


def test_flat_road_is_not_levelled_nor_counted():
    (f, lev, rest) = _split([({"highway": "tertiary"}, _way(0.2))], k=0.0)
    assert lev == []
    assert len(rest.geoms) == 1
    assert not f.left_out


def test_cap_goes_to_tertiary_before_tracks():
    ways = [({"highway": "track"}, _way(0.1 * i + 0.1)) for i in range(4)]
    ways.append(({"highway": "tertiary"}, _way(0.15)))
    (f, lev, rest) = _split(ways, cap=10)
    # the tertiary first, then the most tilted track (highest y)
    assert lev == [(0.5, 0.4), (0.5, 0.15)]  # in file order
    assert dict(f.left_out) == {"track": 3}


def test_output_keeps_file_order_under_the_cap():
    ways = [({"highway": "track"}, _way(0.3)),
            ({"highway": "motorway"}, _way(0.1)),
            ({"highway": "service"}, _way(0.2))]
    (f, lev, rest) = _split(ways, cap=1000)
    assert lev == [(0.5, 0.3), (0.5, 0.1), (0.5, 0.2)]
    assert not f.left_out


def test_airport_road_levelled_past_the_cap():
    apt = NO_AIRPORT.copy()
    # way[0] = (0.5, 0.2): column 500, row 1000 - 200
    apt[800, 500] = True
    ways = [({"highway": "tertiary"}, _way(0.6)),
            ({"highway": "service"}, _way(0.2))]
    # flat: only the airport road is levelled
    (f, lev, rest) = _split(ways, cap=5, k=0.0, apt=apt)
    assert lev == [(0.5, 0.2)]
    # tilted: the airport road took the budget first
    (f, lev, rest) = _split(ways, cap=5, apt=apt)
    assert lev == [(0.5, 0.2)]
    assert dict(f.left_out) == {"tertiary": 1}


def test_bridges_and_tunnels_are_left_alone():
    ways = [({"highway": "tertiary", "bridge": "yes"}, _way(0.3)),
            ({"highway": "tertiary"}, _way(0.2))]
    (f, lev, rest) = _split(ways, exclude={"bridge", "tunnel"})
    assert lev == [(0.5, 0.2)]
    assert len(rest.geoms) == 0


def test_left_out_counts_add_up_over_both_layers():
    # Each layer has its own budget, as before; the counts add up
    f = VMAP.RoadBankingFilter(FakeTile(cap=5), NO_AIRPORT)
    two = [({"highway": "track"}, _way(0.2)),
           ({"highway": "track"}, _way(0.3))]
    f.split(FakeLayer(two), set())
    f.split(FakeLayer(two), set())
    assert dict(f.left_out) == {"track": 2}
    assert f.skipped == 2


def test_split_of_an_empty_layer():
    f = VMAP.RoadBankingFilter(FakeTile(), NO_AIRPORT)
    out = f.split(FakeLayer([]), set())
    assert all(isinstance(g, geometry.MultiLineString) and g.is_empty
               for g in out)
