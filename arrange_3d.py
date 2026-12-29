"""Arrange 3D -- align, distribute, gather and rearrange in 3D.

Install this single Python file in the per-user IngeTrazo plugins folder:

    %APPDATA%\\ingetrazo\\plugins\\arrange_3d.py

Then restart IngeTrazo and choose Extensions > Arrange 3D...

Inspired by the Align and Distribute, unclump and rearrange tools of
Inkscape, with options for 3D. Each block -- align, distribute,
gather and rearrange -- ends with its own action button, named
Align, Distribute, Gather or Rearrange, below its
controls; it applies the operation chosen in that section, with the
current panel settings, to the selection. Selected groups and selected loose
geometry are treated as rigid units by their world bounding boxes and
are only translated, never deformed, rotated or scaled. Selecting a
face or edge of a box expands to the whole grouped or loose box:

- Align: minimum, centre or maximum of each unit on X, Y or Z, against
  the selection, the first or last selected unit, the largest or
  smallest unit, or the scene origin.
- Distribute: centres or equal gaps along X, Y or Z, with the first
  and last units along the axis kept fixed.
- Gather: unclump the units without overlap into a line or a grid on
  the XY, XZ or YZ plane, with a gap and ordering by current order,
  size or name.
- Rearrange: exchange positions in pairs or in a cycle, reverse the
  spatial order, shuffle with a seed, or place the units on a 3D
  grid, a circle or a helix. Exchanging identical boxes among the
  same centres can look unchanged, so the status names each delta
  and says so; coincident centres are reported, not silently kept.

Moving a component moves all its copies, because they share one mesh.
Settings can be saved in the current file and exported or imported as
JSON.

Copyright (C) 2026 Arthur and contributors.

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or (at
your option) any later version.

This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program. If not, see <https://www.gnu.org/licenses/>.

SPDX-License-Identifier: GPL-3.0-or-later
"""

from __future__ import annotations

import json
import math
import random

def _history_command(name):
    try:
        import core.history as _history
        return getattr(_history, name, None)
    except Exception:
        return None


CompoundCommand = _history_command("CompoundCommand")
SnapshotImport = _history_command("SnapshotImport")
SnapshotMutation = _history_command("SnapshotMutation")
# Native group move, signature proven in the real console:
# MoveGroupCommand(group: Group, delta: QVector3D) translates every
# vertex of the group mesh and carries keeps_paint=True, so the
# host invalidates its line/edge drawing. SnapshotMutation carries
# keeps_paint=False and left residual wireframes at the old
# positions, so grouped units move natively and SnapshotMutation
# remains only for loose geometry with no group.
MoveGroupCommand = _history_command("MoveGroupCommand")
_HISTORY_OK = CompoundCommand is not None and (
    MoveGroupCommand is not None or SnapshotMutation is not None
    or SnapshotImport is not None)
_HISTORY_ERROR = "" if _HISTORY_OK else "core.history unavailable"

PLUGIN_NAME = "Arrange 3D"
PLUGIN_ID = "arrange_3d"
SETTINGS_KEY = "arrange_3d"

REFERENCES = (
    "Selection",
    "First selected",
    "Last selected",
    "Largest",
    "Smallest",
    "Scene origin",
)

DISTRIBUTE_MODES = (
    "Centres",
    "Equal gaps",
)

PLANES = (
    "XY",
    "XZ",
    "YZ",
)

GATHER_LAYOUTS = (
    "Line",
    "Grid",
)

GATHER_ORDERS = (
    "Current order",
    "Size",
    "Name",
)

DEFAULT_SETTINGS = {
    "reference": "Selection",
    "distribute_mode": "Centres",
    "gather_plane": "XY",
    "gather_layout": "Grid",
    "gather_order": "Current order",
    "gap": 0.10,
    "columns": 0,
    "seed": 1,
    "circle_plane": "XY",
}

_EPS = 1e-9


def _clean_choice(value, options, default):
    return value if value in options else default


def _clean_number(value, low, high, default):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if math.isnan(num) or math.isinf(num):
        return float(default)
    return max(low, min(high, num))


