"""Closed local 3D knife meshes, projected into the existing raster Qt scene.

No OpenGL context, image billboard or character/model replacement is involved.
Faces use perspective, camera backface culling, depth ordering and moving highlights.
"""
from __future__ import annotations
import math
from dataclasses import dataclass


def sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def normal(v):
    length = math.sqrt(dot(v, v)) or 1
    return (v[0]/length,v[1]/length,v[2]/length)


def rotate(v, yaw, pitch, roll):
    cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
    x, y, z = v
    x, z = x * cy + z * sy, -x * sy + z * cy
    y, z = y * cp - z * sp, y * sp + z * cp
    return (x * cr - y * sr, x * sr + y * cr, z)


@dataclass(frozen=True)
class Face:
    indices: tuple
    normal: tuple
    material: str
    center: tuple


def mesh():
    vertices, faces = [], []

    def convex(points, polygons, material):
        offset = len(vertices)
        center = tuple(sum(p[i] for p in points) / len(points) for i in range(3))
        vertices.extend(points)
        for polygon in polygons:
            for j in range(1, len(polygon) - 1):
                tri = (polygon[0], polygon[j], polygon[j + 1])
                a, b, c = [points[k] for k in tri]
                n = normal(cross(sub(b, a), sub(c, a)))
                midpoint = tuple((a[i] + b[i] + c[i]) / 3 for i in range(3))
                if dot(n, sub(midpoint, center)) < 0:
                    tri = tri[0], tri[2], tri[1]
                    n = tuple(-x for x in n)
                faces.append(Face(tuple(offset + k for k in tri), n, material, midpoint))

    # A beveled, closed double-edged blade. Front/back ridges are 7 units apart.
    blade = [(0, -34, 0), (-8.2, -5, 0), (-4.5, 8, 0), (0, 11, 0),
             (4.5, 8, 0), (8.2, -5, 0), (0, -5, -3.6), (0, -5, 3.6),
             (0, 7, -2.4), (0, 7, 2.4)]
    convex(blade, [(0, 1, 6), (0, 6, 5), (1, 2, 8, 6), (5, 6, 8, 4), (2, 3, 8), (3, 4, 8),
                   (0, 7, 1), (0, 5, 7), (1, 7, 9, 2), (5, 4, 9, 7), (2, 9, 3), (3, 9, 4)], 'blade')

    def box(x0, x1, y0, y1, z0, z1, material):
        pts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
               (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        convex(pts, [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)], material)
    box(-6.8, 6.8, 8, 11, -2.2, 2.2, 'guard')

    def cylinder(y0, y1, radius, material):
        pts = [(math.cos(i * math.tau / 6) * radius, y, math.sin(i * math.tau / 6) * radius)
               for y in (y0, y1) for i in range(6)]
        polygons = [tuple(range(6)), tuple(range(6, 12))]
        polygons += [(i, (i + 1) % 6, (i + 1) % 6 + 6, i + 6) for i in range(6)]
        convex(pts, polygons, material)
    cylinder(11, 23, 2.5, 'grip')
    for y in (13, 17, 21):
        cylinder(y, y + 1, 2.85, 'wrap')
    # An actual open pommel ring, assembled from eight small closed prisms.
    for i in range(8):
        a, b = i * math.tau / 8, (i + 1) * math.tau / 8
        pts = [(math.cos(angle) * r, 27 + math.sin(angle) * r, z)
               for z in (-.8, .8) for angle, r in ((a, 2.5), (b, 2.5), (b, 4), (a, 4))]
        convex(pts, [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)], 'guard')
    return tuple(vertices), tuple(faces)


VERTICES, FACES = mesh()
LIGHT = normal((-.45, -.65, -1))


