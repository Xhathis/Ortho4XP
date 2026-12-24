"""XP12 sea points have a flat normal (#282)."""
import array
import inspect

import O4_DSF_Utils as DSF


def test_a_shore_node_of_the_sea_is_flat():
    # the bank's slope is in the node's own normal
    node = array.array("H", (100, 200, 300, 45000, 21000))
    pools = DSF.PointPools([9])
    assert pools.add(0, *DSF.sea_point(node, 0.5, 0.25, 0.0, 1.0)) == (0, 0)
    assert list(pools.points[0]) == [100, 200, 300, 32768, 32768,
                                     32767, 16383, 0, 65535]


def test_build_dsf_writes_its_sea_with_it():
    source = inspect.getsource(DSF.build_dsf)
    assert "*sea_point(" in source