def _clean_settings(raw):
    """Validate settings; raise ValueError for a malformed import."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Settings must be a JSON object.")
    settings = dict(DEFAULT_SETTINGS)
    settings["reference"] = _clean_choice(
        raw.get("reference"), REFERENCES, DEFAULT_SETTINGS["reference"])
    settings["distribute_mode"] = _clean_choice(
        raw.get("distribute_mode"), DISTRIBUTE_MODES,
        DEFAULT_SETTINGS["distribute_mode"])
    settings["gather_plane"] = _clean_choice(
        raw.get("gather_plane"), PLANES, DEFAULT_SETTINGS["gather_plane"])
    settings["gather_layout"] = _clean_choice(
        raw.get("gather_layout"), GATHER_LAYOUTS,
        DEFAULT_SETTINGS["gather_layout"])
    settings["gather_order"] = _clean_choice(
        raw.get("gather_order"), GATHER_ORDERS,
        DEFAULT_SETTINGS["gather_order"])
    settings["circle_plane"] = _clean_choice(
        raw.get("circle_plane"), PLANES, DEFAULT_SETTINGS["circle_plane"])
    settings["gap"] = _clean_number(
        raw.get("gap", DEFAULT_SETTINGS["gap"]), 0.0, 1000.0,
        DEFAULT_SETTINGS["gap"])
    settings["columns"] = int(_clean_number(
        raw.get("columns", DEFAULT_SETTINGS["columns"]), 0, 1000,
        DEFAULT_SETTINGS["columns"]))
    settings["seed"] = int(_clean_number(
        raw.get("seed", DEFAULT_SETTINGS["seed"]), -1000000, 1000000,
        DEFAULT_SETTINGS["seed"]))
    return settings


# ---------------------------------------------------------------------------
# Bounding-box units and pure arrangement mathematics.
# A unit is a dict: name, lo, hi (world tuples), movers.
# A mover is (mesh, [vertices], placement matrix or None).
# Every operation returns one world translation delta per unit.
# ---------------------------------------------------------------------------

def _size(unit):
    return tuple(unit["hi"][axis] - unit["lo"][axis] for axis in range(3))


def _centre(unit):
    return tuple(
        (unit["lo"][axis] + unit["hi"][axis]) * 0.5 for axis in range(3))


def _volume(unit):
    size = _size(unit)
    return size[0] * size[1] * size[2]


def _union_box(units):
    lo = tuple(min(unit["lo"][axis] for unit in units) for axis in range(3))
    hi = tuple(max(unit["hi"][axis] for unit in units) for axis in range(3))
    return lo, hi


def _anchor(lo, hi, axis, where):
    if where == "min":
        return lo[axis]
    if where == "max":
        return hi[axis]
    return (lo[axis] + hi[axis]) * 0.5


def align_deltas(units, axis, where, reference):
    """Align min/centre/max on one axis against the chosen reference."""
    if reference == "First selected":
        ref_lo, ref_hi = units[0]["lo"], units[0]["hi"]
    elif reference == "Last selected":
        ref_lo, ref_hi = units[-1]["lo"], units[-1]["hi"]
    elif reference == "Largest":
        ref = max(units, key=_volume)
        ref_lo, ref_hi = ref["lo"], ref["hi"]
    elif reference == "Smallest":
        ref = min(units, key=_volume)
        ref_lo, ref_hi = ref["lo"], ref["hi"]
    elif reference == "Scene origin":
        ref_lo = ref_hi = (0.0, 0.0, 0.0)
    else:  # Selection
        ref_lo, ref_hi = _union_box(units)
    target = _anchor(ref_lo, ref_hi, axis, where)
    deltas = []
    for unit in units:
        delta = [0.0, 0.0, 0.0]
        delta[axis] = target - _anchor(unit["lo"], unit["hi"], axis, where)
        deltas.append(tuple(delta))
    return deltas


def distribute_deltas(units, axis, mode):
    """Distribute along one axis; first and last along it stay fixed."""
    deltas = [(0.0, 0.0, 0.0)] * len(units)
    if len(units) < 3:
        return deltas
    order = sorted(
        range(len(units)), key=lambda i: _centre(units[i])[axis])
    first, last = order[0], order[-1]
    if mode == "Equal gaps":
        span_lo = units[first]["lo"][axis]
        span_hi = units[last]["hi"][axis]
        sizes = [_size(units[i])[axis] for i in order]
        gap = (span_hi - span_lo - sum(sizes)) / float(len(order) - 1)
        cursor = span_lo
        for pos, index in enumerate(order):
            delta = [0.0, 0.0, 0.0]
            delta[axis] = cursor - units[index]["lo"][axis]
            deltas[index] = tuple(delta)
            cursor += sizes[pos] + gap
    else:  # Centres
        start = _centre(units[first])[axis]
        end = _centre(units[last])[axis]
        for pos, index in enumerate(order):
            target = start + (end - start) * pos / float(len(order) - 1)
            delta = [0.0, 0.0, 0.0]
            delta[axis] = target - _centre(units[index])[axis]
            deltas[index] = tuple(delta)
    return deltas


def _plane_axes(plane):
    """(u, v, normal) axis indices for a named plane."""
    if plane == "XZ":
        return 0, 2, 1
    if plane == "YZ":
        return 1, 2, 0
    return 0, 1, 2


def _ordered(units, order):
    indices = list(range(len(units)))
    if order == "Size":
        indices.sort(key=lambda i: -_volume(units[i]))
    elif order == "Name":
        indices.sort(key=lambda i: str(units[i].get("name", "")).lower())
    return indices


def gather_deltas(units, plane, layout, gap, columns, order):
    """Unclump without overlap into a line or grid on a plane.

    The block starts at the selection's minimum corner on the plane
    axes and every unit rests on the selection's minimum along the
    plane normal, so the gathered block stays where the selection was.
    """
    u_axis, v_axis, n_axis = _plane_axes(plane)
    union_lo, _union_hi = _union_box(units)
    indices = _ordered(units, order)
    deltas = [(0.0, 0.0, 0.0)] * len(units)
    if layout == "Line":
        rows = [indices]
    else:
        cols = int(columns) if columns else int(
            math.ceil(math.sqrt(len(indices))))
        cols = max(1, min(cols, len(indices)))
        rows = [indices[i:i + cols] for i in range(0, len(indices), cols)]
    v_cursor = union_lo[v_axis]
    for row in rows:
        u_cursor = union_lo[u_axis]
        row_height = max(_size(units[i])[v_axis] for i in row)
        for index in row:
            unit = units[index]
            delta = [0.0, 0.0, 0.0]
            delta[u_axis] = u_cursor - unit["lo"][u_axis]
            delta[v_axis] = v_cursor - unit["lo"][v_axis]
            delta[n_axis] = union_lo[n_axis] - unit["lo"][n_axis]
            deltas[index] = tuple(delta)
            u_cursor += _size(unit)[u_axis] + gap
        v_cursor += row_height + gap
    return deltas


def _centre_swap_deltas(units, targets):
    """Move each unit so its centre lands on the target centre."""
    deltas = []
    for unit, target in zip(units, targets):
        centre = _centre(unit)
        deltas.append(tuple(target[axis] - centre[axis]
                            for axis in range(3)))
    return deltas


def _spatial_order(units):
    """Unit indices in spatial order along the widest centre spread.

    The host selection is a set, so its iteration order is not a
    spatial order. Exchange, cycle and reverse therefore read the
    order from the centres themselves: along the axis where the
    centres spread widest, then the other axes, then the name.
    """
    centres = [_centre(unit) for unit in units]
    if not centres:
        return []
    spreads = [max(c[axis] for c in centres)
               - min(c[axis] for c in centres) for axis in range(3)]
    axis = max(range(3), key=lambda a: spreads[a])
    others = [a for a in range(3) if a != axis]
    return sorted(
        range(len(units)),
        key=lambda i: (centres[i][axis], centres[i][others[0]],
                       centres[i][others[1]],
                       str(units[i].get("name", "")).lower()))


def exchange_deltas(units, mode, seed=1):
    """Exchange positions: pairs, cycle, reverse order or shuffle.

    Pairs are neighbouring units in spatial order, so with three
    units the first two swap and the third stays. Reverse reverses
    the spatial order. Shuffle is a derangement in spatial order:
    no unit keeps its own centre when the centres differ.
    """
    centres = [_centre(unit) for unit in units]
    count = len(units)
    order = _spatial_order(units)
    targets = list(centres)
    if mode == "pairs":
        for pos in range(0, count - 1, 2):
            first, second = order[pos], order[pos + 1]
            targets[first] = centres[second]
            targets[second] = centres[first]
    elif mode == "cycle":
        for pos, index in enumerate(order):
            targets[index] = centres[order[(pos + 1) % count]]
    elif mode == "reverse":
        reversed_order = list(reversed(order))
        for pos, index in enumerate(order):
            targets[index] = centres[reversed_order[pos]]
    elif mode == "shuffle":
        rng = random.Random(int(seed))
        shuffled = list(order)
        for _attempt in range(100):
            rng.shuffle(shuffled)
            if count < 2 or all(
                    shuffled[pos] != order[pos]
                    for pos in range(count)):
                break
        else:
            # Deterministic fallback: rotate by one spatial step.
            shuffled = order[1:] + order[:1]
        for pos, index in enumerate(order):
            targets[index] = centres[shuffled[pos]]
    else:
        raise ValueError("Unknown exchange mode: %s" % mode)
    return _centre_swap_deltas(units, targets)


def rearrange_note(units, deltas, kind):
    """Explain a rearrangement that cannot read as movement.

    Exchanging centres among units with identical bounding boxes
    leaves the same boxes on the same centres, so the drawing can
    look unchanged even though every named unit moved. Coincident
    centres cannot be exchanged at all; only Gather, Grid, Circle
    or Helix separate them.
    """
    centres = [_centre(unit) for unit in units]
    if centres:
        spread = max(
            max(c[axis] for c in centres)
            - min(c[axis] for c in centres) for axis in range(3))
        if spread <= _EPS:
            return ("All centres coincide, so exchanging them "
                    "moves nothing; use Gather, Grid, Circle or "
                    "Helix to separate the objects.")
    if kind == "exchange" and len(units) > 1:
        sizes = [_size(unit) for unit in units]
        if all(all(abs(size[axis] - sizes[0][axis]) <= 1e-6
                   for axis in range(3)) for size in sizes):
            return ("The objects have identical bounding boxes "
                    "and only exchanged centres, so the drawing "
                    "can look unchanged; the named deltas show "
                    "which object went where. Grid, Circle or "
                    "Helix move them to new places.")
    return ""


def grid_deltas(units, gap, columns):
    """Place units on a 3D grid: columns along X, rows along Y, layers Z.

    Cell size is the largest unit on each axis plus the gap, so no two
    units overlap. The block's minimum corner stays at the selection's
    minimum corner.
    """
    count = len(units)
    cols = int(columns) if columns else int(math.ceil(math.sqrt(count)))
    cols = max(1, min(cols, count))
    rows = int(math.ceil(count / float(cols)))
    layers = int(math.ceil(count / float(cols * rows)))
    if layers > 1 and not columns:
        # A near-cube reads better than one flat sheet for many units.
        cols = int(math.ceil(count ** (1.0 / 3.0)))
        rows = int(math.ceil(count / float(cols)))
    cell = [max(_size(unit)[axis] for unit in units) + gap
            for axis in range(3)]
    union_lo, _union_hi = _union_box(units)
    deltas = []
    for index, unit in enumerate(units):
        layer, rest = divmod(index, cols * rows)
        row, col = divmod(rest, cols)
        delta = [0.0, 0.0, 0.0]
        delta[0] = union_lo[0] + col * cell[0] - unit["lo"][0]
        delta[1] = union_lo[1] + row * cell[1] - unit["lo"][1]
        delta[2] = union_lo[2] + layer * cell[2] - unit["lo"][2]
        deltas.append(tuple(delta))
    return deltas


def circle_deltas(units, plane, gap, helix=False):
    """Place unit centres on a circle, or a helix rising along the normal.

    The radius grows from the units themselves: the circumference fits
    every unit's width on the plane plus the gap, so neighbours do not
    overlap along the ring. The ring is centred on the selection centre.
    """
    u_axis, v_axis, n_axis = _plane_axes(plane)
    union_lo, union_hi = _union_box(units)
    centre = tuple((union_lo[axis] + union_hi[axis]) * 0.5
                   for axis in range(3))
    widths = [max(_size(unit)[u_axis], _size(unit)[v_axis])
              for unit in units]
    needed = (sum(widths) + gap * len(units)) / (2.0 * math.pi)
    radius = max(needed, max(widths) if widths else 0.0)
    rise = max(_size(unit)[n_axis] for unit in units) + gap
    targets = []
    for index, unit in enumerate(units):
        angle = 2.0 * math.pi * index / float(len(units))
        target = list(centre)
        target[u_axis] = centre[u_axis] + radius * math.cos(angle)
        target[v_axis] = centre[v_axis] + radius * math.sin(angle)
        if helix:
            target[n_axis] = union_lo[n_axis] + _size(unit)[n_axis] * 0.5 \
                + index * rise
        else:
            target[n_axis] = _centre(unit)[n_axis]
        targets.append(tuple(target))
    return _centre_swap_deltas(units, targets)

# ---------------------------------------------------------------------------
# Reading selected units from the scene.
# ---------------------------------------------------------------------------

def _resolved(value):
    """Resolve a host attribute that may be a bound method."""
    if callable(value):
        try:
            return value()
        except Exception:
            return None
    return value


def _as_items(value):
    value = _resolved(value)
    if value is None:
        return []
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (str, bytes)):
        return []
    try:
        return list(value)
    except Exception:
        return [value]


def _selection_items(scene, viewport=None, app=None):
    """Selection entities from the active scene/viewport/app.

    Arthur's console case is exact: scene.selection is a set of Group
    objects. Iterate that set directly. The other carriers are only
    fallbacks for hosts that expose the same selection elsewhere; no
    selected_groups-style attribute is assumed.
    """
    items = []
    seen = set()
    sources = [scene, viewport, app]
    for source in sources:
        if source is None:
            continue
        for attr in ("selection", "selected", "selected_objects",
                     "selected_entities", "selected_groups",
                     "selected_faces", "selected_edges"):
            for item in _as_items(getattr(source, attr, None)):
                if item is not None and id(item) not in seen:
                    seen.add(id(item))
                    items.append(item)
        if items:
            # The first carrier with a selection is authoritative; do
            # not merge a stale viewport/app selection into it.
            break
    return items


def _selection_summary(scene, viewport=None, app=None):
    items = _selection_items(scene, viewport, app)
    if not items:
        return "selection is empty"
    counts = {}
    for item in items:
        name = type(item).__name__
        counts[name] = counts.get(name, 0) + 1
    return "selection: " + ", ".join(
        "%d %s" % (counts[name], name) for name in sorted(counts))


def _coordinate(value):
    value = _resolved(value)
    return float(value)


def _point_tuple(point):
    if point is None:
        return None
    point = getattr(point, "position", point)
    try:
        return (_coordinate(point.x), _coordinate(point.y),
                _coordinate(point.z))
    except Exception:
        pass
    try:
        return (float(point[0]), float(point[1]), float(point[2]))
    except Exception:
        return None


def _vertex_point(vertex):
    return _point_tuple(vertex)


def _map_point(point, matrix):
    if matrix is None:
        return point
    try:
        from PySide6.QtGui import QVector3D
        return _point_tuple(matrix.map(QVector3D(*point))) or point
    except Exception:
        pass
    try:
        return _point_tuple(matrix.map(point)) or point
    except Exception:
        return point


def _local_delta(delta, matrix):
    """World translation expressed in a placement's local coordinates."""
    if matrix is None:
        return delta
    inverse = None
    for name in ("inverted", "inverse"):
        method = getattr(matrix, name, None)
        if callable(method):
            try:
                result = method()
            except Exception:
                result = None
            inverse = result[0] if isinstance(result, (tuple, list)) \
                and result else result
            if inverse is not None:
                break
    if inverse is None:
        return delta
    moved = _map_point(delta, inverse)
    origin = _map_point((0.0, 0.0, 0.0), inverse)
    return tuple(moved[axis] - origin[axis] for axis in range(3))


