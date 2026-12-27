from math import ceil, sqrt, atan2
import numpy
from shapely import geometry, affinity
from shapely import ops
from shapely.errors import ShapelyError
from rtree import index
import O4_UI_Utils as UI
import O4_Geo_Utils as GEO

# Some functions further down rely not only on a vector structure but also on a
# metric (distances of course but more importantly angles and normals).
# Since our base coordinates x,y will eventually be lon/lat (shifted into
# the interval [0,1] for maximal floating point precision), we need to introduce
# a metric for that purpose. We assume the base coordinates are orthogonal and
# simple potentially have different scales.
scalx = 1
scaly = 1
# These parameters are meant to be updated at runtime by the program, typically
# with scaly=1 and scalx=cos(lat*pi/180).


# The first class we introduce is a vector map: this is simply a set of nodes
# and edges with an insert_edge function that will compute and resolve all edge
# intersections in order to maintain the property that any two edges of the
# vector map either don't intersect or have exactly one point of intersection
# being a common end-point of both.
# Edges in a vector map have attributes, the goal of which being to determine
# bounding regions with these attributes. Indeed the topology problem we will
# eventually have to face is to pass a vector based geographical information
# (mostly OSM way tags) into a region based information (mesh triangles).
# This is achieved by droping seeds with given attributes on appropriate
# locations and letting them plague the mesh triangles untill they are blocked
# by edges of that same attribute (side note :attributes are actally powers of
# two and the blocking uses bitwise arthmetic, this allows to have regions with
# multiple attributes with no risk of leaking during the plague algorithm in
# Triangle4XP).

# Large collections of edges for insertion can be sent in the form of
# MultiLineStrings or MultiPolygons as defined in the SHAPELY Python module by
# Sean Gillies.

################################################################################
# Margins of surely_not_encroached, relative to the segments' size: far
# above the error are_encroached can make, so a pair it answers is one
# are_encroached returns False for too (the mesh stays the same).
APART_MARGIN = 1e-3
FOLD_MARGIN = 1e-4
# A vertex this close (tile degrees, ~2 cm) to the inside of another
# segment is put on it (#154). OSM stores 1e-7 degree: two boundaries
# mapped apart (a lake along the coast, two water areas side by side)
# came within 0.01-0.03 mm of each other, and Triangle4XP refined the
# sliver between them into ~500,000 points in a few metres (+39-108,
# +43-066), which then overflowed a DSF point pool (#153).
SNAP_TOL = 2e-7


