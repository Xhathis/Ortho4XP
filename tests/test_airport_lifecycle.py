"""#161: a lifecycle-prefixed aerodrome tag is no airport (upstream #289).

"abandoned:aeroway=airstrip" (a former strip, -09+114) was found as an
airport because any tag value "aerodrome"/"airstrip" counted. Airfields
tagged aeroway=aerodrome plus abandoned=yes stay airports: the strip is
there (WWII fields of the Pacific tiles).
"""
import pytest

import O4_Airport_Utils as APT
import O4_OSM_Utils as OSM


@pytest.mark.parametrize("tags, want", [
    ({"aeroway": "aerodrome"}, True),
    ({"aeroway": "airstrip"}, True),
    ({"aeroway": "aerodrome", "abandoned": "yes"}, True),
    ({"aeroway": "aerodrome", "disused": "yes"}, True),
    # the value under another key still counts, as before
    ({"type": "aerodrome", "name": "Rocky Mountain Metropolitan"}, True),
    ({"abandoned:aeroway": "airstrip", "aeroway": "runway"}, False),
    ({"disused:aeroway": "aerodrome"}, False),
    ({"was:aeroway": "aerodrome"}, False),
    ({"historic": "aerodrome"}, False),
    ({"proposed:aeroway": "aerodrome"}, False),
    ({"aeroway": "runway"}, False),
])
def test_is_aerodrome_tags(tags, want):
    assert APT.is_aerodrome_tags(tags) is want


def test_discover_skips_a_former_strip():
    layer = OSM.OSM_layer()
    layer.dicosmtags["w"] = {
        1: {"aeroway": "aerodrome", "icao": "WADD"},
        2: {"abandoned:aeroway": "airstrip", "aeroway": "runway",
            "name": "Bekas landasan pacu Lapangan Terbang Blambangan"},
        3: {"aeroway": "aerodrome", "abandoned": "yes", "name": "Old Field"},
    }
    layer.dicosmw = {1: [1, 2, 3, 1], 2: [4, 5, 9, 4], 3: [6, 7, 8, 6]}
    layer.dicosmn = {1: (114.1, -8.1), 2: (114.11, -8.1), 3: (114.1, -8.11),
                    4: (114.2, -8.2), 5: (114.21, -8.2), 9: (114.2, -8.21),
                    6: (114.3, -8.3), 7: (114.31, -8.3), 8: (114.3, -8.31)}
    airports = {}
    APT.discover_airport_names(layer, airports)
    names = set(airports)
    assert "WADD" in names
    assert not any("Blambangan" in str(k) for k in names)
    assert len(names) == 2  # WADD and the abandoned field