def _face_point_objects(face):
    objects = []
    loop = getattr(face, "loop", None)
    if loop:
        objects.extend(list(loop or ()))
    for hole in list(getattr(face, "hole_loops", ()) or ()):
        objects.extend(list(hole or ()))
    if not objects:
        objects.extend(list(getattr(face, "vertices", ()) or ()))
    return objects


def _face_points(face):
    points = []
    for obj in _face_point_objects(face):
        point = _point_tuple(obj)
        if point is not None:
            points.append(point)
    return points


def _edge_vertices(edge):
    vertices = []
    for name in ("v0", "v1", "a", "b", "start", "end", "p0", "p1"):
        vertex = getattr(edge, name, None)
        if vertex is not None and all(vertex is not item
                                       for item in vertices):
            vertices.append(vertex)
        if len(vertices) == 2:
            break
    if len(vertices) < 2:
        for vertex in list(getattr(edge, "vertices", ()) or ()):
            if all(vertex is not item for item in vertices):
                vertices.append(vertex)
            if len(vertices) == 2:
                break
    return vertices


def _edge_points(edge):
    points = []
    for vertex in _edge_vertices(edge):
        point = _point_tuple(vertex)
        if point is not None:
            points.append(point)
    return points


def _is_face(obj):
    return hasattr(obj, "loop") or (
        hasattr(obj, "normal") and hasattr(obj, "vertices")
        and not hasattr(obj, "mesh"))


def _is_edge(obj):
    return not _is_face(obj) and len(_edge_points(obj)) == 2 \
        and not hasattr(obj, "mesh")


def _is_vertex(obj):
    return hasattr(obj, "position") and _point_tuple(obj) is not None \
        and not hasattr(obj, "mesh") and not _is_face(obj)


def _is_group(obj):
    if _is_face(obj) or _is_edge(obj):
        return False
    if type(obj).__name__ == "Group":
        return True
    return hasattr(obj, "mesh") and any(
        hasattr(obj, attr)
        for attr in ("name", "children", "xform", "material", "layer"))


def _mesh_faces(mesh):
    return list(getattr(mesh, "faces", ()) or ())


def _mesh_edges(mesh):
    return list(getattr(mesh, "edges", ()) or ())


def _mesh_points(mesh):
    points = []
    seen = set()
    candidates = []
    for vertex in list(getattr(mesh, "vertices", ()) or ()):
        candidates.append(_point_tuple(vertex))
    for edge in _mesh_edges(mesh):
        candidates.extend(_edge_points(edge))
    if not any(point is not None for point in candidates):
        # Face-loop points are copies; use them only when the mesh
        # exposes no real vertices/endpoints, never beside them.
        for face in _mesh_faces(mesh):
            candidates.extend(_face_points(face))
    for point in candidates:
        if point is not None and point not in seen:
            seen.add(point)
            points.append(point)
    return points


def _point_key(point):
    return tuple(round(float(value), 9) for value in point)


