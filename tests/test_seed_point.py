"""Seeds of Triangle4XP's regional attributes lie well inside their polygon
(#229): a seed on its own outline can start on the outside and mark all the
land beyond it."""
from shapely import geometry

import O4_Vector_Utils as VECT

# A pond of +64-052 after the ArcticDEM shore snap (#177), in tile
# coordinates: its staircase outline has a horizontal edge exactly at the
# middle of its bounding box, where shapely's representative_point scans.
POND_EXTERIOR = [
    (0.5542226, 0.0281815), (0.5543942, 0.0280311), (0.5543942, 0.0279748),
    (0.5544801, 0.0279372), (0.5543942, 0.0277492), (0.5544801, 0.0277116),
    (0.5544157, 0.0276834), (0.554287, 0.0277398), (0.5541582, 0.027721),
    (0.5540509, 0.0276741), (0.554008, 0.0275989), (0.5540509, 0.0275801),
    (0.5540509, 0.0275425), (0.5539865, 0.0275143), (0.553772, 0.0276083),
    (0.5535789, 0.0276177), (0.5535359, 0.027768), (0.5534072, 0.0278244),
    (0.5534072, 0.027956), (0.5532141, 0.0280781), (0.5531282, 0.0280781),
    (0.553021, 0.0279748), (0.5528278, 0.0279278), (0.5526991, 0.0279654),
    (0.5526133, 0.0279466), (0.5524631, 0.0280123), (0.5524201, 0.0280875),
    (0.5523343, 0.0281251), (0.5523343, 0.0281627), (0.5523772, 0.0281815),
    (0.5523772, 0.028313), (0.5526562, 0.0284164), (0.5527849, 0.0284164),
    (0.5533428, 0.0286419), (0.5536003, 0.0286419), (0.5537076, 0.028595),
    (0.5537505, 0.0285386), (0.5538363, 0.028501), (0.5538363, 0.0284446),
    (0.5539651, 0.0283506), (0.5541368, 0.0282567), (0.5541368, 0.0282191),
    (0.5542226, 0.0281815),
]
POND_HOLE = [
    (0.5539436, 0.028021699999999997), (0.5540938, 0.0280499),
    (0.5540295, 0.028078100000000005), (0.5538363, 0.0280875),
    (0.5538363, 0.0280687), (0.5539436, 0.028021699999999997),
]


def _clearance(polygon, xy):
    p = geometry.Point(xy)
    return polygon.contains(p), polygon.boundary.distance(p)


def test_seed_of_the_nuuk_pond_is_inside_it():
    pond = geometry.Polygon(POND_EXTERIOR, [POND_HOLE])
    # the case itself: shapely's point is on the outline
    assert pond.boundary.distance(pond.representative_point()) == 0.0
    (inside, dist) = _clearance(pond, VECT.seed_point(pond))
    assert inside
    assert dist >= VECT.SEED_CLEARANCE


def test_seed_is_the_representative_point_when_it_is_inside():
    square = geometry.Polygon([(0, 0), (0.01, 0), (0.01, 0.01), (0, 0.01)])
    assert tuple(VECT.seed_point(square)) == square.representative_point().coords[0]


def test_seed_of_a_polygon_thinner_than_the_clearance_is_inside_it():
    # 1e-6 wide: no point is SEED_CLEARANCE (2e-6) from both sides
    strip = geometry.Polygon([(0, 0), (0.01, 0), (0.01, 1e-6), (0, 1e-6)])
    (inside, dist) = _clearance(strip, VECT.seed_point(strip))
    assert inside
    assert dist > 0.4e-6


def test_encoded_polygon_seed_is_off_its_outline():
    vm = VECT.Vector_Map()
    pond = geometry.Polygon(POND_EXTERIOR, [POND_HOLE])
    vm.encode_MultiPolygon({0: pond}, lambda way: way[:, 0] * 0, "WATER",
                           check=False, cut=False)
    (seed,) = vm.seeds["WATER"]
    (inside, dist) = _clearance(pond, seed)
    assert inside and dist >= VECT.SEED_CLEARANCE
