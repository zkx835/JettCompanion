"""Bounded, timer-free desktop-world effects, sampled by the existing visual loop."""
from dataclasses import dataclass, field
import math


@dataclass
class WorldEffect:
    kind: str
    born: float
    origin: tuple
    target: tuple
    scale: float = 1
    released: bool = False
    anchor: tuple | None = None
    release_centers: dict = field(default_factory=dict)
    smoke_radius: float = 0
    smoke_height: float = 0

    def detach(self, origin, target):
        if not self.released:
            self.origin,self.target=tuple(origin),tuple(target)
            self.released=True

    def sample(self, now):
        t=max(0,now-self.born)
        if self.kind!='C':
            return dict(center=self.anchor or self.origin,elapsed=t,alive=t<5.8)
        flight=max(0,min(1,(t-.16)/.54))
        dx,dy=self.target[0]-self.origin[0],self.target[1]-self.origin[1]
        center=(self.origin[0]+dx*flight,self.origin[1]+dy*flight-math.sin(math.pi*flight)*45*self.scale)
        velocity=((dx/.54),(dy-math.cos(math.pi*flight)*math.pi*45*self.scale)/.54) if .16<t<.70 else (0,0)
        grow=max(0,min(1,(t-.70)/.48))
        final_radius=self.smoke_radius or 104*self.scale
        radius=18*self.scale+(final_radius-18*self.scale)*grow if t>=.70 else (14+10*flight)*self.scale
        height=radius*((self.smoke_height/final_radius) if self.smoke_height else .94)
        density=min(1,grow*2)*max(0,min(1,(3.8-t)/1.1))
        return dict(center=center,velocity=velocity,radius=radius,height=height,base_y=center[1]+height*.45,density=density,
                    stage='smoke' if t>=.70 else 'flight' if t>=.16 else 'charge',elapsed=t,alive=t<3.8)


def intersects_smoke(sample, rect):
    if sample.get('stage')!='smoke' or sample['density']<=0:
        return False
    x,y,w,h=rect;cx,cy=sample['center'];r=sample['radius']
    nearest_x=max(x,min(x+w,cx));nearest_y=max(y,min(y+h,cy))
    return ((nearest_x-cx)/r)**2+((nearest_y-cy)/sample['height'])**2<1