def _actual_vertices(mesh, points=None):
    """Real Vertex objects to move, never face-loop point copies.

    IngeTrazo face loops expose QVector3D points, while mesh.vertices
    and edge endpoints expose Vertex objects. Moving only loop points
    can leave the box exactly where it was, so movers are built from
    mesh.vertices first and edge endpoints second.
    """
    wanted = None
    if points is not None:
        wanted = {_point_key(point) for point in points}
    vertices = []
    seen = set()

    def add(vertex):
        point = _point_tuple(vertex)
        if point is None or id(vertex) in seen:
            return
        if wanted is not None and _point_key(point) not in wanted:
            return
        seen.add(id(vertex))
        vertices.append(vertex)

    if mesh is not None:
        for vertex in list(getattr(mesh, "vertices", ()) or ()):
            add(vertex)
        for edge in _mesh_edges(mesh):
            for vertex in _edge_vertices(edge):
                add(vertex)
    return vertices


def _descendant_ids(group):
    ids = set()
    stack = list(getattr(group, "children", ()) or ())
    while stack:
        child = stack.pop()
        if id(child) in ids:
            continue
        ids.add(id(child))
        stack.extend(list(getattr(child, "children", ()) or ()))
    return ids


def _group_placements(group):
    """(placement group, mesh, matrix) inside a selected group."""
    try:
        from core.group import iter_placements
    except Exception:
        iter_placements = None
    placements = []
    if callable(iter_placements):
        try:
            for placement, matrix in iter_placements(group):
                mesh = getattr(placement, "mesh", None)
                if mesh is not None:
                    placements.append((placement, mesh, matrix))
        except Exception:
            placements = []
    if not placements:
        stack = [group]
        seen = set()
        while stack:
            current = stack.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            mesh = getattr(current, "mesh", None)
            if mesh is not None:
                placements.append(
                    (current, mesh, getattr(current, "xform", None)))
            stack.extend(list(getattr(current, "children", ()) or ()))
    return placements


def _scene_placements(scene):
    """Every top-level group placement plus loose/active meshes."""
    placements = []
    for top in list(getattr(scene, "groups", ()) or ()):
        if not _is_group(top):
            continue
        for placement, mesh, matrix in _group_placements(top):
            placements.append({
                "top": top, "placement": placement,
                "mesh": mesh, "matrix": matrix, "loose": False,
            })
    seen_meshes = {id(item["mesh"]) for item in placements}
    for attr in ("loose_mesh", "mesh"):
        mesh = getattr(scene, attr, None)
        if mesh is not None and id(mesh) not in seen_meshes:
            placements.append({
                "top": None, "placement": None, "mesh": mesh,
                "matrix": None, "loose": True,
            })
            seen_meshes.add(id(mesh))
    return placements


def _owner_placement(scene, item, placements):
    direct = getattr(item, "mesh", None)
    if direct is not None and not _is_group(item):
        for placement in placements:
            if placement["mesh"] is direct:
                return placement
        return {"top": None, "placement": None, "mesh": direct,
                "matrix": None, "loose": True}
    for placement in placements:
        mesh = placement["mesh"]
        if any(item is face for face in _mesh_faces(mesh)):
            return placement
        if any(item is edge for edge in _mesh_edges(mesh)):
            return placement
        if any(item is vertex for vertex in
               list(getattr(mesh, "vertices", ()) or ())):
            return placement
    return None


def _connected_points(mesh, seed_points):
    """All points in the face/edge component touched by seed points."""
    pieces = []
    for face in _mesh_faces(mesh):
        points = _face_points(face)
        if points:
            pieces.append(points)
    for edge in _mesh_edges(mesh):
        points = _edge_points(edge)
        if points:
            pieces.append(points)
    if not pieces:
        return list(seed_points)
    by_key = {}
    for index, points in enumerate(pieces):
        for point in points:
            by_key.setdefault(_point_key(point), []).append(index)
    queue = []
    seen_pieces = set()
    component = {}
    for point in seed_points:
        component[_point_key(point)] = point
        queue.extend(by_key.get(_point_key(point), ()))
    while queue:
        index = queue.pop()
        if index in seen_pieces:
            continue
        seen_pieces.add(index)
        for point in pieces[index]:
            key = _point_key(point)
            if key not in component:
                component[key] = point
                queue.extend(by_key.get(key, ()))
    return list(component.values())


def _unit_from_movers(name, movers, points=None, blocked="",
                      group=None):
    """One separately referenced unit: own bbox, own movers, own delta.

    The selection union is only ever a target/reference; it is never
    stored on a unit and never moves units as one block.
    """
    if points is None:
        points = []
        for mesh, _vertices, matrix in movers:
            for point in _mesh_points(mesh):
                points.append(_map_point(point, matrix))
    if not points:
        return None
    if not blocked and not any(vertices for _m, vertices, _x in movers):
        return None
    lo = tuple(min(p[axis] for p in points) for axis in range(3))
    hi = tuple(max(p[axis] for p in points) for axis in range(3))
    return {
        "name": name, "lo": lo, "hi": hi, "movers": movers,
        "mesh_ids": tuple(id(mesh) for mesh, _v, _x in movers),
        "vertex_ids": tuple(
            id(vertex) for _m, vertices, _x in movers
            for vertex in vertices),
        "blocked": blocked,
        "group": group,
    }


def collect_units(scene, viewport=None, app=None):
    """Selected boxes/groups/loose pieces as rigid bounding-box units.

    A set of Group objects is read directly. Selecting a face or edge
    of a grouped box expands to that whole group; selecting a face or
    edge of a loose box expands to its connected loose component, so
    one face never tears away from the box. Returns (units, warnings).
    """
    selection = _selection_items(scene, viewport, app)
    placements = _scene_placements(scene)
    warnings = []
    units = []
    claimed_meshes = {}
    claimed_vertices = {}
    claimed_components = set()
    handled_groups = set()

    def add_group(group):
        if id(group) in handled_groups:
            return
        handled_groups.add(id(group))
        movers = []
        points = []
        blocked = ""
        group_name = str(getattr(group, "name", "") or "Group")
        for _placement, mesh, matrix in _group_placements(group):
            points.extend(_map_point(point, matrix)
                          for point in _mesh_points(mesh))
            if id(mesh) in claimed_meshes:
                # Same mesh object: its vertices cannot take two
                # different deltas. Keep this unit separately
                # referenced (own bbox/delta in the status) but do
                # not move it independently or clone native geometry
                # behind the user's back.
                blocked = (
                    "shares its mesh with %s, so it cannot move "
                    "independently" % claimed_meshes[id(mesh)])
                warnings.append(
                    "%s %s; it was not moved separately." % (
                        group_name, blocked))
                continue
            claimed_meshes[id(mesh)] = group_name
            vertices = []
            for vertex in _actual_vertices(mesh):
                if id(vertex) in claimed_vertices:
                    warnings.append(
                        "A vertex of %s is shared with %s; it moves "
                        "only with %s." % (
                            group_name, claimed_vertices[id(vertex)],
                            claimed_vertices[id(vertex)]))
                    continue
                claimed_vertices[id(vertex)] = group_name
                vertices.append(vertex)
            movers.append((mesh, vertices, matrix))
        unit = _unit_from_movers(group_name, movers, points,
                                 blocked=blocked, group=group)
        if unit is not None:
            units.append(unit)
        elif movers:
            warnings.append(
                "%s has no movable vertices." %
                (getattr(group, "name", "Group"),))

    groups = [obj for obj in selection if _is_group(obj)]
    nested = set()
    for group in groups:
        nested |= _descendant_ids(group)
    for group in groups:
        if id(group) not in nested:
            add_group(group)

    for item in selection:
        if _is_group(item):
            continue
        if _is_face(item):
            seed_points = _face_points(item)
        elif _is_edge(item):
            seed_points = _edge_points(item)
        elif _is_vertex(item):
            seed_points = [_point_tuple(item)]
        else:
            continue
        if not seed_points:
            continue
        owner = _owner_placement(scene, item, placements)
        if owner is not None and owner["top"] is not None:
            add_group(owner["top"])
            continue
        if owner is not None:
            mesh = owner["mesh"]
            component_points = _connected_points(mesh, seed_points)
            key = (id(mesh), frozenset(
                _point_key(point) for point in component_points))
            if key in claimed_components:
                continue
            claimed_components.add(key)
            if id(mesh) in claimed_meshes and \
                    claimed_meshes[id(mesh)] != "loose geometry":
                warnings.append(
                    "A selected loose piece shares a mesh already "
                    "claimed by %s; it was not moved twice." %
                    (claimed_meshes[id(mesh)],))
                continue
            claimed_meshes[id(mesh)] = "loose geometry"
            vertices = []
            for vertex in _actual_vertices(mesh, component_points):
                if id(vertex) in claimed_vertices:
                    continue
                claimed_vertices[id(vertex)] = "loose geometry"
                vertices.append(vertex)
            unit = _unit_from_movers(
                "Loose %d" % (len(units) + 1),
                [(mesh, vertices, owner["matrix"])],
                [_map_point(point, owner["matrix"])
                 for point in component_points])
            if unit is not None:
                units.append(unit)
            else:
                warnings.append(
                    "A selected loose piece has no movable vertices.")
            continue
        # Unknown owner: move the selected piece's own real endpoints.
        # Face-loop points are a last resort and are mutated via setX.
        vertices = []
        if _is_edge(item):
            vertices = _edge_vertices(item)
        elif _is_vertex(item):
            vertices = [item]
        elif _is_face(item):
            vertices = _face_point_objects(item)
        key = (None, frozenset(_point_key(p) for p in seed_points))
        if key in claimed_components:
            continue
        claimed_components.add(key)
        unit = _unit_from_movers(
            "Selected %d" % (len(units) + 1),
            [(None, vertices, None)], seed_points)
        if unit is not None:
            units.append(unit)
            warnings.append(
                "Owner mesh of a selected piece was not found; only "
                "that piece can move.")
    return units, warnings


