"""Millimetre B-reps of the R5 left- and right-jamb horns. Uses CadQuery's OCP binding."""
from pathlib import Path
from math import sin, cos, radians, pi, sqrt
from OCP.gp import gp_Pnt, gp_Vec, gp_Dir, gp_Ax2, gp_Trsf
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.GeomAPI import GeomAPI_Interpolate
from OCP.GC import GC_MakeArcOfCircle
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Transform
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse, BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepLib import BRepLib
from OCP.TopoDS import TopoDS
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_SOLID
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString as ES
from OCP.TDataStd import TDataStd_Name
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ColorGen
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.IFSelect import IFSelect_RetDone
YAW = radians(50)
LAST_YAW = radians(-60)
ROOT_RADIUS = 9.0
PLATE = 4.2
ROOT_END = PLATE + ROOT_RADIUS
ELBOW = 10.9
SWING = 19.5
BELL_LENGTH = 26.0
FLUTE = 0.059
TAU = 2 * pi

def lerp(a, b, t):
    return a + (b - a) * t

def smooth(t):
    return t * t * (3 - 2 * t)

def center(stage, t):
    """Return a centerline point in local flange coordinates. Positive Z is installed down, and positive Y faces the display."""
    if stage == 'root':
        return (0, 1.7 * smooth(min(1, max(t, 0) / ROOT_END)), t)
    if stage == 'elbow':
        a = t * pi / 2
        return (ELBOW * (1 - cos(a)) * cos(YAW), 1.7 + ELBOW * (1 - cos(a)) * sin(YAW), ROOT_END + ELBOW * sin(a))
    (x, y, z) = center('elbow', 1)
    a = lerp(YAW, LAST_YAW, t if stage == 'swing' else 1)
    x += SWING * (sin(YAW) - sin(a))
    y += SWING * (cos(a) - cos(YAW))
    if stage == 'bell':
        x += t * BELL_LENGTH * cos(a)
        y += t * BELL_LENGTH * sin(a)
    return (x, y, z)

def hermite_radius(t, length, start, finish, initial_slope, final_slope):
    """Cubic radius in mm with specified rates of opening per mm of centerline."""
    chord = finish - start
    local_start = length * initial_slope
    local_finish = length * final_slope
    return start + t * (local_start + t * (
        3 * chord - 2 * local_start - local_finish
        + t * (local_start + local_finish - 2 * chord)
    ))


def bore(stage, t):
    """Open the airway through both turns, with matching slopes at each joint."""
    if stage == 'root':
        if t <= PLATE:
            return hermite_radius(max(t, 0) / PLATE, PLATE, 1.86, 2.0, 0, 0.055)
        return hermite_radius((t - PLATE) / ROOT_RADIUS, ROOT_RADIUS, 2.0, 2.9, 0.055, 0.105)
    if stage == 'elbow':
        return hermite_radius(t, ELBOW * pi / 2, 2.9, 4.5, 0.105, 0.108)
    if stage == 'swing':
        return hermite_radius(t, SWING * (YAW - LAST_YAW), 4.5, 9.0, 0.108, 0.16)
    return hermite_radius(t, BELL_LENGTH, 9.0, 18.99, 0.16, 0.71)


