"""Original natural cloud scale, independent soft haze and unchanged E predictor."""
from functools import lru_cache
import math
from PySide6.QtCore import QRectF,QPointF,Qt
from PySide6.QtGui import QRadialGradient,QColor
from .air_motion import AirBody,DashControl

HAZE_STOPS=((0,.96),(.35,.93),(.62,.72),(.83,.30),(1,0))

def smoke_dimensions(width,height):
    # Original radius 104; soft puffs retain their native aspect and proportions.
    radius=104*width/192
    return radius,radius*.88

@lru_cache(maxsize=1)
def dash_rest_distance():
    """Use the actual motor, integrator and friction; never teleport/attract the pet."""
    body=AirBody(vx=220);motor=DashControl();motor.start(0,1)
    dt=1/240
    for step in range(1,721):
        now=step*dt
        body.step(dt,(-1e6,-1e6,1e6,0),now=now,dash=motor.sample(now,dt),drift=False)
    return body.x

def throw_target(x,width,height,scale,direction,area,air_base=None):
    radius,altitude=smoke_dimensions(width,height)
    intended=x+width/2+direction*dash_rest_distance()*scale
    margin=radius*1.15
    if area.width()>=2*margin:
        cx=max(area.left()+margin,min(area.right()-margin,intended))
    else:cx=area.center().x()
    base=area.bottom()+1 if air_base is None else min(area.bottom()+1,air_base)
    cy=max(area.top()+radius,min(area.bottom()-altitude,base-height*.50))
    return (cx,cy),radius,altitude

def cloud_bounds(sample):
    cx,cy=sample['center'];extent=sample['radius']*1.6
    return QRectF(cx-extent,cy-extent,extent*2,extent*2)

def fill_density(painter,sample,offset=(0,0),density=None):
    """Historical soft optical field; not a visual shape or a hide switch."""
    cx,cy=sample['center'];r=sample['radius'];h=sample['height']
    strength=sample['density'] if density is None else density
    painter.save();painter.translate(cx-offset[0],cy-offset[1])
    painter.scale(1,h/r)
    gradient=QRadialGradient(QPointF(0,0),r)
    for stop,alpha in HAZE_STOPS:
        gradient.setColorAt(stop,QColor(255,255,255,round(255*alpha*strength)))
    painter.setPen(Qt.NoPen);painter.setBrush(gradient);painter.drawEllipse(QPointF(0,0),r,r);painter.restore()

def density_at(sample,x,y):
    if sample.get('stage')!='smoke':return 0
    cx,cy=sample['center'];n=math.hypot((x-cx)/sample['radius'],(y-cy)/sample['height'])
    if n>=1:return 0
    for (lo,a),(hi,b) in zip(HAZE_STOPS,HAZE_STOPS[1:]):
        if n<=hi:return (a+(b-a)*(n-lo)/(hi-lo))*sample['density']
    return 0
