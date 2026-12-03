"""Regenerate the printable Rev 3 pickup horn with cadquery-ocp 7.7.2.

Coordinates are in millimeters. The flange sits on Z=0, the horn projects
toward +Y, and +Z points down when the horn is installed. Run this file
with an optional output directory to export the STEP solid and binary STL.
"""
from argparse import ArgumentParser
from pathlib import Path
from math import sin, cos, radians, pi, sqrt, atan2
from OCP.gp import gp_Pnt, gp_Dir, gp_Ax2, gp_Vec
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.GeomAPI import GeomAPI_Interpolate
from OCP.GC import GC_MakeArcOfCircle
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.Geom import Geom_BezierCurve
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.TopAbs import TopAbs_EDGE
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_MakeFace
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse, BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.TopoDS import TopoDS
from OCP.BRepLib import BRepLib
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
from OCP.IFSelect import IFSelect_RetDone
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
pitch = radians(7)
wall = 3.1
neck = 1.85
half_width = 24.0
half_depth = 6.5
brace_radius = 5.0
usb_y = -14.4
relief_r = 10.5
usb_land_height = 0.9
seat_height = 3.0
half_spacing = 15.5
flange_t = 3.6

def cylinder(x, y, z, r, h):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), r, h).Shape()


def unify(s):
    op = ShapeUpgrade_UnifySameDomain(s, True, True, True)
    op.Build()
    return op.Shape()


def plate_wire(z):
    """Build the obround mounting face from parallel sides and two semicircles."""
    radius = half_depth
    centers = half_width - radius

    def point(x, y):
        return gp_Pnt(x, y, z)
    lt = point(-centers, radius)
    rt = point(centers, radius)
    lb = point(-centers, -radius)
    rb = point(centers, -radius)
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(lb, rb).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(rb, point(half_width, 0), rt).Value()).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(rt, lt).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(lt, point(-half_width, 0), lb).Value()).Edge())
    assert wire.IsDone() and wire.Wire().Closed()
    return wire.Wire()


def flange(z, thickness, aperture):
    """Extrude the flange perimeter and cut the screw and throat openings."""
    plate = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(plate_wire(z)).Face(), gp_Vec(0, 0, thickness)).Shape()
    for x in [-half_spacing, half_spacing]:
        plate = BRepAlgoAPI_Cut(plate, cylinder(x, 0, z - 0.1, 1.4, thickness + 0.2)).Shape()
    return unify(BRepAlgoAPI_Cut(plate, cylinder(0, 0, z - 0.1, aperture, thickness + 0.2)).Shape())


def elbow_gusset():
    """Build the 6.4 mm wide brace with a quarter-round downward sweep."""
    half_width_web = 3.2

    def point(y, z):
        return gp_Pnt(-half_width_web, y, z)
    start_y = half_depth
    start_z = 0.18
    radius = brace_radius
    end_y = start_y + radius
    end_z = start_z + radius
    root = (3.05, start_z)
    start = (start_y, start_z)
    end = (end_y, end_z)
    wire = BRepBuilderAPI_MakeWire()

    def line(a, b):
        wire.Add(BRepBuilderAPI_MakeEdge(point(*a), point(*b)).Edge())
    line(root, start)
    mid = point(end_y - radius / sqrt(2), start_z + radius / sqrt(2))
    arc = GC_MakeArcOfCircle(point(*start), mid, point(*end)).Value()
    wire.Add(BRepBuilderAPI_MakeEdge(arc).Edge())
    poles = TColgp_Array1OfPnt(1, 4)
    for (i, pos) in enumerate([end, (14.2, end_z), (16.0, 5.85), (19.0, 5.95)], 1):
        poles.SetValue(i, point(*pos))
    wire.Add(BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge())
    outline = [(19.0, 5.95), (18.7, 7.1), (6.3, 7.1), (3.05, 4.05), root]
    for (a, b) in zip(outline, outline[1:]):
        line(a, b)
    web = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire.Wire()).Face(), gp_Vec(2 * half_width_web, 0, 0)).Shape()
    fillet = BRepFilletAPI_MakeFillet(web)
    edges = TopExp_Explorer(web, TopAbs_EDGE)
    used = []
    while edges.More():
        edge = TopoDS.Edge_s(edges.Current())
        edges.Next()
        bbox = bounds(edge)
        if abs(bbox[1] - start_y) < 0.0001 and abs(bbox[4] - end_y) < 0.0001 and (bbox[3] - bbox[0] < 0.0001):
            if not any((edge.IsSame(previous) for previous in used)):
                used.append(edge)
                fillet.Add(1.05, edge)
    assert len(used) == 2
    fillet.Build()
    assert fillet.IsDone()
    return fillet.Shape()


