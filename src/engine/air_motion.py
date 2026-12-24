"""Continuous desktop locomotion, independent of the current skill/pose."""
from __future__ import annotations
from dataclasses import dataclass
import math


@dataclass
class AirBody:
    x: float = 0
    y: float = 0
    vx: float = 0
    vy: float = 0
    airborne: bool = False
    held: bool = False
    drifting: bool = False
    landing_until: float = 0
    landings: int = 0
    ceiling_hits: int = 0

    def reset(self, x, y):
        self.x, self.y = float(x), float(y)
        self.vx = self.vy = 0
        self.airborne = self.held = self.drifting = False
        self.landing_until = 0

    def hold(self, x, y):
        self.reset(x, y)
        self.held = True

    def release(self, x, y, vx=0, vy=0, *, physical=True, floor=None, now=0):
        self.x, self.y = float(x), float(y)
        self.vx, self.vy = vx, vy
        self.held = False
        self.drifting = False
        self.airborne = physical and (floor is None or self.y < floor - 1)
        self.landing_until = 0 if self.airborne else now + .38
        if not self.airborne:
            self.vx = self.vy = 0

    def impulse(self, scale=1):
        """Change velocity only: repeated explicit Q presses strengthen ascent."""
        self.held = self.drifting = False
        self.airborne = True
        self.landing_until = 0
        if self.vy < 0:
            self.vy = max(-850 * scale, self.vy - 240 * scale)
        else:
            self.vy = -500 * scale - min(self.vy, 350 * scale) * .18
        self.vy = min(self.vy, -360 * scale)

    def mode(self, now):
        if self.held:
            return 'drag'
        if self.airborne:
            return 'rise' if self.vy < 0 else 'drift' if self.drifting else 'fall'
        return 'landing' if now < self.landing_until else 'idle'

    def step(self, dt, bounds, *, now, scale=1, drift=True, height=208, dash=None):
        if self.held:
            return False
        left, top, right, floor = bounds
        total = max(0, min(.10, dt))
        count = max(1, math.ceil(total / (1 / 120)))
        subdt = total / count
        landed = False
        for _ in range(count):
            if dash is not None:
                self.vx += (dash - self.vx) * (1 - math.exp(-42 * subdt))
            else:
                self.vx *= math.exp(-(3.4 if self.airborne else 13) * subdt)
                if abs(self.vx) < .25:
                    self.vx = 0
            self.x += self.vx * subdt
            if self.airborne:
                self.drifting = bool(drift and self.vy >= 0 and
                                     (self.drifting or floor - self.y > height * .55))
                gravity = (210 if self.drifting else 1020) * scale
                maximum = (95 if self.drifting else 780) * scale
                self.y += self.vy * subdt + .5 * gravity * subdt * subdt
                self.vy = min(maximum, self.vy + gravity * subdt)
                if self.y < top:
                    self.y = float(top)
                    if self.vy < 0:
                        self.vy = 0
                        self.ceiling_hits += 1
                if self.y >= floor and self.vy >= 0:
                    self.y = float(floor)
                    self.vy = 0
                    self.airborne = self.drifting = False
                    self.landing_until = now + .38
                    self.landings += 1
                    landed = True
            nx = max(left, min(right, self.x))
            if nx != self.x:
                self.vx = 0
            self.x = nx
        return landed


def dash_velocity(elapsed, direction, scale=1):
    def smooth(t):
        v = max(0, min(1, t))
        return v * v * (3 - 2 * v)
    if elapsed < .055:
        return None
    if elapsed < .145:
        return direction * 1180 * scale * smooth((elapsed - .055) / .09)
    if elapsed < .26:
        return direction * 1180 * scale
    if elapsed < .49:
        return direction * 1180 * scale * (1 - smooth((elapsed - .26) / .23))
    return None


@dataclass
class DashControl:
    """An independent horizontal motor; changing a pose cannot cancel it."""
    started: float = -math.inf
    heading: float = 1
    desired: int = 1

    def active(self, now):
        return 0 <= now-self.started < .52

    def start(self, now, direction):
        if not self.active(now):
            self.heading = float(direction)
        self.started, self.desired = now, direction

    def sample(self, now, dt, scale=1, direction=None):
        if not self.active(now):
            return None
        if direction is not None:
            self.desired = direction
        delta=max(-5*dt,min(5*dt,self.desired-self.heading))
        self.heading+=delta
        # The motor starts immediately; velocity interpolation retains inertia.
        return dash_velocity(now-self.started+.055,self.heading,scale) or 0.0