def _format_delta(delta):
    parts = []
    for axis, name in enumerate("xyz"):
        if abs(delta[axis]) > _EPS:
            parts.append("d%s %+.6f" % (name, delta[axis]))
    return ", ".join(parts) if parts else "d 0.000000"


def delta_detail(units, deltas, actual=None):
    """Per-unit status, sorted by name: each object, its own delta."""
    rows = []
    order = sorted(range(len(units)),
                   key=lambda i: str(units[i].get("name", "")).lower())
    for index in order:
        unit = units[index]
        delta = actual[index] if actual is not None else deltas[index]
        row = "%s %s" % (unit.get("name", "Unit"),
                         _format_delta(delta))
        if unit.get("blocked") and any(
                abs(value) > _EPS for value in deltas[index]):
            row += " (not moved: %s)" % unit["blocked"]
        rows.append(row)
    return "; ".join(rows)


# ---------------------------------------------------------------------------
# Applying deltas as one undo step.
# ---------------------------------------------------------------------------

def _move_vertex(vertex, delta):
    point = _point_tuple(vertex)
    if point is None:
        return False
    moved = tuple(point[axis] + delta[axis] for axis in range(3))
    # A QVector3D point itself.
    if hasattr(vertex, "setX") and hasattr(vertex, "x"):
        try:
            vertex.setX(moved[0])
            vertex.setY(moved[1])
            vertex.setZ(moved[2])
            return True
        except Exception:
            pass
    pos = getattr(vertex, "position", None)
    if pos is not None and hasattr(pos, "setX"):
        try:
            pos.setX(moved[0])
            pos.setY(moved[1])
            pos.setZ(moved[2])
            return True
        except Exception:
            pass
    if pos is not None:
        try:
            from PySide6.QtGui import QVector3D
            vertex.position = QVector3D(*moved)
            return True
        except Exception:
            pass
        try:
            vertex.position = moved
            return True
        except Exception:
            pass
    changed = False
    for name, value in zip(("x", "y", "z"), moved):
        try:
            setattr(vertex, name, value)
            changed = True
        except Exception:
            pass
    return changed


def _call_noarg(obj, name):
    """Call obj.name() defensively; True only when it ran."""
    if obj is None:
        return False
    method = getattr(obj, name, None)
    if not callable(method):
        return False
    try:
        method()
        return True
    except Exception:
        return False