def curve(points):
    """Fit a closed periodic B-spline through the section points."""
    array = TColgp_HArray1OfPnt(1, len(points))
    for (i, p) in enumerate(points, 1):
        array.SetValue(i, gp_Pnt(*p))
    fit = GeomAPI_Interpolate(array, True, 1e-08)
    fit.Perform()
    return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(fit.Curve()).Edge()).Wire()


def section(y, z, angle, rx, rv, bell, offset, lip=0):
    """Form a fluted oval with a projecting upper bill and shorter lower lip."""
    pts = []
    for i in range(72):
        phi = 2 * pi * i / 72
        (c, s) = (cos(phi), sin(phi))
        flute = 1 + 0.058 * bell * cos(6 * (phi - pi / 2))
        x = (rx + offset) * c * flute
        v = (rv + offset) * s * flute
        brow = max(0, -s) ** 4
        lower = max(0, s) ** 4
        forward = bell * (8.6 * brow + 2.4 * lower) + lip
        downturn = 1.1 * bell * brow
        pts.append((x, y + forward * cos(angle) - v * sin(angle), z + forward * sin(angle) + v * cos(angle) + downturn))
    return curve(pts)


def bend(frac, offset):
    """Cross-section of the 83 degree elbow from the mic port toward the bell."""
    a = (pi / 2 - pitch) * frac
    (y, z) = (7 * (1 - cos(a)), 3.2 + 7 * sin(a))
    return section(y, z, pi / 2 - a, neck + 0.76 * frac ** 2, neck + 0.54 * frac ** 2, 0, offset)


def bell(t, offset, lip=0):
    """Flare from the narrow elbow into the outward-facing mouth."""
    a = pi / 2 - pitch
    y = 7 * (1 - cos(a)) + 21.0 * t * cos(pitch)
    z = 3.2 + 7 * sin(a) + 21.0 * t * sin(pitch)
    return section(y, z, pitch, neck + 0.76 + 0.72 * t + 10.25 * t ** 1.7, neck + 0.54 + 0.5 * t + 4.45 * t ** 1.6, t * t, offset, lip)


def surface(rows):
    loft = BRepOffsetAPI_ThruSections(False, False, 1e-06)
    loft.CheckCompatibility(False)
    loft.SetMaxDegree(3)
    for row in rows:
        loft.AddWire(row)
    loft.Build()
    assert loft.IsDone()
    return loft.Shape()


def solid_from(surfaces):
    """Sew inner skin, outer skin, rounded mouth and root into a single solid."""
    sewing = BRepBuilderAPI_Sewing(1e-05)
    for s in surfaces:
        sewing.Add(s)
    sewing.Perform()
    assert sewing.NbFreeEdges() == 0, (sewing.NbFreeEdges(), sewing.NbMultipleEdges())
    shell = TopoDS.Shell_s(sewing.SewedShape())
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    assert BRepLib.OrientClosedSolid_s(solid)
    assert BRepCheck_Analyzer(solid).IsValid()
    return solid


def horn():
    """Assemble the thick shell, relieved mounting flange and external web."""
    skins = []
    for offset in [0, wall]:
        start = section(0, 0, pi / 2, neck, neck, 0, offset)
        skins.extend([surface([start, bend(0, offset)]), surface([bend(t / 8, offset) for t in range(9)]), surface([bell(t / 12, offset) for t in range(13)])])
    skins.append(surface([section(0, 0, pi / 2, neck, neck, 0, k) for k in [0, wall]]))
    skins.append(surface([bell(1, wall * (1 + cos(i * pi / 8)) / 2, wall * 0.5 * sin(i * pi / 8)) for i in range(9)]))
    hollow = solid_from(skins)
    shell = hollow
    plate = flange(0, flange_t, 2.65)
    for x in [-half_spacing, half_spacing]:
        plate = BRepAlgoAPI_Cut(plate, cylinder(x, 0, seat_height, 3.2, 2)).Shape()
    base = unify(BRepAlgoAPI_Fuse(shell, plate).Shape())
    base = unify(BRepAlgoAPI_Cut(base, cylinder(0, usb_y, usb_land_height, relief_r, 40)).Shape())
    web = elbow_gusset()
    part = unify(BRepAlgoAPI_Fuse(base, web).Shape())
    exp = TopExp_Explorer(part, TopAbs_SOLID)
    assert exp.More()
    part = exp.Current()
    exp.Next()
    assert not exp.More() and BRepCheck_Analyzer(part).IsValid()
    return part


def bounds(s):
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(s, b, False, False)
    return b.Get()


def write_step(s, path):
    writer = STEPControl_Writer()
    assert writer.Transfer(s, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, nargs='?', default=Path(__file__).resolve().parent)
    output = parser.parse_args().directory
    output.mkdir(parents=True, exist_ok=True)
    body = horn()
    write_step(body, output / 'Beak-horn-R3.step')
    BRepMesh_IncrementalMesh(body, 0.025, False, 0.11, True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    assert writer.Write(body, str(output / 'Beak-horn-R3-mm.stl'))