def radial(stage, t, phi, outer):
    """Evaluate the fluted wall, saddle, petal seams and two rounded ferrule bands at one station."""
    inner = bore(stage, t)
    if stage == 'root':
        if not outer:
            return inner
        base = 6.35
        s = abs(sin(phi + YAW + pi / 2))
        allowance = 6.43 / max(s, 0.01) - base
        delta = max(0, min(ROOT_RADIUS, allowance))
        h = min(ROOT_RADIUS, max(0, t - PLATE))
        return base + delta * (1 - sqrt(max(0, 2 * h / ROOT_RADIUS - (h / ROOT_RADIUS) ** 2)))
    # The turn opens in height first to leave room for the lower jamb screw's driver.
    # Both ellipse axes grow monotonically, then meet at the round bell inlet.
    if stage in ('elbow', 'swing'):
        if stage == 'elbow':
            minor = hermite_radius(t, ELBOW * pi / 2, 2.9, 4.0, 0.105, 0.026)
            heel = max(0, sin(phi)) ** 2 * sin(pi * t) ** 2
            wall = lerp(6.35 - 2.9, 3.55, smooth(t)) + 1.15 * heel
        else:
            arc = SWING * (YAW - LAST_YAW)
            transition = 0.66
            if t < transition:
                minor = hermite_radius(t / transition, arc * transition,
                                       4.0, 4.65, 0.026, 0.027)
            else:
                minor = hermite_radius((t - transition) / (1 - transition), arc * (1 - transition),
                                       4.65, 9.0, 0.027, 0.16)
            wall = lerp(3.55, 3.3, smooth(t))
        if outer:
            minor += wall
            inner += wall
        return 1 / sqrt((cos(phi) / minor) ** 2 + (sin(phi) / inner) ** 2)
    flutes = 1 + FLUTE * smooth(t) * cos(6 * (phi - pi / 2))
    petal = cos(6 * (phi - pi / 2))
    seam = (0.5 - 0.5 * petal) ** 12

    def bead(at, half_width, proud):
        a = (t * BELL_LENGTH - at) / half_width
        return 0.5 * proud * (1 + cos(pi * a)) if abs(a) < 1 else 0
    bands = bead(5.0, 1.6, 1.15) + bead(8.7, 1.05, 0.65)
    wall = lerp(3.3, 2.65, smooth(t)) + 1.05 * smooth(t) * seam + 0.54 * smooth(t) * (0.5 + 0.5 * petal) ** 6 + bands
    return (inner + (wall if outer else 0)) * flutes

def ring_points(stage, t, outer, lip=None, n=72):
    """Transport a ring normal to the acoustic centerline. The lip parameter sweeps the rolled edge from outside to inside."""
    xyz = center(stage, t)
    yaw = YAW if stage in ('root', 'elbow') else lerp(YAW, LAST_YAW, t) if stage == 'swing' else LAST_YAW
    a = 0 if stage == 'root' else t * pi / 2 if stage == 'elbow' else pi / 2
    w = (-sin(yaw), cos(yaw), 0)
    h = (-cos(yaw) * cos(a), -sin(yaw) * cos(a), sin(a))
    axis = (cos(yaw) * sin(a), sin(yaw) * sin(a), cos(a))
    pts = []
    for j in range(n):
        p = TAU * j / n
        r = radial(stage, t, p, outer)
        forward = 0.0
        if lip is not None:
            ri = radial('bell', 1, p, False)
            ro = radial('bell', 1, p, True)
            r = (ri + ro) / 2 + (ro - ri) / 2 * cos(lip)
            forward = (ro - ri) / 2 * sin(lip)
        pts.append(tuple((xyz[k] + r * (cos(p) * w[k] + sin(p) * h[k]) + forward * axis[k] for k in range(3))))
    return pts

def wire(pts):
    arr = TColgp_HArray1OfPnt(1, len(pts))
    for (i, pt) in enumerate(pts, 1):
        arr.SetValue(i, gp_Pnt(*pt))
    op = GeomAPI_Interpolate(arr, True, 1e-07)
    op.Perform()
    return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(op.Curve()).Edge()).Wire()

def skin(rings):
    op = BRepOffsetAPI_ThruSections(False, False, 1e-06)
    op.CheckCompatibility(False)
    op.SetMaxDegree(3)
    for r in rings:
        op.AddWire(wire(r))
    op.Build()
    assert op.IsDone()
    return op.Shape()

