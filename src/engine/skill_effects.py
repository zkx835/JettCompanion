"""Bounded, mouse-transparent Qt wind/knife effects; no screen capture or hooks."""
from __future__ import annotations

import math
import random
from collections import OrderedDict
from PySide6.QtCore import Qt, QRect, QRectF, QPointF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QLinearGradient, QRadialGradient, QPolygonF, QImage
from PySide6.QtWidgets import QWidget
from .knife3d import scene_faces, knife_motion
from .smoke_geometry import cloud_bounds


def tint(hex_color, alpha):
    color = QColor(hex_color)
    color.setAlpha(max(0, min(255, round(alpha))))
    return color


class WindOverlay(QWidget):
    def __init__(self, pet):
        super().__init__(pet, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.pet = pet
        self.context = None
        self._mesh_cache_key = None
        self._mesh_cache_faces = None
        self._cloud_cache=OrderedDict()
        self._particles = [(random.Random(421 + i).random(), random.Random(711 + i).random(),
                            random.Random(91 + i).random()) for i in range(36)]

    def clear(self):
        self.context = None
        self.hide()

    def present(self, context):
        self.context = context
        rect = QRect(context['pet'])
        items = context.get('effects', (context,))
        for item in items:
            for point in (item['origin'], item['target']):
                rect = rect.united(QRect(round(point[0]) - 120, round(point[1]) - 140, 240, 280))
            if item['kind']=='C' and item.get('world_sample',{}).get('stage')=='smoke':
                rect=rect.united(cloud_bounds(item['world_sample']).adjusted(-3,-3,3,3).toAlignedRect())
        for x, y, stamp, pix in context.get('ghosts', ()):
            rect = rect.united(QRect(round(x), round(y), context['pet'].width(), context['pet'].height()))
        if any(item['kind'] == 'X' for item in items):
            reach = round(420 * max(item['scale'] for item in items))
            rect = rect.adjusted(-reach, 0, reach, 0)
        margin = round(115 * context['scale'])
        rect = rect.adjusted(-margin, -margin, margin, margin)
        rect = rect.intersected(self.pet.screen().availableGeometry())
        if rect != self.geometry():
            self.setGeometry(rect)
        if not self.isVisible():
            self.show()
        self.update()

    def _ribbons(self, p, cx, cy, width, height, elapsed, alpha=1, count=5):
        for i in range(count):
            phase = elapsed * 6 + i * 1.17
            path = QPainterPath()
            path.moveTo(cx - width * .55, cy + math.sin(phase) * height * .3)
            path.cubicTo(cx + width * .5, cy - height * .8,
                         cx - width * .7, cy + height * .7,
                         cx + width * .52, cy + math.cos(phase) * height * .25)
            gradient = QLinearGradient(cx - width * .55, cy, cx + width * .55, cy)
            gradient.setColorAt(0, tint('#4fbde9', 0))
            gradient.setColorAt(.4, tint('#b7f4ff', 145 * alpha))
            gradient.setColorAt(.7, tint('#ffffff', 210 * alpha))
            gradient.setColorAt(1, tint('#4fbde9', 0))
            p.setPen(QPen(gradient, 1.1 + i % 3, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

    def _cloud(self,p,x,y,radius,elapsed,alpha):
        # Smoke evolves slowly; reuse a bounded raster at 8Hz while its world
        # position, growth/fade, body mask and other wind still update each frame.
        key=(round(radius*2)/2,int(elapsed*8))
        cached=self._cloud_cache.get(key)
        if cached is None:
            r=key[0];margin=math.ceil(r*1.6+4)
            cached=QImage(margin*2,margin*2,QImage.Format_ARGB32_Premultiplied);cached.fill(Qt.transparent)
            painter=QPainter(cached);painter.setRenderHint(QPainter.Antialiasing);painter.translate(margin,margin)
            self._cloud_raw(painter,0,0,r,key[1]/8,1);painter.end()
            self._cloud_cache[key]=cached
            while len(self._cloud_cache)>20:self._cloud_cache.popitem(last=False)
        self._cloud_cache.move_to_end(key)
        p.save();p.setOpacity(p.opacity()*max(0,min(1,alpha)))
        p.drawImage(QPointF(x-cached.width()/2,y-cached.height()/2),cached);p.restore()

    def _cloud_raw(self, p, x, y, radius, elapsed, alpha):
        p.setPen(Qt.NoPen)
        for i in range(16):
            angle = i * 2.399 + elapsed * (.2 + i % 3 * .08)
            reach = radius * (.12 + .45 * ((i * 7) % 11) / 11)
            center = QPointF(x + math.cos(angle) * reach, y + math.sin(angle) * reach * .75)
            size = radius * (.42 + .12 * math.sin(i))
            grad = QRadialGradient(center, size)
            grad.setColorAt(0, tint('#f3fbff', 104 * alpha))
            grad.setColorAt(.48, tint('#c4e5f4', 80 * alpha))
            grad.setColorAt(.85, tint('#69b4db', 28 * alpha))
            grad.setColorAt(1, tint('#7ecdf0', 0))
            p.setBrush(grad)
            p.drawEllipse(center, size, size)
        self._ribbons(p, x, y, radius * 1.6, radius, elapsed, alpha * .6, 4)

    def paintEvent(self, event):
        if not self.context:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.translate(-self.x(), -self.y())
        items=self.context.get('effects',(self.context,))
        for item in items:
            p.save()
            p.setOpacity(item.get('alpha', 1))
            self._draw_effect(p,dict(item,layer='rear') if item['kind']=='C' else item)
            p.restore()
        for item in items:
            if item['kind']=='C':
                p.save();p.setOpacity(item.get('alpha',1));self._draw_effect(p,dict(item,layer='front'));p.restore()
        p.end()


    def _rear_layer(self,p,c,bounds,draw):
        # Isolate rear compositing: removing body pixels must never erase another
        # effect's foreground knives, trails or smoke already in the window.
        bounds=bounds.toAlignedRect().intersected(self.geometry())
        if bounds.isEmpty():return
        image=QImage(bounds.size(),QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
        painter=QPainter(image);painter.setRenderHint(QPainter.Antialiasing);painter.translate(-bounds.x(),-bounds.y())
        draw(painter)
        mask=c.get('body_mask')
        if mask is not None and not mask.isNull():
            painter.setOpacity(1);painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.drawImage(QRectF(c['pet']),mask,QRectF(mask.rect()))
        painter.end();p.drawImage(bounds.topLeft(),image)

    def _front_smoke(self,p,c,sample):
        # Outside the actor, the rear pass draws the historical cloud exactly
        # once. Only the overlapping part is split into a softer front layer.
        mask=c.get('body_mask')
        if mask is None or mask.isNull():return
        bounds=cloud_bounds(sample).toAlignedRect().intersected(self.geometry())
        if bounds.isEmpty():return
        image=QImage(bounds.size(),QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
        coverage=QImage(bounds.size(),QImage.Format_ARGB32_Premultiplied);coverage.fill(Qt.transparent)
        painter=QPainter(coverage);painter.translate(-bounds.x(),-bounds.y())
        painter.drawImage(QRectF(c['pet']),mask,QRectF(mask.rect()));painter.end()
        painter=QPainter(image);painter.setRenderHint(QPainter.Antialiasing);painter.translate(-bounds.x(),-bounds.y())
        self._cloud(painter,*sample['center'],sample['radius'],sample['elapsed'],sample['density'])
        painter.setOpacity(1);painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.drawImage(bounds.topLeft(),coverage);painter.end()
        p.save();p.setOpacity(p.opacity()*.42);p.drawImage(bounds.topLeft(),image);p.restore()

    def _draw_effect(self, p, c):
        rect = QRectF(c['pet'])
        cx, cy = rect.center().x(), rect.center().y()
        feet = rect.bottom() - 5
        scale, t = c['scale'], c['elapsed']
        kind = c['kind']
        if kind == 'C':
            start, end = c['origin'], c['target']
            flight = max(0, min(1, (t - .16) / .54))
            bx = start[0] + (end[0] - start[0]) * flight
            by = start[1] + (end[1] - start[1]) * flight - math.sin(flight * math.pi) * 45 * scale
            if c.get('layer')!='front' and .16 <= t < .75:
                self._cloud(p, bx, by, (14 + 10 * flight) * scale, t * 4, 1)
                self._ribbons(p, bx, by, 55 * scale, 21 * scale, t * 3, 1, 3)
            if t >= .70:
                sample=c.get('world_sample')
                if sample is None:return
                if c.get('layer')=='front':
                    self._front_smoke(p,c,sample)
                else:
                    self._rear_layer(p,c,cloud_bounds(sample),lambda painter:self._cloud(painter,*sample['center'],sample['radius'],sample['elapsed'],sample['density']))
        elif kind in ('Q', 'rise', 'drift', 'fall'):
            alpha = .42 if kind == 'fall' else 1
            height = (125 * (1 - min(1, t / .6)) + 40 if kind == 'Q' else 36) * scale
            self._ribbons(p, cx, feet - height * .2, rect.width() * 1.2, height, t, alpha, 6)
            if kind == 'Q':
                burst = max(0, 1-t/.60)
                for i in range(4):
                    path = QPainterPath()
                    for j in range(22):
                        k = j/21
                        angle = k*math.tau*1.1 + t*10 + i*math.pi/2
                        xx = cx + math.cos(angle)*(18+27*(1-k))*scale
                        yy = feet - k*(75+70*min(1,t/.2))*scale
                        if j == 0:path.moveTo(xx,yy)
                        else:path.lineTo(xx,yy)
                    p.setPen(QPen(tint('#d4f8ff',175*burst), (1.2+i%2)*scale, Qt.SolidLine, Qt.RoundCap))
                    p.drawPath(path)
            for a, b, phase in self._particles[:12]:
                life = (t * .65 + phase) % 1
                x = cx + math.sin(t * 2.2 + a * 9) * (35 + b * 30) * scale
                y = feet + 20 * scale - life * height * 1.6
                p.setPen(QPen(tint('#e9fdff', math.sin(life * math.pi) * 170 * alpha), 1.6 * scale))
                p.drawLine(QPointF(x, y), QPointF(x + 2 * scale, y - 5 * scale))
        elif kind == 'E':
            for x, y, stamp, pix in c.get('ghosts', ()):
                age = c['now'] - stamp
                if age < .35:
                    p.setOpacity(max(0, .32 * (1 - age / .35)))
                    p.drawPixmap(QRectF(x, y, rect.width(), rect.height()), pix, QRectF(pix.rect()))
            p.setOpacity(1)
            speed = max(0, math.sin(min(1, t / .95) * math.pi))
            direction = c['direction']
            for i in range(11):
                yy = cy + (i - 5) * rect.height() * .065
                xx = cx - direction * (25 + i % 3 * 8) * scale
                path = QPainterPath(QPointF(xx, yy))
                path.cubicTo(xx - direction * 45 * scale, yy - 10 * scale,
                             xx - direction * 110 * scale, yy + 8 * scale,
                             xx - direction * (145 + i % 4 * 14) * scale, yy)
                gradient = QLinearGradient(xx, yy, xx - direction * 175 * scale, yy)
                gradient.setColorAt(0, tint('#efffff', 205 * speed))
                gradient.setColorAt(.45, tint('#7fdfff', 105 * speed))
                gradient.setColorAt(1, tint('#4dc9ff', 0))
                p.setPen(QPen(gradient, (1 + i % 3) * scale, Qt.SolidLine, Qt.RoundCap))
                p.drawPath(path)
        elif kind == 'X':
            self._draw_blades(p, c)
            if t < 5.1:
                anchor=c.get('scene_center',(cx,cy));w,h=c.get('mesh_size',(rect.width(),rect.height()))
                self._ribbons(p, anchor[0], anchor[1]+h*.45, w * 1.5, 38 * scale, t, .65, 4)
        elif kind == 'landing':
            fade = max(0, 1 - t / .55)
            self._ribbons(p, cx, feet, rect.width() * (1 + t), 13 * scale, t * 2, fade * .7, 3)

    def _draw_blades(self, p, c):
        rect = QRectF(c['pet'])
        center = c.get('scene_center', (rect.center().x(), rect.center().y()))
        t, scale = c['elapsed'], c['scale']
        width,height=c.get('mesh_size',(rect.width(),rect.height()))
        alpha = c.get('alpha', 1)
        cache_key = (t, center, width, height, c['direction'], alpha, tuple(sorted(c.get('release_centers', {}).items())))
        if cache_key != self._mesh_cache_key:
            self._mesh_cache_faces = scene_faces(t, center, width, height, c['direction'], alpha, c.get('release_centers'))
            self._mesh_cache_key = cache_key
        faces = self._mesh_cache_faces
        # Draw all far faces first. The exact animated sprite alpha removes only
        # pixels hidden by the character; near faces then appear in front.
        def triangles(painter,group):
            painter.setPen(Qt.NoPen)
            for face in group:
                color = QColor(*face['color'])
                color.setAlpha(round(255 * face['alpha']))
                painter.setBrush(color)
                painter.drawPolygon(QPolygonF([QPointF(*xy) for xy in face['points']]))
        rear=[f for f in faces if f['depth']>0]
        if rear:
            points=[xy for f in rear for xy in f['points']]
            x0,y0=min(x for x,y in points)-2,min(y for x,y in points)-2
            x1,y1=max(x for x,y in points)+2,max(y for x,y in points)+2
            self._rear_layer(p,c,QRectF(x0,y0,x1-x0,y1-y0),lambda painter:triangles(painter,rear))
        triangles(p,(f for f in faces if f['depth'] <= 0))
        p.setOpacity(1)
        for i in range(5):
            release = 4.45 if t >= 4.45 else 2.25 + i * .22
            age = t - release
            if not 0 < age < .94:
                continue
            key = ('volley', i) if t >= 4.45 else ('seq', i)
            anchor = c.get('release_centers', {}).get(key, center)
            samples = []
            for lag in (.075, .04, 0):
                pos, _, _ = knife_motion(i, max(release, t - lag), width, height, c['direction'])
                focal = 680 * width / 192
                f = focal / (focal + pos[2])
                samples.append(QPointF(anchor[0] + pos[0] * f, anchor[1] + pos[1] * f))
            p.setPen(QPen(tint('#8de6ff', 155 * alpha * max(0, 1 - age / .94)), 2 * scale, Qt.SolidLine, Qt.RoundCap))
            path = QPainterPath(samples[0])
            path.quadTo(samples[1], samples[2])
            p.drawPath(path)
            if age >= .66:
                pos, _, _ = knife_motion(i, release + .72, width, height, c['direction'])
                focal = 680 * width / 192
                f = focal / (focal + pos[2])
                x, y = anchor[0] + pos[0] * f, anchor[1] + pos[1] * f
                self._ribbons(p, x, y, (18 + age * 12) * scale, 20 * scale, age * 6,
                              alpha * max(0, 1 - (age - .66) / .28), 3)