def project_faces(center, position, orientation, scale=1, focal=680):
    """Return visible triangles with true camera depth and per-face metal lighting."""
    yaw, pitch, roll = orientation
    columns = [rotate(v, yaw, pitch, roll) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    m00, m01, m02 = columns[0][0], columns[1][0], columns[2][0]
    m10, m11, m12 = columns[0][1], columns[1][1], columns[2][1]
    m20, m21, m22 = columns[0][2], columns[1][2], columns[2][2]
    def transform(v):
        x, y, z = v
        return (m00*x + m01*y + m02*z, m10*x + m11*y + m12*z, m20*x + m21*y + m22*z)
    projected = []
    px,py,pz=position
    cx,cy=center
    for vertex in VERTICES:
        x,y,z=transform(vertex)
        x,y,z=x*scale+px,y*scale+py,z*scale+pz
        perspective=focal/max(60,focal+z)
        projected.append((cx+x*perspective,cy+y*perspective))
    output = []
    bases = {'blade': (99, 171, 199), 'guard': (58, 128, 160), 'grip': (15, 42, 57), 'wrap': (37, 96, 116)}
    for face in FACES:
        x,y,z = transform(face.center)
        x,y,z=x*scale+px,y*scale+py,z*scale+pz
        n = transform(face.normal)
        view = normal((-x,-y,-focal-z))
        facing=dot(n,view)
        if facing <= 0:
            continue
        diffuse = max(0, dot(n, LIGHT))
        halfway = normal((LIGHT[0]+view[0],LIGHT[1]+view[1],LIGHT[2]+view[2]))
        spec = max(0, dot(n, halfway)) ** (38 if face.material == 'blade' else 18)
        rim = (1 - facing) ** 3
        base = bases[face.material]
        color = tuple(round(min(255, base[i] * (.28 + .86 * diffuse) + 190 * spec + (20 + i * 13) * rim)) for i in range(3))
        a,b,c=face.indices
        output.append({'depth': z, 'points': (projected[a],projected[b],projected[c]), 'color': color,
                       'material': face.material, 'normal': n})
    return output


def ease(t):
    v = max(0, min(1, t))
    return v * v * (3 - 2 * v)


def orbit(i, t, width, height):
    angle = t * 1.35 + i * math.tau / 5
    return (math.cos(angle) * width * .90,
            math.sin(angle) * height * .46 - height * .12,
            -math.sin(angle) * 92 * width / 192), (angle + t * .55, .23 + math.sin(angle) * .32, math.sin(angle * .7) * .30)


def knife_motion(i, t, width, height, direction=1):
    """Continuous spawn/orbit/launch; positions at release are frozen, never re-orbited."""
    position, angles = orbit(i, t, width, height)
    alpha = ease(t / .48)
    release, volley = 2.25 + i * .22, False
    if t >= 3.95:
        position, angles = orbit(i, t, width, height)
        alpha = ease((t - 3.95) / .28)
        release, volley = 4.45, True
    if t >= release:
        start, initial_angles = orbit(i, release, width, height)
        elapsed = t - release
        # Follow the perimeter into a clear upper launch lane BEFORE crossing
        # forward. A straight chord from the far side would cut through the face.
        progress = min(1, elapsed / .72)
        launch_angle = (-1.12+i*.13) if direction>0 else (-2.02-i*.13)
        initial_angle=release*1.35+i*math.tau/5
        turn=(launch_angle-initial_angle+math.pi)%math.tau-math.pi
        angle=initial_angle+turn*ease(elapsed/.24)
        route=(math.cos(angle)*width*.90, math.sin(angle)*height*.46-height*.12,
               -math.sin(angle)*92*width/192)
        s = ease((elapsed-.24)/.48)
        distance = (300 if volley else 260) * width / 192
        position = (route[0]+direction*distance*s,
                    route[1]-math.sin(s*math.pi)*12*width/192+(i-2)*7*s*width/192,
                    route[2]+(-160*width/192-route[2])*s)
        target_angles = (.85 * direction, 0.0, math.pi / 2 * direction)
        blend = ease(elapsed / .16)
        angles = tuple(initial_angles[j] + (target_angles[j] - initial_angles[j]) * blend for j in range(3))
        alpha *= 1 - ease((elapsed - .49) / .23)
    return position, angles, alpha


def scene_faces(t, center, width, height, direction=1, alpha=1, release_centers=None):
    faces = []
    for i in range(5):
        position, angles, opacity = knife_motion(i, t, width, height, direction)
        if opacity <= .005:
            continue
        key = ('volley', i) if t >= 4.45 else ('seq', i)
        released = t >= (4.45 if key[0] == 'volley' else 2.25 + i * .22)
        anchor = (release_centers or {}).get(key, center) if released else center
        for face in project_faces(anchor, position, angles, width / 192 * 1.03, focal=680 * width / 192):
            face.update(alpha=opacity * alpha, knife=i)
            faces.append(face)
    return sorted(faces, key=lambda f: f['depth'], reverse=True)
