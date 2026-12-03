"""Regenerate the printable Rev 2 pickup horn with cadquery-ocp 7.7.2.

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
corner_r = 3.0
usb_y = -14.4
relief_r = 10.5
blend_r = 1.5
seat_height = 2.6
half_spacing = 9.0
flange_t = 3.6

def cylinder(x, y, z, r, h):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), r, h).Shape()


def unify(s):
    op = ShapeUpgrade_UnifySameDomain(s, True, True, True)
    op.Build()
    return op.Shape()


def plate_wire(z):
    """Rounded flange perimeter with tangent blends into the USB relief."""
    d = half_depth
    w = half_width
    r = corner_r
    R = relief_r
    b = blend_r
    cy = -d + b
    cx = sqrt((R + b) ** 2 - (cy - usb_y) ** 2)
    theta = atan2(cy - usb_y, cx)
    segments = []

    def xy(pt):
        return gp_Pnt(pt[0], pt[1], z)

    def line(one, two):
        segments.append(BRepBuilderAPI_MakeEdge(xy(one), xy(two)).Edge())

    def arc(x, y, r, a1, a2):

        def point(a):
            return xy((x + r * cos(a), y + r * sin(a)))
        geom = GC_MakeArcOfCircle(point(a1), point((a1 + a2) / 2), point(a2)).Value()
        segments.append(BRepBuilderAPI_MakeEdge(geom).Edge())
    line((-w + r, -d), (-cx, -d))
    arc(-cx, cy, b, -pi / 2, -theta)
    arc(0, usb_y, R, pi - theta, theta)
    arc(cx, cy, b, theta - pi, -pi / 2)
    line((cx, -d), (w - r, -d))
    arc(w - r, -d + r, r, -pi / 2, 0)
    line((w, -d + r), (w, d - r))
    arc(w - r, d - r, r, 0, pi / 2)
    line((w - r, d), (-w + r, d))
    arc(-w + r, d - r, r, pi / 2, pi)
    line((-w, d - r), (-w, -d + r))
    arc(-w + r, -d + r, r, pi, 3 * pi / 2)
    wire = BRepBuilderAPI_MakeWire()
    for e in segments:
        wire.Add(e)
    assert wire.IsDone() and wire.Wire().Closed()
    return wire.Wire()


def flange(z, thickness, aperture):
    """Extrude the flange perimeter and cut the screw and throat openings."""
    plate = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(plate_wire(z)).Face(), gp_Vec(0, 0, thickness)).Shape()
    for x in [-half_spacing, half_spacing]:
        plate = BRepAlgoAPI_Cut(plate, cylinder(x, 0, z - 0.1, 1.4, thickness + 0.2)).Shape()
    return unify(BRepAlgoAPI_Cut(plate, cylinder(0, 0, z - 0.1, aperture, thickness + 0.2)).Shape())


def elbow_gusset():
    """Extrude and round the 4.8 mm external web on the concave side of the bend."""
    x = -2.4

    def point(y, z):
        return gp_Pnt(x, y, z)
    pts = [(3.05, 1.15), (5.6, 1.15)]
    wire = BRepBuilderAPI_MakeWire()

    def line(a, b):
        wire.Add(BRepBuilderAPI_MakeEdge(point(*a), point(*b)).Edge())
    line(*pts)
    controls = [pts[-1], (9.7, 1.15), (14.8, 5.1), (21.0, 5.4)]
    poles = TColgp_Array1OfPnt(1, len(controls))
    for (i, pt) in enumerate(controls, 1):
        poles.SetValue(i, point(*pt))
    wire.Add(BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge())
    boundary = [controls[-1], (20.2, 7.05), (6.4, 7.05), (3.05, 4.05), pts[0]]
    for (a, b) in zip(boundary, boundary[1:]):
        line(a, b)
    web = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire.Wire()).Face(), gp_Vec(4.8, 0, 0)).Shape()
    fillet = BRepFilletAPI_MakeFillet(web)
    edges = TopExp_Explorer(web, TopAbs_EDGE)
    seen = []
    while edges.More():
        e = TopoDS.Edge_s(edges.Current())
        edges.Next()
        box = bounds(e)
        if box[1] < 5.61 and box[1] > 5.59 and (box[4] > 20.99) and (box[3] - box[0] < 0.001) and (not any((e.IsSame(o) for o in seen))):
            seen.append(e)
            fillet.Add(0.75, e)
    assert len(seen) == 2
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
    shell = BRepAlgoAPI_Cut(hollow, cylinder(0, usb_y, -1, relief_r, 40)).Shape()
    plate = flange(0, flange_t, 2.65)
    for x in [-half_spacing, half_spacing]:
        plate = BRepAlgoAPI_Cut(plate, cylinder(x, 0, seat_height, 3.2, 2)).Shape()
    base = unify(BRepAlgoAPI_Fuse(shell, plate).Shape())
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
    write_step(body, output / 'Beak-horn-R2.step')
    BRepMesh_IncrementalMesh(body, 0.025, False, 0.11, True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    assert writer.Write(body, str(output / 'Beak-horn-R2-mm.stl'))