def near_inside(p, a, b, tol=SNAP_TOL):
    """The position t (0 < t < 1) along segment a-b of point p when p lies
    within tol of it and more than tol from both ends; None otherwise."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    abx, aby = bx - ax, by - ay
    len2 = abx * abx + aby * aby
    if len2 <= 4 * tol * tol:
        return None
    t = ((px - ax) * abx + (py - ay) * aby) / len2
    if t <= 0 or t >= 1:
        return None
    # distance to the line, then to both ends
    if abs(abx * (py - ay) - aby * (px - ax)) > tol * sqrt(len2):
        return None
    if (px - ax) ** 2 + (py - ay) ** 2 <= tol * tol or \
            (px - bx) ** 2 + (py - by) ** 2 <= tol * tol:
        return None
    return t


def surely_not_encroached(a, b, c, d):
    """True only when are_encroached(a, b, c, d) is False, for segments
    with overlapping bounding boxes (what insert_edge passes); False means
    "ask are_encroached". Plain floats: about 20 times faster than the
    numpy arrays and linalg calls of are_encroached.

    Shared end point (the way's previous edge): are_encroached is False
    unless the segments fold back onto each other (cos of their angle
    within 1e-4 of the fold); this test keeps FOLD_MARGIN = 1e-4 off its
    0.9999 threshold.

    Otherwise True when c-d lies wholly on one side of the line through
    a-b, or a-b wholly on one side of the line through c-d, each end at
    least APART_MARGIN * (|ab| + |cd|) from that line. Not parallel (sin
    of the angle > 1e-8, are_encroached's own test): the crossing point of
    the two lines lies off the segment by at least that much, and the 2x2
    solve errs by less than 4.4e-8 * (|ab| + |cd|) there, since the points
    are within |ab| + |cd| of each other. Parallel: its colinear test needs
    |ab x ac| <= 1e-8 |ab| |ac|, here it is near 1e-3 |ab| (|ab| + |cd|),
    which is at least 1e-3 |ab| |ac|.
    """
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = a, b, c, d
    abx, aby = bx - ax, by - ay
    cdx, cdy = dx - cx, dy - cy
    len_ab = sqrt(abx * abx + aby * aby)
    len_cd = sqrt(cdx * cdx + cdy * cdy)
    # ab . dc, with dc = c - d as in are_encroached
    dot = -(abx * cdx + aby * cdy)
    pnorm = len_ab * len_cd
    if (a == d or b == c) and dot < (0.9999 - FOLD_MARGIN) * pnorm:
        return True
    if (a == c or b == d) and dot > -(0.9999 - FOLD_MARGIN) * pnorm:
        return True
    span = APART_MARGIN * (len_ab + len_cd)
    # c and d against the line through a and b
    o1 = abx * (cy - ay) - aby * (cx - ax)
    o2 = abx * (dy - ay) - aby * (dx - ax)
    limit = span * len_ab
    if (o1 > limit and o2 > limit) or (o1 < -limit and o2 < -limit):
        return True
    # a and b against the line through c and d
    p1 = cdx * (ay - cy) - cdy * (ax - cx)
    p2 = cdx * (by - cy) - cdy * (bx - cx)
    limit = span * len_cd
    return (p1 > limit and p2 > limit) or (p1 < -limit and p2 < -limit)


################################################################################
class Vector_Map:

    dico_attributes = {
        "DUMMY": 0,
        "WATER": 1,
        "SEA": 2,
        "SEA_EQUIV": 4,
        "INTERP_ALT": 8,
        "RUNWAY": 16,
        "TAXIWAY": 32,
        "APRON": 64,
        "HANGAR": 128,
    }

    def __init__(self):
        self.dico_nodes = {}
        # keys are tuples of 2 floats (in our case (lon-base_lon), lat-base_lat)
        # and values are ints (ids)
        self.dico_edges = {}
        # keys are tuples of 2 ints (end-points ids) and values are ints (ids).
        # An egde id is needed for the index (bbox)
        self.nodes_dico = {}
        # inverse of dico_nodes : ids to 2-uples (coordinates)
        self.edges_dico = {}
        # inverse of dico_edges : ids to 2-uples (end-points ids)
        self.ebbox = index.Index()
        self.data_nodes = {}
        # keys are ints (ids) and values are floats (vector altitude)
        # could easily be upgraded to arrays if necessary
        self.data_edges = {}
        # keys are ints (ids) and values are ints (attribute)
        self.next_node_id = 1
        self.next_edge_id = 1
        self.holes = []
        self.seeds = {}
        # node ids by SNAP_TOL cell, to find a node within SNAP_TOL (#155)
        self.node_grid = {}

    @staticmethod
    def _onto_border(v):
        """A tile coordinate within SNAP_TOL of the tile edge (0 or 1) is
        put on it (#155): the border's own nodes (gluing network, inserted
        last) then find it, and a border node never moves inwards."""
        if abs(v) <= SNAP_TOL:
            return 0.0
        if abs(v - 1) <= SNAP_TOL:
            return 1.0
        return v

    def _near_node(self, x, y):
        """The id of an existing node within SNAP_TOL of (x, y), the
        closest one, or None. A node on the tile edge is only matched by a
        node on that same edge line, so the border stays where it is."""
        (cx, cy) = (int(x // SNAP_TOL), int(y // SNAP_TOL))
        best = None
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for node_id in self.node_grid.get((i, j), ()):
                    (px, py) = self.nodes_dico[node_id]
                    d2 = (px - x) ** 2 + (py - y) ** 2
                    if d2 > SNAP_TOL * SNAP_TOL:
                        continue
                    if ((x in (0.0, 1.0) and px != x)
                            or (y in (0.0, 1.0) and py != y)):
                        continue
                    if best is None or d2 < best[0]:
                        best = (d2, node_id)
        return best[1] if best else None

    def _grid_add(self, node_id, x, y):
        self.node_grid.setdefault(
            (int(x // SNAP_TOL), int(y // SNAP_TOL)), []).append(node_id)

    def insert_node(self, x, y, z):
        # Two OSM nodes one unit (1e-7 degree) apart, e.g. a lake way and a
        # water multipolygon each with its own node on the same shore, made
        # a sliver with an almost zero angle between the boundaries leaving
        # them; Triangle4XP filled it with 265,000 points in 90 x 45 m
        # (+60+006, #155). A node within SNAP_TOL of an existing one is
        # that node (which keeps its coordinates and altitude).
        (x, y) = (self._onto_border(x), self._onto_border(y))
        if (x, y) in self.dico_nodes:
            return self.dico_nodes[(x, y)]
        node_id = self._near_node(x, y)
        if node_id is not None:
            return node_id
        node_id = self.next_node_id
        self.dico_nodes[(x, y)] = node_id
        self.nodes_dico[node_id] = (x, y)
        self.data_nodes[node_id] = z
        self._grid_add(node_id, x, y)
        self.next_node_id += 1
        return node_id

    def update_edge(self, nodeid0, nodeid1, marker):
        if nodeid0 == nodeid1:
            return 1
        if (nodeid0, nodeid1) in self.dico_edges:
            edge_id = self.dico_edges[(nodeid0, nodeid1)]
            self.data_edges[edge_id] = (
                self.data_edges[edge_id] | marker
            )  # bitwise add new marker if necessary
            return 1
        if (nodeid1, nodeid0) in self.dico_edges:
            edge_id = self.dico_edges[(nodeid1, nodeid0)]
            self.data_edges[edge_id] = (
                self.data_edges[edge_id] | marker
            )  # bitwise add new marker if necessary
            return 1
        return 0

    def create_edge(self, nodeid0, nodeid1, marker):
        if self.update_edge(nodeid0, nodeid1, marker):
            return
        edge_id = self.next_edge_id
        self.next_edge_id += 1
        self.dico_edges[(nodeid0, nodeid1)] = edge_id
        self.edges_dico[edge_id] = (nodeid0, nodeid1)
        self.data_edges[edge_id] = marker
        self.ebbox.insert(edge_id, self.bbox_from_node_ids(nodeid0, nodeid1))
        return

    def insert_edge(self, id0, id1, marker, check=True):
        if not check:
            self.create_edge(id0, id1, marker)
            return
        if self.update_edge(id0, id1, marker):
            return
        weight_list = []

        # affine coordinates of points in between pts id0 and id1 that belong
        # to existing edges
        id_list = []  # ids of these points
        # Ids only: fetching each hit's object costs more than the query.
        # An edge's bbox is the one create_edge stored (its nodes never
        # move), so it is computed again where the edge is deleted.
        (xmin, ymin, xmax, ymax) = self.bbox_from_node_ids(id0, id1)
        task = self.ebbox.intersection(
            (xmin - SNAP_TOL, ymin - SNAP_TOL, xmax + SNAP_TOL, ymax + SNAP_TOL),
            objects=False
        )  # which other edges to search for instersection (or near, #154)
        for edge_id in task:
            (id2, id3) = self.edges_dico[edge_id]
            c_marker = self.data_edges[edge_id]
            if self._join_near(id0, id1, edge_id, weight_list, id_list):
                continue
            # Most edges the bbox index returns are the way's previous edge
            # or far from crossing this one: a plain-float test answers
            # them before the numpy checks.
            if surely_not_encroached(
                self.nodes_dico[id0], self.nodes_dico[id1],
                self.nodes_dico[id2], self.nodes_dico[id3],
            ):
                continue
            # check for encroachment, slightly different than intersection, see
            # the details below in the function definition
            coeffs = self.are_encroached(
                numpy.array(self.nodes_dico[id0], dtype = float),
                numpy.array(self.nodes_dico[id1], dtype = float),
                numpy.array(self.nodes_dico[id2], dtype = float),
                numpy.array(self.nodes_dico[id3], dtype = float),
            )
            # coeffs=[]
            if not coeffs:
                continue
            if len(coeffs) == 2:  # transverse encroachment
                (alpha, beta) = coeffs
                if beta not in (0, 1):
                    c_x = (1 - alpha) * self.nodes_dico[id0][
                        0
                    ] + alpha * self.nodes_dico[id1][0]
                    c_y = (1 - alpha) * self.nodes_dico[id0][
                        1
                    ] + alpha * self.nodes_dico[id1][1]
                    # ! important to rely on the old id2 id3 for the z value !
                    c_z = (1 - beta) * self.data_nodes[
                        id2
                    ] + beta * self.data_nodes[id3]
                    c_id = self.insert_node(c_x, c_y, c_z)
                    # destroy old edge
                    del self.dico_edges[(id2, id3)]
                    del self.edges_dico[edge_id]
                    del self.data_edges[edge_id]
                    self.ebbox.delete(
                        edge_id, self.bbox_from_node_ids(id2, id3))
                    # and create two new ones
                    self.create_edge(id2, c_id, c_marker)
                    self.create_edge(c_id, id3, c_marker)
                elif beta == 0:  # the intersection is an existing node (id2)
                    c_id = id2
                else:  # the intersection is an existing node (id3)
                    c_id = id3
                weight_list.append(alpha)
                id_list.append(c_id)
            else:  # parallel encroachment
                (alpha0, alpha1, beta0, beta1) = coeffs
                ordered_data = sorted(
                    zip((beta0, beta1, 0, 1), (id0, id1, id2, id3))
                )
                for i in range(1, 3):
                    if ordered_data[i][0] > 0 and ordered_data[i][0] < 1:
                        # destroy old edge
                        del self.dico_edges[(id2, id3)]
                        del self.edges_dico[edge_id]
                        del self.data_edges[edge_id]
                        self.ebbox.delete(
                            edge_id, self.bbox_from_node_ids(id2, id3))
                        # create new ones as needed
                        self.create_edge(
                            ordered_data[i - 1][1], ordered_data[i][1], c_marker
                        )
                        self.create_edge(
                            ordered_data[i][1], ordered_data[i + 1][1], c_marker
                        )
                        if ordered_data[i + 1][0] < 1:
                            self.create_edge(
                                ordered_data[i + 1][1],
                                ordered_data[i + 2][1],
                                c_marker,
                            )
                        break
                if alpha0 > 0 and alpha0 < 1:
                    weight_list.append(alpha0)
                    id_list.append(id2)
                if alpha1 > 0 and alpha1 < 1:
                    weight_list.append(alpha1)
                    id_list.append(id3)
        if (
            not weight_list
        ):  # nothing inside and we have already checked for update -> create
            self.create_edge(id0, id1, marker)
            return
        if 0 not in weight_list:
            weight_list.append(0)
            id_list.append(id0)
        if 1 not in weight_list:
            weight_list.append(1)
            id_list.append(id1)
        id_list = list(zip(*(sorted(zip(weight_list, id_list)))))[1]
        for i in range(0, len(id_list) - 1):
            if (id_list[i], id_list[i + 1]) in self.dico_edges:
                edge_id = self.dico_edges[(id_list[i], id_list[i + 1])]
                self.data_edges[edge_id] = self.data_edges[edge_id] | marker
            elif (id_list[i + 1], id_list[i]) in self.dico_edges:
                edge_id = self.dico_edges[(id_list[i + 1], id_list[i])]
                self.data_edges[edge_id] = self.data_edges[edge_id] | marker
            else:
                self.create_edge(id_list[i], id_list[i + 1], marker)

    def _join_near(self, id0, id1, edge_id, weight_list, id_list):
        """#154: an end of the new edge id0-id1 within SNAP_TOL of the
        inside of the existing edge splits that edge there; an end of the
        existing edge within SNAP_TOL of the inside of the new edge is a
        point the new edge goes through (weight_list, id_list, as for a
        crossing). True when either happened: the pair is then done."""
        (id2, id3) = self.edges_dico[edge_id]
        (p0, p1) = (self.nodes_dico[id0], self.nodes_dico[id1])
        (p2, p3) = (self.nodes_dico[id2], self.nodes_dico[id3])
        splits = []
        for (v, p) in ((id0, p0), (id1, p1)):
            if v not in (id2, id3):
                t = near_inside(p, p2, p3)
                if t is not None:
                    splits.append((t, v))
        through = []
        for (w, p) in ((id2, p2), (id3, p3)):
            if w not in (id0, id1):
                t = near_inside(p, p0, p1)
                if t is not None:
                    through.append((t, w))
        if not splits and not through:
            return False
        if splits:
            c_marker = self.data_edges[edge_id]
            del self.dico_edges[(id2, id3)]
            del self.edges_dico[edge_id]
            del self.data_edges[edge_id]
            self.ebbox.delete(edge_id, self.bbox_from_node_ids(id2, id3))
            chain = [id2] + [v for (_, v) in sorted(splits)] + [id3]
            for (a, b) in zip(chain, chain[1:]):
                self.create_edge(a, b, c_marker)
        for (t, w) in through:
            weight_list.append(t)
            id_list.append(w)
        return True

    def insert_way(self, way, marker, check=True):
        if isinstance(marker, str):
            marker = self.dico_attributes[marker]
        node0_id = self.insert_node(*way[0])
        for node_array in way[1:]:
            node1_id = self.insert_node(*node_array)
            self.insert_edge(node0_id, node1_id, marker, check)
            node0_id = node1_id

    def bbox_from_node_ids(self, id0, id1):
        # takes the ids of two nodes
        # returns a 4-uple of the form (xmin,ymin,xmax,ymax) taken from the
        # nodes coords
        (xmin, xmax, ymin, ymax) = (
            self.nodes_dico[id0][0] <= self.nodes_dico[id1][0]
            and (self.nodes_dico[id0][0], self.nodes_dico[id1][0])
            or (self.nodes_dico[id1][0], self.nodes_dico[id0][0])
        ) + (
            self.nodes_dico[id0][1] <= self.nodes_dico[id1][1]
            and (self.nodes_dico[id0][1], self.nodes_dico[id1][1])
            or (self.nodes_dico[id1][1], self.nodes_dico[id0][1])
        )
        return (xmin, ymin, xmax, ymax)

    def are_encroached(self, a, b, c, d):
        # A crucial one !
        # returns False if the only mutual points of the closed segments a->b
        #    and c->d are in {a,b,c,d}
        # returns [alpha,beta] where (1-alpha)*a * alpha*b =
        #    (1-beta)*c+beta*d otherwise and if the segments otherwise cut each
        #    other transversally (possibly only in one point)
        # returns [alpha0,alpha1,beta0,beta1] where
        #    alpha0*(a-b)=(a-c), alpha1*(a-b)=(a-d),
        #    beta0*(c-d)=(c-a), beta1*(c-d)=(c-b)
        #    otherwise and if the segments are colinear.
        # In the last case we hence have :
        #    c=(1-alpha0)*a+alpha0*b, d=(1-alpha1)*a+alpha1*b,
        #    a=(1-beta0)*c+beta0*d, b=(1-beta1)*c+beta1*d
        # First a speed check when a==d (should happen for any new edge within
        # insert_way) or when (b==c) (should happen once at closing within
        # insert_way)
        ab = b - a
        dc = c - d
        pnorm = numpy.linalg.norm(ab) * numpy.linalg.norm(dc)
        ac = c - a
        ab_dot_dc = numpy.dot(ab, dc)
        if ((a == d).all() or (b == c).all()) and ab_dot_dc < 0.9999 * pnorm:
            return False
        if ((a == c).all() or (b == d).all()) and ab_dot_dc > -0.9999 * pnorm:
            return False
        eps = 1e-8
        oneminuseps = 1.0 - eps
        A = numpy.column_stack((ab, dc))
        if abs(numpy.linalg.det(A)) > eps * pnorm:
            # ad and bc are not considered parallel
            [alpha, beta] = numpy.linalg.solve(A, ac)
            return (
                (alpha >= 0 and alpha <= 1)
                and (beta >= 0 and beta <= 1)
                and (
                    (alpha > eps and alpha < oneminuseps)
                    or (beta > eps and beta < oneminuseps)
                )
                and (alpha, beta)
            )
        elif abs(ab[0] * ac[1] - ab[1] * ac[0]) > eps * numpy.linalg.norm(ab) * numpy.linalg.norm(ac):
            # ad and bc are parallel but not colinear
            return False
        else:
            # ad and bc are parallel and colinear
            g_idx = numpy.argmax(abs(ab))
            d_idx = numpy.argmax(abs(dc))
            alpha0, alpha1 = ac[g_idx] / ab[g_idx], (d - a)[g_idx] / ab[g_idx]
            beta0, beta1 = ac[d_idx] / dc[d_idx], (c - b)[d_idx] / dc[d_idx]
            return (
                (alpha0 > eps or alpha1 > eps)
                and (alpha0 < oneminuseps or alpha1 < oneminuseps)
                and (alpha0, alpha1, beta0, beta1)
            )
    
    def encode_MultiPolygon(
        self,
        multipol,
        pol_to_alt,
        marker,
        area_limit=1e-10,
        check=True,
        simplify=False,
        refine=False,
        cut=True,
        whole_area=False,
    ):
        """whole_area: the area test is on the polygon before it is cut to
        the tile (#263). A lake reaching a little into the neighbour tile
        was kept by the tile holding most of it and dropped by the other,
        whose part alone was below the limit: water at the lake's level on
        one side of the border, land at the bank's height on the other
        (review 2026-12-23 steps 2/2.5, M1)."""
        UI.progress_bar(1, 0)
        if isinstance(multipol, dict):
            iterloop = multipol.values()
            todo = len(multipol)
        else:
            iterloop = list(ensure_MultiPolygon(multipol).geoms)
            todo = len(iterloop)
        step = int(todo / 100) + 1
        done = 0
        for pol in iterloop:
            limit = area_limit
            if whole_area and cut:
                if pol.area <= area_limit:
                    continue
                limit = 1e-10  # its pieces in the tile all stay
            if cut:
                pol = cut_to_tile(pol)
            if simplify:
                pol = pol.simplify(simplify)
            for polygon in ensure_MultiPolygon(pol).geoms:
                if polygon.area <= limit:
                    continue
                try:
                    polygon = geometry.polygon.orient(
                        polygon
                    )  # important for certain pol_to_alt instances
                except (ShapelyError, ValueError):
                    continue
                way = numpy.array(polygon.exterior.coords)
                if refine:
                    way = refine_way(way, refine)
                alti_way = pol_to_alt(way).reshape((len(way), 1))
                self.insert_way(numpy.hstack([way, alti_way]), marker, check)
                for linestring in polygon.interiors:
                    if linestring.is_empty:
                        continue
                    way = numpy.array(linestring.coords)
                    if refine:
                        way = refine_way(way, refine)
                    alti_way = pol_to_alt(way).reshape((len(way), 1))
                    self.insert_way(
                        numpy.hstack([way, alti_way]), marker, check
                    )
                try:
                    self.seeds.setdefault(marker, []).append(
                        seed_point(polygon)
                    )
                except Exception:
                    UI.lvprint(
                        2,
                        "Topologal inconsistency trying to tag a polygon ",
                        "with node ",
                        list(polygon.exterior.coords)[0],
                    )
            done += 1
            if done % step == 0:
                UI.progress_bar(1, int(100 * done / todo))
                if UI.red_flag:
                    return 0
        return 1

    def encode_MultiLineString(
        self,
        multilinestring,
        line_to_alt,
        marker,
        check=True,
        refine=False,
        skip_cut=False,
    ):
        UI.progress_bar(1, 0)
        multilinestring = ensure_MultiLineString(multilinestring)
        todo = len(multilinestring.geoms)
        step = int(todo / 100) + 1
        done = 0
        for line in multilinestring.geoms:
            if not skip_cut:
                line = cut_to_tile(line)
            for linestring in ensure_MultiLineString(line).geoms:
                if linestring.is_empty:
                    continue
                way = numpy.array(linestring.coords)
                if refine:
                    way = refine_way(way, refine)
                alti_way = line_to_alt(way).reshape((len(way), 1))
                self.insert_way(numpy.hstack([way, alti_way]), marker, check)
            done += 1
            if done % step == 0:
                UI.progress_bar(1, int(100 * done / todo))
                if UI.red_flag:
                    return 0
        return 1

    def snap_to_grid(self, digits):
        next_node_id = 1
        next_edge_id = 1
        dico_nodes_new = {}
        dico_edges_new = {}
        nodes_dico_new = {}
        edges_dico_new = {}
        data_nodes_new = {}
        data_edges_new = {}
        dico_old_to_new = {}
        for key in self.dico_nodes:
            key_new = (round(key[0], digits), round(key[1], digits))
            if key_new in dico_nodes_new:
                idx_new = dico_nodes_new[key_new]
            else:
                idx_new = next_node_id
                dico_nodes_new[key_new] = idx_new
                next_node_id += 1
                nodes_dico_new[idx_new] = key_new
                data_nodes_new[idx_new] = self.data_nodes[self.dico_nodes[key]]
            dico_old_to_new[self.dico_nodes[key]] = idx_new
        for (id0, id1) in self.dico_edges:
            (id0n, id1n) = (dico_old_to_new[id0], dico_old_to_new[id1])
            if id0n == id1n:
                continue
            if (id0n, id1n) in dico_edges_new:
                eid = dico_edges_new[(id0n, id1n)]
                data_edges_new[eid] = (
                    data_edges_new[eid]
                    | self.data_edges[self.dico_edges[(id0, id1)]]
                )  # bitwise add new marker if necessary
            elif (id1n, id0n) in dico_edges_new:
                eid = dico_edges_new[(id1n, id0n)]
                data_edges_new[eid] = (
                    data_edges_new[eid]
                    | self.data_edges[self.dico_edges[(id0, id1)]]
                )  # bitwise add new marker if necessary
            else:
                dico_edges_new[(id0n, id1n)] = next_edge_id
                edges_dico_new[next_edge_id] = (id0n, id1n)
                data_edges_new[next_edge_id] = self.data_edges[
                    self.dico_edges[(id0, id1)]
                ]
                next_edge_id += 1
        UI.vprint(
            2,
            "Simplified ",
            len(self.dico_nodes) - len(dico_nodes_new),
            "duplicate nodes and",
            len(self.dico_edges) - len(dico_edges_new),
            "zero length edges.",
        )
        (
            self.dico_nodes,
            self.nodes_dico,
            self.dico_edges,
            self.edges_dico,
            self.data_nodes,
            self.data_edges,
        ) = (
            dico_nodes_new,
            nodes_dico_new,
            dico_edges_new,
            edges_dico_new,
            data_nodes_new,
            data_edges_new,
        )
        # the ids changed (#155)
        self.node_grid = {}
        for (node_id, (x, y)) in self.nodes_dico.items():
            self._grid_add(node_id, x, y)

    def write_node_file(self, node_file_name):
        # note that Triangle4XP too is writing a(nother) node file, which as
        # more node attributes
        total_nodes = len(self.dico_nodes)
        with open(node_file_name, "w") as f:
            f.write(str(total_nodes) + " 2 1 0\n")
            for idx in sorted(self.nodes_dico.keys()):
                f.write(
                    str(idx)
                    + " "
                    + " ".join(
                        [
                            "{:.9f}".format(x)
                            for x in (
                                self.nodes_dico[idx][0],
                                self.nodes_dico[idx][1],
                                self.data_nodes[idx],
                            )
                        ]
                    )
                    + "\n"
                )

    def write_poly_file(self, poly_file_name):
        with open(poly_file_name, "w") as f:
            f.write("0 2 1 0\n")
            f.write("\n")
            total_edges = len(self.edges_dico)
            f.write(str(total_edges) + " 1\n")
            idx = 1
            for edge_id in self.edges_dico:
                f.write(
                    str(idx)
                    + " "
                    + str(self.edges_dico[edge_id][0])
                    + " "
                    + str(self.edges_dico[edge_id][1])
                    + " "
                    + str(self.data_edges[edge_id])
                    + "\n"
                )
                idx += 1
            f.write("\n" + str(len(self.holes)) + "\n")
            idx = 1
            for hole in self.holes:
                f.write(
                    str(idx)
                    + " "
                    + " ".join(["{:.15f}".format(h) for h in hole])
                    + "\n"
                )
                idx += 1
            total_seeds = numpy.sum([len(self.seeds[key]) for key in self.seeds])
            if total_seeds == 0:
                f.write("\n0\n")
            else:
                f.write("\n" + str(total_seeds) + "\n")
                idx = 1
                for long_key in sorted(
                    self.dico_attributes.items(), key=lambda item: item[1]
                ):
                    (key, marker) = long_key
                    if key not in self.seeds:
                        continue
                    for seed in self.seeds[key]:
                        f.write(
                            str(idx)
                            + " "
                            + " ".join(["{:.15f}".format(s) for s in seed])
                            + " "
                            + str(marker)
                            + "\n"
                        )
                        idx += 1
        return


################################################################################
def MultiPolygon_to_Indexed_Polygons(multipol, merge_overlappings=True):
    def merge_pol(pol, id_pol):
        ids_to_merge = []
        for polid in idx_pol.intersection(pol.bounds):
            if pol.intersection(dico_pol[polid]).area:
                ids_to_merge.append(polid)
        if not ids_to_merge:
            idx_pol.insert(id_pol, pol.bounds)
            dico_pol[id_pol] = pol
            id_pol += 1
            return id_pol
        try:
            merged_pols = ops.unary_union(
                [dico_pol[polid] for polid in ids_to_merge] + [pol]
            )
        except Exception as e:
            # The polygon is left out (e.g. a lake missing from the mesh):
            # say so in the log, with where it is, not only on the console.
            UI.bug_report()
            (xmin, ymin, xmax, ymax) = pol.bounds
            UI.lvprint(
                1, "WARNING: a polygon could not be merged with its",
                "neighbours and is left out (tile-relative bounds",
                f"{xmin:.4f}, {ymin:.4f} - {xmax:.4f}, {ymax:.4f};",
                f"{type(e).__name__}: {e}).",
            )
            return id_pol
        for polid in ids_to_merge:
            idx_pol.delete(polid, dico_pol[polid].bounds)
            dico_pol.pop(polid, None)
        for pol in (
            merged_pols.geoms
            if "Multi" in merged_pols.geom_type
            else [merged_pols]
        ):
            assert isinstance(pol, geometry.Polygon)
            for subpol in [pol]:  # in split_polygon(merged_pols,10):
                idx_pol.insert(id_pol, subpol.bounds)
                dico_pol[id_pol] = subpol
                id_pol += 1
        return id_pol

    def add_pol(pol, id_pol):
        dico_pol[id_pol] = pol
        id_pol += 1
        return id_pol

    UI.progress_bar(1, 0)
    idx_pol = index.Index()
    dico_pol = {}
    id_pol = 0
    todo = len(multipol.geoms) if "Multi" in multipol.geom_type else 1
    step = int(todo / 100) + 1
    done = 0
    # we sort the geometries according to the area of their bounding box,
    # larger first since it is probably more efficient this way
    iterloop = (
        sorted(
            multipol.geoms,
            key=lambda geom: geometry.box(*geom.bounds).area,
            reverse=True,
        )
        if "Multi" in multipol.geom_type
        else [multipol]
    )
    for pol in iterloop:
        if not pol.area:
            done += 1
            continue
        if not pol.is_valid:
            UI.logprint(
                "Invalid polygon detected at", list(pol.exterior.coords)[0]
            )
            done += 1
            continue
        if merge_overlappings:
            id_pol = merge_pol(pol, id_pol)
        else:
            id_pol = add_pol(pol, id_pol)
        done += 1
        if done % step == 0:
            UI.progress_bar(1, int(100 * done / todo))
            if UI.red_flag:
                return 0
    return (idx_pol, dico_pol)


################################################################################
def cut_to_tile(
    input_geometry, xmin=0, xmax=1, ymin=0, ymax=1, strictly_inside=False
):
    if not strictly_inside:
        return input_geometry.intersection(
            geometry.Polygon(
                [
                    (xmin, ymin),
                    (xmax, ymin),
                    (xmax, ymax),
                    (xmin, ymax),
                    (xmin, ymin),
                ]
            )
        )
    else:
        return input_geometry.intersection(
            geometry.Polygon(
                [
                    (xmin, ymin),
                    (xmax, ymin),
                    (xmax, ymax),
                    (xmin, ymax),
                    (xmin, ymin),
                ]
            )
        ).difference(
            geometry.LineString(
                [
                    (xmin, ymin),
                    (xmax, ymin),
                    (xmax, ymax),
                    (xmin, ymax),
                    (xmin, ymin),
                ]
            )
        )


################################################################################
def ensure_MultiPolygon(input_geometry):
    if input_geometry.is_empty:
        return geometry.MultiPolygon()
    elif input_geometry.geom_type == "MultiPolygon":
        return input_geometry
    elif input_geometry.geom_type == "Polygon":
        return geometry.MultiPolygon([input_geometry])
    elif "Collection" in input_geometry.geom_type:
        return geometry.MultiPolygon(
            (pol for pol in input_geometry.geoms if pol.geom_type == "Polygon")
        )
    else:
        return geometry.MultiPolygon()


# Triangle4XP spreads a seed's marker over the triangles around it until it
# meets segments carrying that marker. A seed on such a segment - its own
# polygon's outline - can start on the outside and mark everything beyond
# (#229: shapely's representative_point lay exactly on a pond's staircase
# shore at +64-052, and nearly all its land became inland water). Ten times
# SNAP_TOL, as insert_way moves a vertex by up to SNAP_TOL.
SEED_CLEARANCE = 10 * SNAP_TOL


def seed_point(polygon):
    """(x, y) array of a point inside polygon for Triangle4XP's regional
    attributes, at least SEED_CLEARANCE from its outline (holes too) when
    the polygon is wide enough; else the most inner point found. The
    representative point whenever it is that far inside (the usual case,
    so seeds and meshes stay as they were)."""
    point = polygon.representative_point()
    boundary = polygon.boundary
    dist = boundary.distance(point)
    if dist >= SEED_CLEARANCE:
        return numpy.array(point.coords[0])
    best = (dist if polygon.contains(point) else -1.0, point)
    candidates = []
    try:
        inner = ensure_MultiPolygon(polygon.buffer(-SEED_CLEARANCE))
        candidates += [piece.representative_point() for piece in
                       sorted(inner.geoms, key=lambda g: -g.area)]
    except (ShapelyError, ValueError):
        pass
    try:
        candidates.append(ops.polylabel(polygon, tolerance=SEED_CLEARANCE / 10))
    except (ShapelyError, ValueError):
        pass
    for cand in candidates:
        if cand.is_empty or not polygon.contains(cand):
            continue
        d = boundary.distance(cand)
        if d > best[0]:
            best = (d, cand)
        if d >= SEED_CLEARANCE:
            break
    return numpy.array(best[1].coords[0])


################################################################################
def ensure_MultiLineString(input_geometry):
    if input_geometry.is_empty:
        return geometry.MultiLineString()
    elif input_geometry.geom_type == "MultiLineString":
        return input_geometry
    elif input_geometry.geom_type in ["LineString", "LinearRing"]:
        return geometry.MultiLineString([input_geometry])
    elif "Collection" in input_geometry.geom_type:
        valid_lines = [line for line in input_geometry.geoms
                        if line.geom_type in ["LineString", "LinearRing"]]
        return geometry.MultiLineString(valid_lines or [])
    else:
        return geometry.MultiLineString()


################################################################################
# A tile whose coastline is only closed rings has a border that is all sea
# or all land. The DEM along the border tells which: its median above this
# (m) is land (#232: two islets of 19 and 36 m2 tagged natural=coastline
# in Montana made +44-112 open sea around them).
COAST_BORDER_LAND_MIN = 10.0
COAST_BORDER_SAMPLES = 400


def border_is_land(alt_vec):
    """True when the DEM along the tile border (tile-local frame) says
    land: its median is above COAST_BORDER_LAND_MIN."""
    t = numpy.linspace(0, 4, COAST_BORDER_SAMPLES, endpoint=False)
    pts = numpy.array([bd_point(c)[0] for c in t])
    z = numpy.asarray(alt_vec(pts), dtype=numpy.float64)
    z = z[numpy.isfinite(z)]
    return bool(z.size) and float(numpy.median(z)) > COAST_BORDER_LAND_MIN


def coastline_to_MultiPolygon(coastline, lat, lon, custom_source=False,
                              alt_vec=None):
    # None when the coastline cannot be closed into sea polygons (the cause
    # is logged): the tile would get no sea at all (#51). alt_vec (the
    # tile's DEM, tile-local frame) decides whether a tile with closed
    # rings only lies in open sea (#232); without it the tile is sea.
    def encode_to_next(coord, new_way, remove_coords):
        UI.vprint(3, "Computing next  coord for", coord)
        if coord in inits:
            UI.vprint(3, "    This is an init one")
            idx = inits.index(coord)
            new_way += segments[idx][2]
            next_coord = segments[idx][1]
            UI.vprint(3, "    End one is", next_coord)
            remove_coords.append(coord)
            remove_coords.append(next_coord)
        else:
            UI.vprint(3, "    This is and end one")
            idx = bdcoords.index(coord)
            if idx < len(bdcoords) - 1:
                next_coord = bdcoords[idx + 1]
                UI.vprint(3, "    The following one is", next_coord)
                next_coord_loop = next_coord
            else:
                next_coord = bdcoords[0]
                next_coord_loop = next_coord + 4
            interp_coord = ceil(coord)
            while interp_coord < next_coord_loop:
                new_way += bd_point(interp_coord)
                UI.vprint(3, "Interp coord", bd_point(interp_coord))
                interp_coord += 1
        return next_coord

    coastline = ensure_MultiLineString(coastline)
    islands = []
    interior_seas = []
    segments = []
    bdpolys = []
    ends = []
    inits = []
    osm_error = False
    osm_badpoints = []
    for line in coastline.geoms:
        if line.is_ring:
            if custom_source or geometry.LinearRing(line).is_ccw:
                islands.append(list(line.coords))
            else:
                interior_seas.append(list(line.coords))
        else:
            tmp = list(line.coords)
            if (
                numpy.min(
                    numpy.abs(
                        [tmp[0][0] - int(tmp[0][0]), tmp[0][1] - int(tmp[0][1])]
                    )
                )
                > 0.00001
            ):
                osm_error = True
                osm_badpoints.append((tmp[0][1] + lat, tmp[0][0] + lon))
            if (
                numpy.min(
                    numpy.abs(
                        [
                            tmp[-1][0] - int(tmp[-1][0]),
                            tmp[-1][1] - int(tmp[-1][1]),
                        ]
                    )
                )
                > 0.00001
            ):
                osm_error = True
                osm_badpoints.append((tmp[-1][1] + lat, tmp[-1][0] + lon))
            segments.append([bd_coord(tmp[0]), bd_coord(tmp[-1]), tmp])
            ends.append(bd_coord(tmp[-1]))
            inits.append(bd_coord(tmp[0]))
    if osm_error:
        UI.lvprint(
            1,
            "ERROR in OSM coastline data. Coastline abruptly stops at",
            osm_badpoints,
        )
        return None
    bdcoords = sorted(ends + inits)
    UI.vprint(3, "bdcoords=", bdcoords)
    UI.vprint(3, "inits=", ends)
    UI.vprint(3, "ends=", inits)
    while bdcoords:
        UI.vprint(3, "new loop")
        new_way = []
        remove_coords = []
        first_coord = bdcoords[0]
        next_coord = encode_to_next(first_coord, new_way, remove_coords)
        count = 0
        while next_coord != first_coord:
            count += 1
            UI.vprint(3, next_coord)
            next_coord = encode_to_next(next_coord, new_way, remove_coords)
            if count == 1000:  # dead loop caused by faulty osm coastline data
                UI.lvprint(
                    1,
                    "ERROR is OSM coastline data, probably caused by a ",
                    "coastline way with wrong orientation.",
                )
                return None
        bdpolys.append(new_way)
        for coord in remove_coords:
            try:
                bdcoords.remove(coord)
            except ValueError:
                (x, y) = bd_point(coord)
                UI.lvprint(
                    1,
                    "ERROR is OSM coastline data, probably caused by a ",
                    "triple junction around lat=",
                    str(y + lat),
                    " lon=",
                    str(x + lon),
                )
                return None
    if (not bdpolys and not custom_source and alt_vec is not None
            and border_is_land(alt_vec)):
        # No coastline crosses the border and the border is land: rings
        # drawn as islands lie on land (an OSM tagging error), only rings
        # drawn as interior seas hold sea (#232).
        if islands:
            UI.lvprint(
                1, "   WARNING: The coastline of tile",
                "{:+03d}{:+04d}".format(lat, lon), "has", len(islands),
                "closed ring(s) drawn as islands, but the tile border is",
                "land: they are not read as sea around them (OSM data).",
            )
        seas = ops.unary_union(
            [geometry.Polygon(loop).buffer(0) for loop in interior_seas]
        )
        land = ops.unary_union(
            [geometry.Polygon(loop).buffer(0) for loop in islands]
        )
        return ensure_MultiPolygon(cut_to_tile(seas.difference(land)))
    if not bdpolys:  # and islands:
        bdpolys.append([(0, 0), (0, 1), (1, 1), (1, 0)])
    outpol = ops.unary_union(
        [geometry.Polygon(bdpoly).buffer(0) for bdpoly in bdpolys]
    )
    inpol = ensure_MultiPolygon(
        cut_to_tile(
            ops.unary_union(
                [
                    geometry.Polygon(loop).buffer(0)
                    for loop in islands + interior_seas
                ]
            )
        )
    )
    return ensure_MultiPolygon(outpol.symmetric_difference(inpol))


################################################################################
def bd_coord(pt):
    # distance along the boundary of the unit square in cw direction starting
    # from (0,0)
    return geometry.LineString(
        [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]
    ).project(geometry.Point(pt))


################################################################################
def bd_point(coord):
    # point a coord distance along the boundary of the unit square in
    # cw direction starting from (0,0)
    return list(
        geometry.LineString([(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)])
        .interpolate(coord % 4)
        .coords
    )


################################################################################
def length_in_meters(way_or_geometry):
    if isinstance(way_or_geometry, numpy.ndarray):
        return (
            affinity.scale(
                geometry.LineString(way_or_geometry), scalx, 1
            ).length
            * GEO.lat_to_m
        )
    else:
        return affinity.scale(way_or_geometry, scalx, 1).length * GEO.lat_to_m


################################################################################
# When we buffer a collection of polygon they might become very close to each
# others or form very small inner holes. The next function will first grow them
# by a larger amount than the goal one, and then shrink the resulting set by the
# difference. This has the desired effect has small holes are note recreated
# once filled.
################################################################################
def improved_buffer(
    input_geometry,
    buffer_width,
    separation_width,
    simplify_length,
    show_progress=False,
):
    buffer_width *= GEO.m_to_lat
    separation_width *= GEO.m_to_lat
    simplify_length *= GEO.m_to_lat
    if show_progress:
        UI.progress_bar(1, 0)
    input_geometry = affinity.affine_transform(
        input_geometry, [scalx, 0, 0, 1, 0, 0]
    )
    output_geometry = input_geometry.buffer(
        buffer_width + separation_width,
        join_style=2,
        mitre_limit=1.5,
        quad_segs=1,
    )
    if show_progress:
        UI.progress_bar(1, 40)
    if UI.red_flag:
        return geometry.Polygon()
    output_geometry = output_geometry.buffer(
        -1 * separation_width, join_style=2, mitre_limit=1.5, quad_segs=1
    )
    if show_progress:
        UI.progress_bar(1, 80)
    if UI.red_flag:
        return geometry.Polygon()
    if simplify_length:
        output_geometry = output_geometry.simplify(simplify_length)
    if show_progress:
        UI.progress_bar(1, 100)
    if UI.red_flag:
        return geometry.Polygon()
    output_geometry = affinity.affine_transform(
        output_geometry, [1 / scalx, 0, 0, 1, 0, 0]
    )
    return output_geometry


################################################################################
# Computes the normal vectors along a way, obtained at each node as the mean
# between the normals to the segments departing and arriving at that node.
# The parameter scalx is inteded to account for orthogonal but non euclidean
# metrics, in the case of geographic coordinates this is just cos(lat*pi/180)
################################################################################
def weighted_normals(way, side="left"):  # normalized in the given metric
    N = len(way)
    if N < 2:
        return numpy.zeros(N)
    sign = (
        numpy.array([[-1 / scalx, 1]])
        if side == "left"
        else numpy.array([[1 / scalx, -1]])
    )
    tg = way[1:] - way[:-1]
    tg[:, 0] *= scalx
    tg = tg / (1e-6 + numpy.linalg.norm(tg, axis=1)).reshape(N - 1, 1)
    tg = numpy.vstack([tg, tg[-1]])
    if N > 2:
        scale = 1e-6 + numpy.linalg.norm(tg[1:-1] + tg[:-2], axis=1).reshape(
            N - 2, 1
        )
        tg[1:-1] = (tg[1:-1] + tg[:-2]) / (scale)
        if (way[0] == way[-1]).all():
            scale = 1e-6 + numpy.linalg.norm(tg[0] + tg[-1])
            tg[0] = tg[-1] = (tg[0] + tg[-1]) / (scale)
    return numpy.roll(tg, 1, axis=1) * sign


################################################################################
def shift_way(way, shift, side="left"):  # shift in m
    return way + shift * GEO.m_to_lat * weighted_normals(way, side)


################################################################################
def buffer_simple_way(way, width):  # width assumed in meter
    width *= GEO.m_to_lat
    way_normals = weighted_normals(way, "left")
    return numpy.concatenate(
        (
            way - 0.5 * width * way_normals,
            (way + 0.5 * width * way_normals)[::-1],
            way[:1] - 0.5 * width * way_normals[:1],
        )
    )


################################################################################
def refine_way(way, max_length):  # max_length assumed in meter
    new_way = []
    for i in range(len(way) - 1):
        new_way.append(way[i])
        ins = int(
            sqrt(
                numpy.sum(
                    (way[i] - way[i + 1]) ** 2 * numpy.array([[scalx ** 2, 1]])
                )
            )
            * GEO.lat_to_m
            // max_length
        )
        new_way.extend(
            [
                (
                    j / (ins + 1) * way[i + 1][0]
                    + (ins + 1 - j) / (ins + 1) * way[i][0],
                    j / (ins + 1) * way[i + 1][1]
                    + (ins + 1 - j) / (ins + 1) * way[i][1],
                )
                for j in range(1, ins + 1)
            ]
        )
    new_way.append(way[-1])
    return numpy.array(new_way)


################################################################################
def least_square_fit_altitude_along_way(way, steps, dem, weights=False):
    linestring = affinity.affine_transform(
        geometry.LineString(way), [scalx, 0, 0, 1, 0, 0]
    )
    tmp = dem.alt_vec(
        numpy.array(
            geometry.LineString(
                [
                    linestring.interpolate(x, normalized=True)
                    for x in numpy.arange(steps + 1) / steps
                ]
            ).coords
            * numpy.array([1 / scalx, 1])
        )
    )
    if not weights:
        return (
            linestring,
            numpy.polyfit(numpy.arange(steps + 1) / steps, tmp, 7),
        )
    else:
        w = (
            numpy.maximum(
                numpy.arange(steps + 1), steps - numpy.arange(steps + 1)
            )
            + steps // 2
        ) ** 2
        return (
            linestring,
            numpy.polyfit(numpy.arange(steps + 1) / steps, tmp, 7, w=w),
        )


################################################################################
# Smallest radius of a runway's vertical curve, by runway length (ICAO
# Annex 14: 30,000 m for code 3-4 runways, 7,500 m for code 1-2).
def runway_min_curve_radius(length_m):
    return 30000 if length_m >= 1200 else 7500


# Largest change of slope along a code 3-4 runway (ICAO Annex 14: 1.5 %).
# Short strips have none: altiports such as Courchevel (flat, then 18.5 %)
# break every ICAO slope rule.
RUNWAY_MAX_SLOPE_CHANGE = 0.015


def runway_max_curve_coef(length_m):
    """Largest |a| of a parabolic runway profile a s**2 + b s + c (s from 0
    to 1 along it): the curve radius above (z'' = 2a / length**2), and for
    code 3-4 runways the total change of slope (2a / length)."""
    a_max = length_m**2 / (2 * runway_min_curve_radius(length_m))
    if length_m >= 1200:
        a_max = min(a_max, RUNWAY_MAX_SLOPE_CHANGE * length_m / 2)
    return a_max


# A runway's profile bends only when a curve or a knee leaves less than this
# share of the straight line's misfit (robust scale of the residuals).
RUNWAY_CURVE_GAIN = 0.7
# ... and departs from the line by at least this many times its own robust
# scale of residuals (the DEM's noise along the runway).
RUNWAY_SHAPE_MIN_NOISE = 2.0
# ... and only over enough of the DEM's own samples: the runway at least
# RUNWAY_SHAPE_MIN_SAMPLES spacings long, each side of a knee's break at least
# half that (a grade takes two samples, a third to check it).
RUNWAY_SHAPE_MIN_SAMPLES = 6
# Samples of a runway profile table (abscissa 0..1, linear in between).
RUNWAY_PROFILE_SAMPLES = 201


def profile_alt(fit, s):
    """Elevation at abscissa s (0..1) of a fit: numpy.polyval coefficients
    (taxiways) or a runway profile table (s_table, z_table)."""
    if isinstance(fit, tuple):
        return numpy.interp(s, fit[0], fit[1])
    return numpy.polyval(fit, s)


def runway_profile_fit(way, steps, dem, robust_iter=5):
    """A runway's elevation profile along its centerline, fitted to the DEM
    (#166): a table (s, z), s from 0 to 1 from the first to the last point
    of way, for profile_alt.

    The degree-7 fit used before followed the DEM's humps (8.1 m on YSSY's
    3.9 km runway, 54 m on Madeira's runway over a ravine). A real runway is
    straight grades joined by vertical curves. Three shapes are fitted:
    - a line, the default;
    - a parabola, its curvature capped by runway_max_curve_coef;
    - a knee: two grades, the break anywhere from 10 to 90 % of the length,
      rounded by a vertical curve of the smallest radius allowed (Courchevel:
      flat, then 18.5 %), the change of slope capped as the parabola's.
    The curve or the knee is used only when it fits the DEM clearly better
    than the line (RUNWAY_CURVE_GAIN): hangars and terminals at both ends
    (YSSY 07/25, 10-30 m on the DEM over 300-700 m) would bend it into a bowl.

    DEM samples far from the fit (trees, buildings, a sea pixel at a
    coastal threshold) get no weight: Tukey biweights, tighter above the fit
    than below (TUKEY_C_ABOVE), started from a Theil-Sen line, which a fifth
    of bad samples cannot tilt. Least squares as a start could: the
    residuals of its tilted line hide the bad samples.
    """
    (linestring, s, alts) = _alts_along_way(way, steps, dem)
    length = max(length_in_meters(way), 1.0)
    one = numpy.ones(len(s))
    A_line = numpy.vstack((s, one)).T
    (line, line_scale) = _robust_fit(A_line, s, alts, robust_iter)
    sigma = max(line_scale, 0.5)
    engineered = length >= 1200

    def loss(A, x):
        # Shapes are compared on one loss. Code 3-4 runways (engineered
        # within ICAO's slopes): the robust scale of the residuals, which
        # ignores the samples a fit rejects, so hangars at both ends cannot
        # buy a bowl (YSSY 07/25). Short strips (altiports): squared
        # residuals in the line's scale, each capped at TUKEY_C_ABOVE**2, so
        # a sample the line rejects still costs: the scale alone rates the
        # line perfect on Courchevel's slope and ignores its flat platform.
        r = alts - A @ x
        if engineered:
            return 1.4826 * float(numpy.median(numpy.abs(r)))
        r /= sigma
        return float(numpy.mean(numpy.minimum(r * r, TUKEY_C_ABOVE**2)))
    t = numpy.linspace(0, 1, RUNWAY_PROFILE_SAMPLES)
    z_line = line[0] * t + line[1]
    # Interpolated between the DEM's own samples, the fit's samples are not
    # independent: a 400 m strip on 3" data (TNCS, 4.4 spacings) took a
    # sea cliff blurred over its first third for a knee.
    min_side = RUNWAY_SHAPE_MIN_SAMPLES / 2 * _dem_spacing_m(dem) / length
    if min_side > 0.5:
        return (linestring, (t, z_line))
    best = (loss(A_line, line) * RUNWAY_CURVE_GAIN, None)
    # Parabola: columns s**2, s, 1; |a| capped
    A = numpy.vstack((s**2, s, one)).T
    (curve, _) = _robust_fit(A, s, alts, robust_iter,
                             (0, runway_max_curve_coef(length)))
    if loss(A, curve) < best[0]:
        best = (loss(A, curve), ("curve", curve))
    # Knee: z = c + g s + dg max(s - b, 0), dg in units of the whole length
    max_dg = RUNWAY_MAX_SLOPE_CHANGE * length if engineered else None
    for b in numpy.arange(0.1, 0.9001, 0.025):
        if min(b, 1 - b) < min_side:
            continue
        A = numpy.vstack((s, one, numpy.maximum(s - b, 0))).T
        (knee, _) = _robust_fit(
            A, s, alts, robust_iter, None if max_dg is None else (2, max_dg))
        if loss(A, knee) < best[0]:
            best = (loss(A, knee), ("knee", knee, b))
    if best[1] is None:
        return (linestring, (t, z_line))
    if best[1][0] == "curve":
        z = numpy.polyval(best[1][1], t)
    else:
        (_, (g, c, dg), b) = best[1]
        z = _rounded_knee(t, g, c, dg, b, length)
    # And it must stand out of the DEM's noise, measured on what the shape
    # leaves unexplained (the line's own misfit holds the shape too: a 4 m
    # crest looked like noise). Departure / noise: Courchevel 10, Vaernes
    # 8.5, Samedan 2.5; YSSY 07/25 1.6, where a knee rose with the hangars
    # over the last 700 m (noise 4 m). On the DEM as read: the airport
    # smoothing hides that noise (see smooth_raster_over_airports).
    noise = 1.4826 * float(numpy.median(numpy.abs(alts - numpy.interp(s, t, z))))
    if (numpy.max(numpy.abs(z - z_line))
            < RUNWAY_SHAPE_MIN_NOISE * max(noise, 0.5)):
        return (linestring, (t, z_line))
    return (linestring, (t, z))


def _dem_spacing_m(dem):
    # The DEM's own sample spacing in metres (step_deg, see DEM.load_data),
    # north-south: the larger one. 0 when unknown.
    step = getattr(dem, "step_deg", None)
    return step * GEO.lat_to_m if step else 0.0


def _rounded_knee(t, g, c, dg, b, length):
    # Two grades meeting at b, rounded by the parabola of radius
    # runway_min_curve_radius tangent to both, at most 30 % of the length
    # long (a curve of length T changes the slope by T / radius).
    z = c + g * t + dg * numpy.maximum(t - b, 0)
    half = min(runway_min_curve_radius(length) * abs(dg) / length,
               0.3, 2 * b, 2 * (1 - b)) / 2
    if half <= 0:
        return z
    near = numpy.abs(t - b) < half
    # The rounding lies on the inner side of the corner, the most at b
    z[near] += dg * (t[near] - b + half) ** 2 / (4 * half)         - dg * numpy.maximum(t[near] - b, 0)
    return z


# Tukey cut-offs in robust scales of the residuals: 4.685 is the usual
# (95 % efficiency on normal noise), tighter above the fit.
TUKEY_C_BELOW = 4.685
TUKEY_C_ABOVE = 3.0


def _robust_fit(A, s, z, robust_iter, clamp=None):
    # Tukey-weighted least squares z ~ A x (clamp: (column, max |x|)), and
    # the robust scale (1.4826 MAD) of its residuals. Started from the
    # Theil-Sen line in s.
    res = z - numpy.polyval(_theil_sen_line(s, z), s)
    x = None
    for _ in range(robust_iter):
        # 0.5 m floor: a DEM's own noise, and no division by 0 on a flat one
        scale = max(1.4826 * numpy.median(numpy.abs(res)), 0.5)
        # Asymmetric: surface models (SRTM, Copernicus) err upwards, on
        # buildings and trees, never below the ground a runway is built on
        c = numpy.where(res > 0, TUKEY_C_ABOVE, TUKEY_C_BELOW) * scale
        w = numpy.clip(1 - (res / c) ** 2, 0, None) ** 2
        if numpy.count_nonzero(w) < A.shape[1] + 1:
            break
        x = _clamped_lstsq(A, z, w, clamp)
        res = z - A @ x
    if x is None:
        x = _clamped_lstsq(A, z, numpy.ones(len(z)), clamp)
        res = z - A @ x
    return (x, 1.4826 * float(numpy.median(numpy.abs(res))))
def _theil_sen_line(s, z, max_pts=200):
    # Median of the pairwise slopes (on at most max_pts samples: 20,000
    # pairs), as polyval coefficients (degree 1).
    idx = numpy.linspace(0, len(s) - 1, min(len(s), max_pts)).astype(int)
    (s, z) = (s[idx], z[idx])
    (i, j) = numpy.triu_indices(len(s), 1)
    slope = numpy.median((z[j] - z[i]) / (s[j] - s[i]))
    return numpy.array([slope, numpy.median(z - slope * s)])


def _clamped_lstsq(A, z, w, clamp=None):
    # Weighted least squares z ~ A x with |x[k]| <= bound for clamp = (k,
    # bound). The objective is a convex quadratic, so when the free fit
    # breaks the bound the optimum has x[k] on it, and the other unknowns
    # are the fit of z - x[k] A[:, k].
    sw = numpy.sqrt(w)
    Aw = A * sw[:, None]
    x = numpy.linalg.lstsq(Aw, z * sw, rcond=None)[0]
    if clamp is None or abs(x[clamp[0]]) <= clamp[1]:
        return x
    (k, bound) = clamp
    xk = numpy.sign(x[k]) * bound
    rest = [i for i in range(A.shape[1]) if i != k]
    x[rest] = numpy.linalg.lstsq(Aw[:, rest], (z - xk * A[:, k]) * sw,
                                 rcond=None)[0]
    x[k] = xk
    return x


def _alts_along_way(way, steps, dem):
    linestring = affinity.affine_transform(
        geometry.LineString(way), [scalx, 0, 0, 1, 0, 0]
    )
    s = numpy.arange(steps + 1) / steps
    pts = numpy.array(
        [linestring.interpolate(x, normalized=True).coords[0] for x in s]
    ) * numpy.array([1 / scalx, 1])
    alts = numpy.asarray(dem.alt_vec(pts), dtype=float)
    # NaN: a part of a border runway in a tile without elevation (#289)
    known = numpy.isfinite(alts)
    return (linestring, s[known], alts[known])


################################################################################
def weighted_alt(node, alt_idx, alt_dico, dem, only=None, shared=()):
    """only: the alt_dico ids allowed to weigh in (None: all). Runway nodes
    take their runways' profiles only: a taxiway fit has the same weight at
    a crossing and bent the runway's edge there (#166).

    shared: the ids of runways that cross the tile's border with the same
    profile in the neighbour tile (APT.border_runways). On the edge they
    alone weigh in, elsewhere on it the elevation data is taken: what both
    tiles have. The edge rule used to compare the scaled x with 1, so it
    never acted at the east edge: a runway stood at its profile there and
    at the data in the tile next to it, 13 m apart at -42+173 (#289)."""
    eps1 = 0.003
    eps2 = 0.0003
    alti = 0
    weights = 0
    edge_alti = 0
    edge_weights = 0
    (x, y) = (node[0] * scalx, node[1])
    pt = geometry.Point((x, y))
    for idx in alt_idx.intersection((x - eps1, y - eps1, x + eps1, y + eps1)):
        if only is not None and idx not in only:
            continue
        (linestring, leastsquarefit, width) = alt_dico[idx]
        dist = pt.distance(linestring) * GEO.lat_to_m
        weight = numpy.exp(-dist / (2 * width))
        z = profile_alt(
            leastsquarefit, linestring.project(pt, normalized=True)
        )
        alti += z * weight
        if idx in shared and dist <= width:
            edge_alti += z * weight
            edge_weights += weight
        # alti+=scipy.interpolate.splev(linestring.project(
        # pt,normalized=True),splinefit,der=0)*weight
        weights += weight
    if weights < 1e-6:
        return dem.alt(node)
    alpha = min(node[0], 1 - node[0], y, 1 - y) / eps2
    if alpha < 1:
        alpha = max(alpha, 0)
        edge = edge_alti / edge_weights if edge_weights else dem.alt(node)
        return alpha * alti / weights + (1 - alpha) * edge
    return alti / weights


################################################################################
def min_bounding_rectangle(pol):
    pol = affinity.affine_transform(pol, [scalx, 0, 0, 1, 0, 0]).convex_hull
    way = numpy.array(pol.exterior.coords)
    edges = way[1:] - way[:-1]
    min_area = 9999
    for i in range(len(edges)):
        angle = atan2(edges[i, 1], edges[i, 0])
        (xmin, ymin, xmax, ymax) = affinity.rotate(
            pol, -1 * angle, origin=tuple(way[i]), use_radians=True
        ).bounds
        test_area = (ymax - ymin) * (xmax - xmin)
        if test_area < min_area:
            min_area = test_area
            ret_val = (i, angle, xmin, ymin, xmax, ymax)
    (i, angle, xmin, ymin, xmax, ymax) = ret_val
    return affinity.affine_transform(
        affinity.rotate(
            geometry.box(xmin, ymin, xmax, ymax),
            angle,
            origin=tuple(way[i]),
            use_radians=True,
        ),
        [1 / scalx, 0, 0, 1, 0, 0],
    )


################################################################################
def point_in_polygon(point, polygon):
    """
    This procedures determines wether the input point belongs to the
    polygon. The algorithm is based on the computation of the index
    of the boundary of the polygon with respect to the point.
    A point is a list of 2 floats and a polygon is a list of 2N floats, N>=3,
    and the first two floats equal the last two ones.
    """
    total_winding_nbr = 0
    quadrants = []
    for j in range(0, len(polygon) // 2):
        if polygon[2 * j] >= point[0]:
            if polygon[2 * j + 1] >= point[1]:
                quadrants.append(1)
            else:
                quadrants.append(4)
        else:
            if polygon[2 * j + 1] >= point[1]:
                quadrants.append(2)
            else:
                quadrants.append(3)
    winding_nbr = 0
    for k in range(0, len(quadrants) - 1):
        change = quadrants[k + 1] - quadrants[k]
        if change in [1, -1, 0]:
            winding_nbr += change
        elif change in [-3, 3]:
            winding_nbr += (-1) * change / 3
        elif change in [-2, 2]:
            if (polygon[2 * k] - point[0]) * (polygon[2 * k + 3] - point[1]) - (
                polygon[2 * k + 1] - point[1]
            ) * (polygon[2 * k + 2] - point[0]) >= 0:
                winding_nbr += 2
            else:
                winding_nbr += -2
    change = quadrants[0] - quadrants[len(quadrants) - 1]
    if change in [1, -1, 0]:
        winding_nbr += change
    elif change in [-3, 3]:
        winding_nbr += (-1) * change / 3
    elif change in [-2, 2]:
        if (polygon[2 * len(quadrants) - 2] - point[0]) * (
            polygon[1] - point[1]
        ) - (polygon[2 * len(quadrants) - 1] - point[1]) * (
            polygon[0] - point[0]
        ) >= 0:
            winding_nbr += 2
        else:
            winding_nbr += -2
    total_winding_nbr += winding_nbr / 4
    if total_winding_nbr == 0:
        return False
    else:
        return True


################################################################################
def dummy_alt(way):
    return numpy.zeros(way.shape[0])


################################################################################
# DEM samples inside a polygon (island peaks #147, lake levels #148).
# At most this many points a polygon: a 1 km2 island at 1" is ~2,000; a
# lake of 100 km2 is sampled on a coarser grid.
MAX_POLYGON_SAMPLES = 40000


def dem_step(dem):
    """(dx, dy) of the DEM grid in tile-relative degrees; 1" when the DEM
    is a composite of several sources (no single grid)."""
    try:
        return ((dem.x1 - dem.x0) / (dem.nxdem - 1),
                (dem.y1 - dem.y0) / (dem.nydem - 1))
    except (AttributeError, ZeroDivisionError):
        return (1 / 3600, 1 / 3600)


def grid_points_inside(polygon, step):
    """(N, 2) points of the grid of spacing step=(dx, dy) inside polygon
    (tile-relative degrees); the grid is coarsened to keep N at most
    MAX_POLYGON_SAMPLES."""
    import shapely
    (dx, dy) = step
    (xmin, ymin, xmax, ymax) = polygon.bounds
    nx = int((xmax - xmin) / dx) + 1
    ny = int((ymax - ymin) / dy) + 1
    if nx * ny > MAX_POLYGON_SAMPLES:
        k = sqrt(nx * ny / MAX_POLYGON_SAMPLES)
        (dx, dy) = (dx * k, dy * k)
    xs = numpy.arange(xmin + dx / 2, xmax, dx)
    ys = numpy.arange(ymin + dy / 2, ymax, dy)
    if not len(xs) or not len(ys):
        return numpy.zeros((0, 2))
    (gx, gy) = numpy.meshgrid(xs, ys)
    (gx, gy) = (gx.ravel(), gy.ravel())
    inside = shapely.contains_xy(polygon, gx, gy)
    return numpy.column_stack([gx[inside], gy[inside]])


# The wide parts of a water polygon are lakes, each levelled at one altitude,
# when the DEM inside is flat: DEMs flatten lakes, while rivers slope (#148).
# Below this spread (m, 5th to 95th percentile) a part is flat.
LAKE_FLAT_SPREAD = 1.0
LAKE_MIN_SAMPLES = 8
# Lidar DEMs (Kartverket, USGS) flatten a lake to one value but keep some
# shore and island cells inside the polygon: a part is flat too when this
# share of its samples lies within LAKE_FLAT_SPREAD / 2 of the median
# (#230: a 13 km2 lake of +66+015, 520 m in most cells but 13 m from 5th
# to 95th percentile, was left to smoothing, which drew it 90 m down).
LAKE_FLAT_SHARE = 0.6
# A part flat at 0 m is left to smoothing: it is the DEM's no-data filled
# with zeros (lakes in Greenland lie at 20 m there), or water at sea level,
# which smoothing keeps near 0 anyway.
LAKE_MIN_LEVEL = 0.5


# Regions are kept this far (degrees) beyond the tile, so that the water
# vertices on its border are levelled too.
LAKE_TILE_MARGIN = 0.001
# Neighbouring tiles' elevation can put one lake at two levels (other
# surveys: a lake of +66+014/+66+015 is 627.6 m in one, 629.0 in the
# other): each part flat on its own and within this (m) of the others is
# one flat lake, at the median of all (#233).
LAKE_TILE_STEP = 2.0
# Lakes reaching within this (degrees) of the tile's border are judged on
# the elevation files as they are, not on the tile's own elevation, whose
# edges are blended with the neighbours' over DEM.EDGE_TAPER_DEG (#281).
LAKE_EDGE_ZONE = 0.011


def flat_level(z):
    """(flat, level) of the DEM samples z of a lake part."""
    (low, level, high) = numpy.percentile(z, (5, 50, 95))
    flat = (high - low <= LAKE_FLAT_SPREAD
            or numpy.mean(numpy.abs(z - level) <= LAKE_FLAT_SPREAD / 2)
            >= LAKE_FLAT_SHARE)
    return (bool(flat), float(level))


def flat_across_tiles(z, tiles):
    """(flat, level) of samples z taken over several tiles ((i, j) arrays):
    flat when every tile's samples (LAKE_MIN_SAMPLES at least) are, within
    LAKE_TILE_STEP of each other's levels; the level is the median of all.
    """
    (i, j) = tiles
    levels = []
    for key in sorted(set(zip(i.tolist(), j.tolist()))):
        zk = z[(i == key[0]) & (j == key[1])]
        if len(zk) < LAKE_MIN_SAMPLES:
            continue
        (flat, level) = flat_level(zk)
        if not flat:
            return (False, 0.0)
        levels.append(level)
    if len(levels) < 2 or max(levels) - min(levels) > LAKE_TILE_STEP:
        return (False, 0.0)
    return (True, float(numpy.median(z)))


def lake_levels(polygons, dem, area_limit, alt_at=None):
    """[(level, region)] for the flat wide parts of the water polygons
    (tile-relative); level is the median DEM altitude inside.

    Merged water polygons often hold a lake and the river leaving it.
    Shrinking a polygon by 1.5 DEM cells keeps its wide parts and leaves
    out the shore cells, whose DEM steep banks raise; each part left is
    tested on its own, and its region (the part grown back, within the
    polygon) is what gets levelled. Narrow rivers keep their slope.

    With alt_at (DEM.AreaAltitudes) the polygons may reach beyond the tile:
    a part is sampled whole, on the neighbours' elevation too, so that the
    tiles it crosses give it the same level (#233); the regions returned
    are cut to the tile. Only parts near the border are read with it
    (LAKE_EDGE_ZONE); the others only this tile sees, and take its own
    elevation. Without it, alt_at is dem.alt_vec and the polygons are
    expected inside the tile.
    """
    own_step = dem_step(dem)
    interior = geometry.box(LAKE_EDGE_ZONE, LAKE_EDGE_ZONE,
                            1 - LAKE_EDGE_ZONE, 1 - LAKE_EDGE_ZONE)
    tile_box = geometry.box(-LAKE_TILE_MARGIN, -LAKE_TILE_MARGIN,
                            1 + LAKE_TILE_MARGIN, 1 + LAKE_TILE_MARGIN)
    lakes = []
    for pol in polygons:
        for polygon in ensure_MultiPolygon(pol).geoms:
            if polygon.area <= area_limit:
                continue
            step = own_step
            if alt_at is not None and not interior.contains(polygon):
                # #264: the coarsest grid of the tiles the lake reaches, so
                # that each of them samples it at the same points (the grid
                # starts at the polygon's bounds, the same in every tile)
                # and gives it the same level: a Best tile beside a
                # Viewfinder one sampled it on its own finer grid, and a
                # lake split near half and half could get each survey's
                # level on its own side (review 2026-12-23, main 14)
                steps = [dem_step(d) for d in alt_at.dems_over(
                    polygon)]
                if steps:
                    step = (max(s[0] for s in steps),
                            max(s[1] for s in steps))
            margin = 1.5 * max(step)
            inner = polygon.buffer(-margin)
            if inner.is_empty:
                continue
            for part in ensure_MultiPolygon(inner).geoms:
                region = part.buffer(1.5 * margin).intersection(polygon)
                if not region.intersects(tile_box):
                    continue
                at_edge = alt_at is not None and not interior.contains(region)
                alt = alt_at if at_edge else dem.alt_vec
                points = grid_points_inside(part, step)
                if len(points) < LAKE_MIN_SAMPLES:
                    continue
                z = numpy.asarray(alt(points), dtype=numpy.float64)
                ok = numpy.isfinite(z)
                (z, points) = (z[ok], points[ok])
                if len(z) < LAKE_MIN_SAMPLES:
                    continue
                (flat, level) = flat_level(z)
                if not flat and at_edge:
                    (flat, level) = flat_across_tiles(
                        z, alt_at.tile_of(points))
                if not flat or abs(level) < LAKE_MIN_LEVEL:
                    continue
                if alt_at is not None:
                    region = region.intersection(tile_box)
                for piece in ensure_MultiPolygon(region).geoms:
                    if piece.intersects(part):
                        lakes.append((float(level), piece))
    return lakes


# How far (degrees) beyond the tile's border step 3's textures look at the
# water: the texture around a border texture ends within two texture widths
# (0.18 deg at ZL16, 0.35 at ZL15).
BORDER_WATER_REACH = 0.36


def border_water(polygons, area_limit=0):
    """The water polygons (tile-relative) that reach over the tile's
    border, whole up to BORDER_WATER_REACH beyond it, holes kept. OSM
    gives a tile the whole shape of each lake it touches, so the two tiles
    of a border know the same lake (#284)."""
    r = BORDER_WATER_REACH
    around = geometry.box(-r, -r, 1 + r, 1 + r)
    out = []
    for pol in polygons:
        for polygon in ensure_MultiPolygon(pol).geoms:
            (x0, y0, x1, y1) = polygon.bounds
            if (x0 >= 0 and y0 >= 0 and x1 <= 1 and y1 <= 1
                    or polygon.area <= area_limit):
                continue
            part = polygon.intersection(around)
            out += [p for p in getattr(part, "geoms", [part])
                    if p.geom_type == "Polygon" and not p.is_empty]
    return out


def write_border_water(path, polygons):
    import json
    import os
    import shapely
    import O4_File_Names as FNAMES
    tmp = FNAMES.temp_path_for(path)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([shapely.to_wkb(p, hex=True) for p in polygons], f)
    os.replace(tmp, path)


def read_border_water(path):
    """The polygons written by write_border_water; None when there is no
    such file (a step 1 of an older version) or it cannot be read: not
    known, which is not the same as none."""
    import json
    import shapely
    try:
        with open(path, encoding="utf-8") as f:
            return [shapely.from_wkb(wkb) for wkb in json.load(f)]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, shapely.errors.ShapelyError) as e:
        UI.lvprint(0, "WARNING: the file of the water beyond the tile's",
                   "border", path, "could not be read (" + str(e) + "): lakes",
                   "may change colour at the border. Run step 1 again.")
        return None


def write_lake_levels(path, lakes):
    import json
    import os
    import shapely
    import O4_File_Names as FNAMES
    tmp = FNAMES.temp_path_for(path)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([[level, shapely.to_wkb(polygon, hex=True)]
                   for (level, polygon) in lakes], f)
    os.replace(tmp, path)


def read_lake_levels(path):
    """[(level, polygon)] written by write_lake_levels; [] when there is
    no such file (a step 1 of an older version) or it cannot be read."""
    import json
    import shapely
    try:
        with open(path, encoding="utf-8") as f:
            return [(float(level), shapely.from_wkb(wkb))
                    for (level, wkb) in json.load(f)]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, shapely.errors.ShapelyError) as e:
        # #256: the lakes of this tile would stay unlevelled, silently
        UI.lvprint(0, "WARNING: the lake levels file", path, "could not be",
                   "read (" + str(e) + "): the lakes are not levelled. Run",
                   "step 1 again.")
        return []