def tube():
    """Loft, sew and orient the hollow casting, including the continuous round-over at the bell."""
    faces = []
    for outer in (False, True):
        root_stations = [0, PLATE] if outer else [0, 1, 2.9, PLATE]
        faces.append(skin([ring_points('root', t, outer) for t in root_stations]))
        faces.append(skin([ring_points('root', PLATE + ROOT_RADIUS * (1 - cos(pi * i / 24)), outer) for i in range(13)]))
        faces.append(skin([ring_points('elbow', i / 12, outer) for i in range(13)]))
        for lo, hi in [(0.0, 0.66), (0.66, 1.0)]:
            faces.append(skin([ring_points('swing', lerp(lo, hi, i / 12), outer) for i in range(13)]))
        for (lo, hi, N) in [(0, 3.4, 3), (3.4, 6.6, 8), (6.6, 7.65, 2), (7.65, 9.75, 8), (9.75, BELL_LENGTH, 16)]:
            faces.append(skin([ring_points('bell', lerp(lo, hi, i / N) / BELL_LENGTH, outer) for i in range(N + 1)]))
    faces.append(skin([ring_points('root', 0, o) for o in (False, True)]))
    faces.append(skin([ring_points('bell', 1, True, i * pi / 12) for i in range(13)]))
    sew = BRepBuilderAPI_Sewing(1e-05)
    for f in faces:
        sew.Add(f)
    sew.Perform()
    assert sew.NbFreeEdges() == 0 and sew.NbMultipleEdges() == 0
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(sew.SewedShape())).Solid()
    assert BRepLib.OrientClosedSolid_s(solid) and BRepCheck_Analyzer(solid).IsValid()
    return solid

def cylinder(x, y, z, r, length):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), r, length).Shape()

def plate():
    """Use the existing 48 by 13 millimetre capsule footprint. The holes are cut after joining the saddle."""

    def pt(x, y):
        return gp_Pnt(x, y, 0)
    (a, b, c, d) = (pt(-17.5, 6.5), pt(17.5, 6.5), pt(17.5, -6.5), pt(-17.5, -6.5))
    w = BRepBuilderAPI_MakeWire()
    for edge in (BRepBuilderAPI_MakeEdge(a, b), BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(b, pt(24, 0), c).Value()), BRepBuilderAPI_MakeEdge(c, d), BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(d, pt(-24, 0), a).Value())):
        w.Add(edge.Edge())
    s = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(w.Wire()).Face(), gp_Vec(0, 0, PLATE)).Shape()
    return BRepAlgoAPI_Cut(s, cylinder(0, 0, -0.1, 2.65, PLATE + 0.2)).Shape()

def make_horn():
    """Build the left-jamb horn. The underside USB relief stops above the gasket land."""
    s = BRepAlgoAPI_Fuse(tube(), plate()).Shape()
    for x in (-15.5, 15.5):
        s = BRepAlgoAPI_Cut(s, cylinder(x, 0, -0.2, 1.4, 4)).Shape()
        s = BRepAlgoAPI_Cut(s, cylinder(x, 0, 3.0, 3.75, 12)).Shape()
    s = BRepAlgoAPI_Cut(s, cylinder(0, -14.4, 0.9, 10.35, 115)).Shape()
    u = ShapeUpgrade_UnifySameDomain(s, True, True, True)
    u.Build()
    e = TopExp_Explorer(u.Shape(), TopAbs_SOLID)
    assert e.More()
    s = e.Current()
    e.Next()
    assert not e.More() and BRepCheck_Analyzer(s).IsValid()
    return s

def mirror(s):
    """Mirror the complete horn for a right-jamb installation as viewed from indoors."""
    tr = gp_Trsf()
    tr.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)))
    return BRepBuilderAPI_Transform(s, tr, True).Shape()

def export(s, label, out):
    """Write a copper-colored STEP and a binary, millimetre STL with the flange on the print bed."""
    doc = TDocStd_Document(ES(label))
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    tag = st.AddShape(s, False)
    TDataStd_Name.Set_s(tag, ES(label))
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    colors.SetColor(tag, Quantity_Color(199 / 255, 132 / 255, 65 / 255, Quantity_TOC_RGB), XCAFDoc_ColorGen)
    wr = STEPCAFControl_Writer()
    assert wr.Transfer(doc, STEPControl_AsIs)
    assert wr.Write(str(out.with_suffix('.step'))) == IFSelect_RetDone
    BRepMesh_IncrementalMesh(s, 0.027, False, 0.1, True)
    w = StlAPI_Writer()
    w.ASCIIMode = False
    assert w.Write(s, str(out.with_suffix('.stl')))
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('out', nargs='?', type=Path, default=Path(__file__).parent)
    out = parser.parse_args().out
    out.mkdir(exist_ok=True, parents=True)
    horn = make_horn()
    for (side, part) in [('left', horn), ('right', mirror(horn))]:
        export(part, 'R5 yard-facing Victrola horn - ' + side + ' jamb', out / ('Victrola-horn-R5-' + side))