def _bump_counter(obj, name):
    if obj is None:
        return False
    try:
        value = getattr(obj, name, None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        setattr(obj, name, value + 1)
        return True
    except Exception:
        return False


def _set_dirty(obj):
    if obj is None:
        return False
    done = False
    for name in ("dirty", "_dirty", "is_dirty"):
        try:
            if hasattr(obj, name):
                setattr(obj, name, True)
                done = True
        except Exception:
            pass
    return done


def _bump_scene_versions(scene):
    """Advance the real scene counters the viewport cache keys on.

    Console evidence from IngeTrazo 0.6.6: Scene carries
    geometry_version and content_version (both 17 in the probe)
    and the bump_view / bump_shown / bump_sections / bump_clouds
    methods. There is no scene.version: incrementing that invented
    attribute, as the previous build did, left geometry_version
    unchanged, so the viewport kept its draw cache and the moved
    boxes only appeared after reopening the file. Returns the
    names that actually ran.
    """
    done = []
    if scene is None:
        return done
    for name in ("geometry_version", "content_version"):
        if _bump_counter(scene, name):
            done.append("scene." + name)
    for name in ("bump_view", "bump_shown", "bump_sections"):
        if _call_noarg(scene, name):
            done.append("scene." + name)
    return done


def _refresh_scene(viewport, scene=None, units=None, panel=None,
                   light=False):
    """Ask the host to regenerate after a native move.

    Grouped units now move through the native MoveGroupCommand,
    which carries keeps_paint=True and invalidates the host line
    drawing itself; the residual wireframes came from moving
    vertices under SnapshotMutation (keeps_paint=False) and then
    fighting its caches from outside. The refresh is therefore
    deliberately small: advance the real scene counters and call
    bump_view / bump_shown / bump_sections, then
    notify_scene_changed and the plain Qt update/repaint. The
    conflicting cache routes tried before (reset_tiles,
    reset_document_caches, warm_edge_grid, manual
    sceneVersionChanged.emit, selection reassignment) are not
    called: they rebuilt faces over the old wireframe. The light
    pass (deferred repeats, undo/redo) bumps the view and
    repaints without touching the counters. Nothing moves here.
    """
    done = []
    if scene is None and viewport is not None:
        scene = _resolved(getattr(viewport, "scene", None))
    if scene is not None:
        if light:
            for name in ("bump_view", "bump_shown"):
                if _call_noarg(scene, name):
                    done.append("scene." + name)
        else:
            done.extend(_bump_scene_versions(scene))
    if viewport is not None:
        if _call_noarg(viewport, "notify_scene_changed"):
            done.append("viewport.notify_scene_changed")
        for name in ("update", "repaint"):
            if _call_noarg(viewport, name):
                done.append("viewport." + name)
    if panel is not None:
        if _call_noarg(panel, "update"):
            done.append("panel.update")
        if _call_noarg(panel, "repaint"):
            done.append("panel.repaint")
    unique = []
    for name in done:
        if name not in unique:
            unique.append(name)
    return unique


def _schedule_refresh(viewport, scene=None, units=None, panel=None):
    """Refresh now and again after the event loop turns.

    A single update() inside the action click can be coalesced
    away before the host rebuilds its draw cache; the deferred
    light passes run after the click returns. Refresh only,
    never a move. Returns the names that ran immediately.
    """
    done = _refresh_scene(viewport, scene, units, panel)
    try:
        from PySide6.QtCore import QTimer
    except Exception:
        return done
    for delay in (0, 50):
        try:
            QTimer.singleShot(
                delay,
                lambda: _refresh_scene(viewport, scene, units, panel,
                                       light=True))
            done.append("deferred %d ms" % delay)
        except Exception:
            pass
    return done


def _qvector(delta):
    """Delta as the QVector3D MoveGroupCommand expects."""
    try:
        from PySide6.QtGui import QVector3D
        return QVector3D(float(delta[0]), float(delta[1]),
                         float(delta[2]))
    except Exception:
        return tuple(float(value) for value in delta)


def _apply_deltas(viewport, units, deltas):
    """Translate every unit as one undo step, natively per group.

    A grouped unit moves through the native
    MoveGroupCommand(group, QVector3D delta) -- the command the
    host itself puts on the undo stack, keeps_paint=True, so its
    line drawing is invalidated with the move and no residual
    wireframe stays at the old position. SnapshotMutation
    (keeps_paint=False) remains only for loose geometry with no
    group, one per loose mesh. Every command goes into a single
    CompoundCommand, so one Ctrl+Z undoes the whole arrangement.
    A unit blocked by a shared mesh is never moved. Returns
    (moved_units, error_message, actual_deltas, route), where
    actual_deltas is measured per unit from its own vertices
    after the command and route names the commands used.
    Without history commands the panel warns and nothing moves,
    rather than moving without undo.
    """
    zero = [(0.0, 0.0, 0.0)] * len(units)
    native = []      # (group, delta) for MoveGroupCommand
    per_mesh = {}    # loose geometry: id(mesh) -> (mesh, jobs)
    for unit, delta in zip(units, deltas):
        if all(abs(value) <= _EPS for value in delta):
            continue
        if unit.get("blocked"):
            continue
        group = unit.get("group")
        if group is not None and MoveGroupCommand is not None:
            native.append((group, delta))
            continue
        for mesh, vertices, matrix in unit["movers"]:
            if not vertices:
                continue
            local = _local_delta(delta, matrix)
            entry = per_mesh.setdefault(id(mesh), (mesh, []))
            entry[1].append((vertices, local))
    if not native and not per_mesh:
        return 0, "", zero, ""
    if viewport is None or getattr(viewport, "history", None) is None:
        return 0, "No history is available; nothing moved.", zero, ""

    watched = []
    seen = set()
    for unit, delta in zip(units, deltas):
        if all(abs(value) <= _EPS for value in delta):
            continue
        if unit.get("blocked"):
            continue
        for _mesh, vertices, _matrix in unit["movers"]:
            for vertex in vertices:
                if id(vertex) not in seen:
                    seen.add(id(vertex))
                    watched.append((vertex, _point_tuple(vertex)))
    unit_watch = []
    for unit in units:
        first = None
        matrix = None
        for _mesh, vertices, mover_matrix in unit["movers"]:
            if vertices:
                first = vertices[0]
                matrix = mover_matrix
                break
        before = _point_tuple(first) if first is not None else None
        unit_watch.append((first, matrix,
                           _map_point(before, matrix)
                           if before is not None else None))

    def mutate(current_scene, jobs):
        for vertices, local in jobs:
            for vertex in vertices:
                _move_vertex(vertex, local)
        _bump_scene_versions(current_scene)

    commands = []
    route = []
    try:
        for group, delta in native:
            commands.append(MoveGroupCommand(group, _qvector(delta)))
        if native:
            route.append("MoveGroupCommand x%d" % len(native))
        if per_mesh:
            if SnapshotMutation is not None:
                for mesh, jobs in per_mesh.values():
                    commands.append(SnapshotMutation(
                        lambda sc, jobs=jobs: mutate(sc, jobs),
                        mesh=mesh))
                route.append(
                    "SnapshotMutation x%d (loose)" % len(per_mesh))
            elif SnapshotImport is not None:
                all_jobs = [job for _mesh, jobs in per_mesh.values()
                            for job in jobs]
                commands.append(SnapshotImport(
                    lambda sc: mutate(sc, all_jobs)))
                route.append("SnapshotImport (loose)")
            else:
                return 0, ("Core history commands are unavailable; "
                           "nothing moved."), zero, ""
        if len(commands) == 1:
            viewport.history.execute(commands[0])
        elif CompoundCommand is not None:
            viewport.history.execute(CompoundCommand(commands))
        else:
            return 0, ("CompoundCommand is unavailable; nothing "
                       "moved, so the arrangement stays one undo "
                       "step."), zero, ""
    except Exception as error:
        return 0, "Could not arrange: %s" % (error,), zero, ""
    if getattr(viewport.history, "last_error", None):
        return 0, "Could not arrange. See the IngeTrazo error log.", zero, ""
    if watched and not any(
            _point_tuple(vertex) != before
            for vertex, before in watched):
        return 0, ("History accepted the command but no vertex "
                   "moved; nothing was arranged."), zero, ""
    actual = []
    really_moved = 0
    for index, (vertex, matrix, before) in enumerate(unit_watch):
        after = _point_tuple(vertex) if vertex is not None else None
        if after is not None:
            after = _map_point(after, matrix)
        if before is None or after is None:
            actual.append((0.0, 0.0, 0.0))
        else:
            delta = tuple(after[axis] - before[axis]
                          for axis in range(3))
            actual.append(delta)
            if any(abs(value) > _EPS for value in delta):
                really_moved += 1
    return really_moved, "", actual, " + ".join(route)


# ---------------------------------------------------------------------------
# Panel and tool registration.
# ---------------------------------------------------------------------------

try:
    from tools.base import Tool
except Exception:  # outside IngeTrazo: keep the module importable
    Tool = object

_APP = None
_PANEL = None


class Arrange3DTool(Tool):
    name = PLUGIN_NAME
    description = "Align, distribute, gather and rearrange in 3D."
    uses_snap = False

    def __init__(self):
        pass

    def on_activate(self, viewport):
        if _APP is not None and _PANEL is not None:
            try:
                _APP.show_panel(_PANEL)
            except Exception:
                pass


def _build_panel(app):
    from PySide6.QtWidgets import (
        QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
        QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox,
        QVBoxLayout, QWidget,
    )

    panel = QWidget()
    panel.setWindowTitle(PLUGIN_NAME)
    root = QVBoxLayout(panel)
    root.setContentsMargins(8, 8, 8, 8)
    root.setSpacing(6)

    status = QLabel(
        "Select the objects, choose an operation, then click "
        "Align, Distribute, Gather or Rearrange.")
    status.setWordWrap(True)
    root.addWidget(status)

    def section_execute(label):
        button = QPushButton(label)
        button.setMinimumHeight(34)
        button.setStyleSheet(
            "font-size: 15px; font-weight: bold; padding: 6px;")
        return button

    def combo(items):
        widget = QComboBox()
        widget.addItems(list(items))
        return widget

    def spin(low, high, value, step=1):
        widget = QSpinBox()
        widget.setRange(low, high)
        widget.setSingleStep(step)
        widget.setValue(value)
        return widget

    # Align -------------------------------------------------------------
    align_box = QGroupBox()
    align_form = QFormLayout(align_box)
    reference = combo(REFERENCES)
    align_form.addRow("Reference", reference)
    align_buttons = {}
    for axis, axis_name in enumerate(("X", "Y", "Z")):
        row = QHBoxLayout()
        for where, label in (("min", "Min"), ("centre", "Centre"),
                             ("max", "Max")):
            button = QPushButton("%s %s" % (axis_name, label))
            row.addWidget(button)
            align_buttons[(axis, where)] = button
        align_form.addRow(axis_name, row)
    align_execute = section_execute("Align")
    align_form.addRow("", align_execute)
    root.addWidget(align_box)

    # Distribute --------------------------------------------------------
    distribute_box = QGroupBox()
    distribute_form = QFormLayout(distribute_box)
    distribute_mode = combo(DISTRIBUTE_MODES)
    distribute_form.addRow("Mode", distribute_mode)
    distribute_row = QHBoxLayout()
    distribute_buttons = {}
    for axis, axis_name in enumerate(("X", "Y", "Z")):
        button = QPushButton(axis_name)
        distribute_row.addWidget(button)
        distribute_buttons[axis] = button
    distribute_form.addRow("Along", distribute_row)
    distribute_execute = section_execute("Distribute")
    distribute_form.addRow("", distribute_execute)
    root.addWidget(distribute_box)

    # Gather ------------------------------------------------------------
    gather_box = QGroupBox()
    gather_form = QFormLayout(gather_box)
    gather_plane = combo(PLANES)
    gather_form.addRow("Plane", gather_plane)
    gather_layout = combo(GATHER_LAYOUTS)
    gather_form.addRow("Layout", gather_layout)
    gather_order = combo(GATHER_ORDERS)
    gather_form.addRow("Order", gather_order)
    gap = QDoubleSpinBox()
    gap.setRange(0.0, 1000.0)
    gap.setDecimals(3)
    gap.setSingleStep(0.05)
    gap.setValue(DEFAULT_SETTINGS["gap"])
    gather_form.addRow("Gap", gap)
    columns = spin(0, 1000, DEFAULT_SETTINGS["columns"])
    columns.setSpecialValueText("Auto")
    gather_form.addRow("Columns", columns)
    gather_execute = section_execute("Gather")
    gather_form.addRow("", gather_execute)
    root.addWidget(gather_box)

    # Rearrange ---------------------------------------------------------
    rearrange_box = QGroupBox()
    rearrange_form = QFormLayout(rearrange_box)
    exchange_row = QHBoxLayout()
    pairs_button = QPushButton("Exchange pairs")
    cycle_button = QPushButton("Cycle")
    reverse_button = QPushButton("Reverse order")
    for button in (pairs_button, cycle_button, reverse_button):
        exchange_row.addWidget(button)
    rearrange_form.addRow("Exchange", exchange_row)
    seed = spin(-1000000, 1000000, DEFAULT_SETTINGS["seed"])
    shuffle_button = QPushButton("Shuffle")
    shuffle_row = QHBoxLayout()
    shuffle_row.addWidget(seed)
    shuffle_row.addWidget(shuffle_button)
    rearrange_form.addRow("Seed", shuffle_row)
    grid_button = QPushButton("Grid")
    rearrange_form.addRow("3D grid", grid_button)
    circle_plane = combo(PLANES)
    circle_button = QPushButton("Circle")
    helix_button = QPushButton("Helix")
    circle_row = QHBoxLayout()
    circle_row.addWidget(circle_plane)
    circle_row.addWidget(circle_button)
    circle_row.addWidget(helix_button)
    rearrange_form.addRow("Ring", circle_row)
    rearrange_execute = section_execute("Rearrange")
    rearrange_form.addRow("", rearrange_execute)
    root.addWidget(rearrange_box)

    for button in (list(align_buttons.values())
                   + list(distribute_buttons.values())
                   + [pairs_button, cycle_button,
                      reverse_button, shuffle_button, grid_button,
                      circle_button, helix_button]):
        button.setCheckable(True)

    note = QLabel(
        "Units move by bounding box and are never deformed. "
        "Moving a component moves all its copies.")
    note.setWordWrap(True)
    root.addWidget(note)

    settings_row = QHBoxLayout()
    save_button = QPushButton("Save settings")
    export_button = QPushButton("Export settings...")
    import_button = QPushButton("Import settings...")
    for button in (save_button, export_button, import_button):
        settings_row.addWidget(button)
    root.addLayout(settings_row)
    root.addStretch(1)

    def current_settings():
        return _clean_settings({
            "reference": reference.currentText(),
            "distribute_mode": distribute_mode.currentText(),
            "gather_plane": gather_plane.currentText(),
            "gather_layout": gather_layout.currentText(),
            "gather_order": gather_order.currentText(),
            "gap": gap.value(),
            "columns": columns.value(),
            "seed": seed.value(),
            "circle_plane": circle_plane.currentText(),
        })

    def apply_settings(settings):
        settings = _clean_settings(settings)
        reference.setCurrentText(settings["reference"])
        distribute_mode.setCurrentText(settings["distribute_mode"])
        gather_plane.setCurrentText(settings["gather_plane"])
        gather_layout.setCurrentText(settings["gather_layout"])
        gather_order.setCurrentText(settings["gather_order"])
        gap.setValue(settings["gap"])
        columns.setValue(settings["columns"])
        seed.setValue(settings["seed"])
        circle_plane.setCurrentText(settings["circle_plane"])

    def active_viewport():
        """Viewport of the active document, not a stale app viewport."""
        sources = [app, _resolved(getattr(app, "window", None)),
                   _resolved(getattr(app, "viewport", None))]
        for source in sources:
            if source is None:
                continue
            document = _resolved(getattr(source, "active_document", None))
            viewport = _resolved(getattr(document, "viewport", None))
            if viewport is not None and _resolved(
                    getattr(viewport, "scene", None)) is not None:
                return viewport
        return _resolved(getattr(app, "viewport", None))

    def scene():
        viewport = active_viewport()
        current = _resolved(getattr(viewport, "scene", None))
        if current is None:
            current = _resolved(getattr(viewport, "model", None))
        if current is None:
            current = _resolved(getattr(app, "scene", None))
        return current

    _undo_refresh_installed = set()

    def _install_undo_refresh(viewport, current_scene, panel_widget):
        """Refresh after Ctrl+Z / Ctrl+Y too, once per viewport.

        Undo restores the vertices through the same in-place
        route, so it can leave the same stale draw cache. The
        filter only schedules a refresh after the key press and
        never consumes the event.
        """
        if viewport is None or id(viewport) in _undo_refresh_installed:
            return
        _undo_refresh_installed.add(id(viewport))
        history = getattr(viewport, "history", None)
        for name in ("changed", "stack_changed", "index_changed",
                     "history_changed", "undo_stack_changed"):
            signal = getattr(history, name, None)
            connect = getattr(signal, "connect", None)
            if callable(connect):
                try:
                    connect(lambda *_args: _schedule_refresh(
                        viewport, current_scene, None, panel_widget))
                except Exception:
                    pass
        try:
            from PySide6.QtCore import QObject

            class _UndoRefreshFilter(QObject):
                def eventFilter(self, watched, event):
                    try:
                        # QEvent.Type.KeyPress == 6; Z == 90, Y == 89;
                        # Qt.KeyboardModifier.ControlModifier.
                        if (int(event.type()) == 6
                                and int(event.key()) in (89, 90)
                                and int(event.modifiers())
                                & 0x04000000):
                            _schedule_refresh(
                                viewport, current_scene, None,
                                panel_widget)
                    except Exception:
                        pass
                    return False

            refresh_filter = _UndoRefreshFilter(panel_widget)
            panel_widget._arrange_undo_refresh_filter = refresh_filter
            for target in (viewport,):
                install = getattr(target, "installEventFilter", None)
                if callable(install):
                    install(refresh_filter)
        except Exception:
            pass

    def run(label, make_deltas, minimum=2, note_kind=None):
        try:
            viewport = active_viewport()
            current_scene = scene()
            if viewport is None or current_scene is None:
                status.setText("No viewport available; nothing moved.")
                return
            units, warnings = collect_units(
                current_scene, viewport, app)
            if len(units) < minimum:
                message = (
                    "%s needs at least %d selected objects; found %d "
                    "(%s)." % (
                        label, minimum, len(units),
                        _selection_summary(
                            current_scene, viewport, app)))
                if warnings:
                    message += " " + " ".join(warnings)
                status.setText(message)
                return
            deltas = make_deltas(units)
            if all(all(abs(value) <= _EPS for value in delta)
                   for delta in deltas):
                message = (
                    "%s: already in place; 0 of %d units moved. %s"
                    % (label, len(units),
                       delta_detail(units, deltas)))
                if note_kind:
                    note = rearrange_note(units, deltas, note_kind)
                    if note:
                        message += " " + note
                status.setText(message)
                return
            moved, error, actual, route = _apply_deltas(
                viewport, units, deltas)
            if error:
                QMessageBox.warning(panel, PLUGIN_NAME, error)
                status.setText(error)
                return
            refreshed = _schedule_refresh(
                viewport, current_scene, units, panel)
            _install_undo_refresh(viewport, current_scene, panel)
            message = "%s: %d of %d units moved. %s" % (
                label, moved, len(units),
                delta_detail(units, deltas, actual))
            if note_kind:
                note = rearrange_note(units, deltas, note_kind)
                if note:
                    message += " " + note
            if warnings:
                message += " " + " ".join(warnings)
            if route:
                message += " Moved via %s, one undo step." % route
            message += " Scene refresh requested (%s)." % (
                ", ".join(refreshed) if refreshed else "none available")
            status.setText(message)
            flash = getattr(viewport, "flash_status", None)
            if callable(flash):
                try:
                    flash(message)
                except Exception:
                    pass
        except Exception as error:
            message = "%s failed; nothing moved: %s" % (label, error)
            status.setText(message)
            try:
                QMessageBox.warning(panel, PLUGIN_NAME, message)
            except Exception:
                pass

    # Operation buttons only choose, within their own block; the
    # action button below that block, named Align, Distribute,
    # Gather or Rearrange, applies its chosen operation with the
    # panel settings as they are at click time. There is no
    # general execute button: each block remembers its own choice.
    section_operations = {
        "align": {"kind": "align", "axis": 0, "where": "min",
                  "label": "Align X min"},
        "distribute": {"kind": "distribute", "axis": 0,
                       "label": "Distribute X"},
        "gather": {"kind": "gather", "label": "Gather"},
        "rearrange": {"kind": "exchange", "mode": "pairs",
                      "label": "Exchange pairs"},
    }
    operation_buttons = {name: {} for name in section_operations}

    def choose_operation(section, kind, label, button=None, **params):
        operation = section_operations[section]
        operation.clear()
        operation.update(kind=kind, label=label, **params)
        for other in operation_buttons[section].values():
            other.setChecked(other is button)
        status.setText(
            "Operation chosen: %s. Select the objects, then click %s."
            % (label, section.capitalize()))

    def execute_section(section):
        operation = section_operations[section]
        kind = operation["kind"]
        label = operation["label"]
        if kind == "align":
            axis = operation["axis"]
            where = operation["where"]
            run(label, lambda units: align_deltas(
                units, axis, where, reference.currentText()))
        elif kind == "distribute":
            axis = operation["axis"]
            run(label, lambda units: distribute_deltas(
                units, axis, distribute_mode.currentText()), minimum=3)
        elif kind == "gather":
            run(label, lambda units: gather_deltas(
                units, gather_plane.currentText(),
                gather_layout.currentText(), gap.value(),
                columns.value(), gather_order.currentText()))
        elif kind == "exchange":
            mode = operation["mode"]
            run(label, lambda units: exchange_deltas(
                units, mode, seed.value()), note_kind="exchange")
        elif kind == "grid":
            run(label, lambda units: grid_deltas(
                units, gap.value(), columns.value()),
                note_kind="grid")
        elif kind == "circle":
            run(label, lambda units: circle_deltas(
                units, circle_plane.currentText(), gap.value()),
                note_kind="circle")
        elif kind == "helix":
            run(label, lambda units: circle_deltas(
                units, circle_plane.currentText(), gap.value(),
                helix=True), note_kind="helix")

    def register(button, section, kind, label, **params):
        operation_buttons[section][id(button)] = button
        button.clicked.connect(
            lambda _checked=False, b=button, sec=section, k=kind,
            l=label, p=dict(params): choose_operation(
                sec, k, l, b, **p))

    for (axis, where), button in align_buttons.items():
        register(button, "align", "align",
                 "Align %s %s" % ("XYZ"[axis], where),
                 axis=axis, where=where)
    for axis, button in distribute_buttons.items():
        register(button, "distribute", "distribute",
                 "Distribute %s" % "XYZ"[axis], axis=axis)
    register(pairs_button, "rearrange", "exchange",
             "Exchange pairs", mode="pairs")
    register(cycle_button, "rearrange", "exchange",
             "Cycle", mode="cycle")
    register(reverse_button, "rearrange", "exchange",
             "Reverse order", mode="reverse")
    register(shuffle_button, "rearrange", "exchange",
             "Shuffle", mode="shuffle")
    register(grid_button, "rearrange", "grid", "Grid")
    register(circle_button, "rearrange", "circle", "Circle")
    register(helix_button, "rearrange", "helix", "Helix")
    align_buttons[(0, "min")].setChecked(True)
    distribute_buttons[0].setChecked(True)
    pairs_button.setChecked(True)
    execute_buttons = {
        "align": align_execute,
        "distribute": distribute_execute,
        "gather": gather_execute,
        "rearrange": rearrange_execute,
    }
    for section_name, button in execute_buttons.items():
        button.clicked.connect(
            lambda _checked=False, sec=section_name:
            execute_section(sec))

    def load_saved_settings(force=False):
        current_scene = scene()
        plugin_data = getattr(current_scene, "plugin_data", None)
        if isinstance(plugin_data, dict):
            carrier = plugin_data.get(SETTINGS_KEY)
            if isinstance(carrier, dict) and isinstance(
                    carrier.get("settings"), dict):
                try:
                    apply_settings(carrier["settings"])
                    return
                except ValueError:
                    pass
        if force:
            apply_settings(DEFAULT_SETTINGS)

    def save_settings():
        current_scene = scene()
        plugin_data = getattr(current_scene, "plugin_data", None)
        if not isinstance(plugin_data, dict):
            status.setText("This file cannot store settings.")
            return
        carrier = plugin_data.get(SETTINGS_KEY)
        if not isinstance(carrier, dict):
            carrier = {}
            plugin_data[SETTINGS_KEY] = carrier
        carrier["settings"] = current_settings()
        status.setText(
            "Settings saved in this file. Save the file to keep them.")

    def export_settings():
        path, _filter = QFileDialog.getSaveFileName(
            panel, "Export arrange settings", "arrange_settings.json",
            "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="ascii") as handle:
                json.dump(current_settings(), handle, indent=2,
                          sort_keys=True)
                handle.write("\n")
        except Exception as error:
            QMessageBox.warning(panel, PLUGIN_NAME, str(error))
            return
        status.setText("Settings exported.")

    def import_settings():
        path, _filter = QFileDialog.getOpenFileName(
            panel, "Import arrange settings", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if not isinstance(raw, dict):
                raise ValueError("Settings must be a JSON object.")
            settings = _clean_settings(raw)
        except Exception as error:
            QMessageBox.warning(
                panel, PLUGIN_NAME,
                "Import refused; settings unchanged. %s" % error)
            return
        apply_settings(settings)
        status.setText("Settings imported.")

    save_button.clicked.connect(lambda _checked=False: save_settings())
    export_button.clicked.connect(lambda _checked=False: export_settings())
    import_button.clicked.connect(lambda _checked=False: import_settings())

    panel.refresh = lambda *_args: load_saved_settings()
    panel.execute_buttons = execute_buttons
    panel.status_label = status
    panel.execute_section = execute_section
    panel.section_operations = lambda: {
        name: dict(operation)
        for name, operation in section_operations.items()}
    panel.arrange_settings = current_settings
    panel.apply_arrange_settings = apply_settings
    load_saved_settings(force=True)
    return panel


def setup(app):
    global _APP, _PANEL
    _APP = app
    panel = _build_panel(app)
    _PANEL = panel
    dock = None
    for attempt in (
        lambda: app.add_panel(PLUGIN_NAME, panel),
        lambda: app.add_panel(PLUGIN_NAME, panel, name=PLUGIN_ID),
    ):
        try:
            dock = attempt()
            break
        except Exception:
            continue
    if dock is None:
        raise RuntimeError("Could not create the Arrange 3D panel.")
    _PANEL = dock
    try:
        app.add_menu_action(
            PLUGIN_NAME + "...",
            lambda _checked=False, d=dock: app.show_panel(d),
            tip="Align, distribute, gather and rearrange in 3D.",
        )
    except Exception:
        pass
    return dock
