"""Additive Jett interaction/skill layer over both existing project stages."""
from __future__ import annotations

import math
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QImage, QPixmap, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget
from . import legacy_runtime as legacy
from .companion import Companion, CLIPS, ACTION_NAMES
from .service_companion import ServiceCompanion
from .animation_state import Director, SkillPreferences, SKILLS, SKILL_NAMES, CRITICAL, dash_target, smooth
from .skill_effects import WindOverlay
from .skill_controls import GlobalHotkeys, SkillPanel, key_parts, validate_keys
from .air_motion import AirBody, DashControl
from .world_effects import WorldEffect, intersects_smoke
from .smoke_geometry import smoke_dimensions,throw_target,fill_density


class SkillAtlas:
    """Per-column transparent gutters protect adjacent cells from generated row offsets."""
    def __init__(self, path):
        image = QImage(str(path)).convertToFormat(QImage.Format_RGBA8888)
        if image.isNull() or not image.hasAlphaChannel():
            raise ValueError('新增技能素材缺失或没有透明通道')
        w, h, stride = image.width(), image.height(), image.bytesPerLine()
        data = bytes(image.constBits())
        self.frames, self.metrics, self.cuts = {}, {}, {}
        bottom = {}
        origins = {}
        for col in range(4):
            x0, x1 = round(col * w / 4), round((col + 1) * w / 4)
            coverage = [sum(a > 128 for a in data[y * stride + x0 * 4 + 3:y * stride + x1 * 4:4]) for y in range(h)]
            cuts = [0]
            for row in range(1, 4):
                center, margin = round(row * h / 4), round(h / 16)
                lo, hi = center - margin, center + margin
                runs, start = [], None
                for y in range(lo, hi + 2):
                    if y <= hi and coverage[y] == 0:
                        if start is None:
                            start = y
                    elif start is not None:
                        runs.append((start, y - 1))
                        start = None
                if not runs:
                    raise ValueError(f'技能图集 {row}/{col} 缺少透明分隔，拒绝串帧')
                a, b = max(runs, key=lambda r: r[1] - r[0])
                cuts.append(round((a + b) / 2))
            cuts.append(h)
            self.cuts[col] = cuts
            for row in range(4):
                y0, y1 = cuts[row], cuts[row + 1]
                rows = [y for y in range(y0, y1) if coverage[y]]
                if not rows:
                    raise ValueError('技能图集存在空帧')
                self.frames[row, col] = QPixmap.fromImage(image.copy(x0, y0, x1 - x0, y1 - y0))
                origins[row, col] = y0
                bottom[row, col] = max(rows) + 1
        for (row, col), pix in self.frames.items():
            # Common row anchor lets kicked feet move without shaking the character's head.
            baseline = max(bottom[row, i] for i in range(4))
            self.metrics[pix.cacheKey()] = (pix.width() / 2, baseline - origins[row, col], w / 4)

    def frame(self, row, col):
        return self.frames[row, col]


class JettCompanion(ServiceCompanion):
    def __init__(self, cfg, sheets, asset_dir, store):
        self.director = Director(time.monotonic())
        self._director_ready = False
        self._state_write = False
        self._pointer_down = False
        self._control_mode = False
        self._pressed_keys = set()
        self._facing = 1
        self._skill_panel = None
        self._fx = None
        self._skill_atlas = None
        self.skill_art_warning = ''
        self._ghosts = deque(maxlen=5)
        self._last_ghost = 0
        self._last_idle_body = None
        self._ignore_release = False
        self._next_automation_check = 0
        self._vx = self._vy = 0.0
        self._air_x = self._air_y = 0.0
        self._air_floor = 0.0
        self._cast_origin = self._cast_target = (0.0, 0.0)
        self._cast_position = (0.0, 0.0)
        self._cast_combo = False
        self._phase_previous_pix = None
        self._phase_visual_token = None
        self._phase_fade = 0
        self._deferred_preferences = False
        self.body = None
        self._casts = deque(maxlen=12)
        self._dash = DashControl()
        self._direction_order = []
        self._escaped_press = False
        self._q_until = 0
        self._body_mask_image = QImage()
        self._fog_frame_key=None
        self._fog_frame_image=QImage()
        super().__init__(cfg, sheets, asset_dir, store)
        self.skill_prefs = SkillPreferences(cfg.pet_dir / '.companion' / 'skills.json')
        try:
            validate_keys(self.skill_prefs.value['keys'])
        except ValueError:
            self.skill_prefs.value['keys'] = dict(zip(SKILLS, SKILLS))
        try:
            self._skill_atlas = SkillAtlas(Path(asset_dir) / 'skill-atlas-q-v1.png')
            self._atlas_metrics.update(self._skill_atlas.metrics)
        except ValueError as exc:
            self.skill_art_warning = str(exc)
        self._fx = WindOverlay(self)
        self._hotkeys = GlobalHotkeys(self)
        self._director_ready = True
        self.body = AirBody(float(self.x()), float(self.y()))
        self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.apply_skill_preferences()
        self._schedule_companion_idle()
        if self._tray:
            menu = self._tray.contextMenu()
            menu.addSeparator()
            for skill in SKILLS:
                menu.addAction(SKILL_NAMES[skill], lambda checked=False, s=skill: self.request_skill(s))
            menu.addAction('技能与快捷键设置', self.open_skill_settings)

    def apply_skill_preferences(self):
        now = time.monotonic()
        self.director.reset_auto(now, self.skill_prefs.value['auto'])
        self._pressed_keys.clear()
        self._direction_order.clear()
        self._hotkey_error = self._hotkeys.configure(self.skill_prefs.value)
        return self._hotkey_error

    def _schedule_companion_idle(self):
        if hasattr(self, '_idle_timer'):
            self._idle_timer.stop()
        if hasattr(self, 'store'):
            self.director.schedule_idle(time.monotonic(), self.store.prefs['frequency'],
                                        self.store.prefs['study'] or self.store.prefs['dnd'])

    def set_state(self, state, fallback='idle', force=False, repeat=1):
        if (self._director_ready and not self._state_write and
                (self.director.occupied or time.monotonic() < self.director.quiet_until)):
            return
        return super().set_state(state, fallback, force, repeat)

    def _base_idle(self):
        self._state_write = True
        try:
            Companion.set_state(self, 'idle', force=True)
            self.frame_idx = 0
        finally:
            self._state_write = False

    def _recompute_state(self):
        if self._director_ready and (self.director.occupied or time.monotonic() < self.director.quiet_until):
            return
        super()._recompute_state()

    def _next_frame(self):
        if self._director_ready and (self.director.critical or self.director.phase == 'skill'):
            return
        super()._next_frame()

    def play(self, action, duration=None, priority=20):
        if not self._director_ready:
            return super().play(action, duration)
        if action not in CLIPS or self._pointer_down:
            return False
        now = time.monotonic()
        if not self.director.request_action(action, now, duration or CLIPS[action][2], priority):
            return False
        Companion.play(self, action, duration)
        return True

    def _idle_action(self):
        if not self._director_ready:
            return
        now = time.monotonic()
        self._schedule_companion_idle()
        if (not self.isVisible() or self.director.occupied or self._pointer_down or self._attached_hwnd or
                self._agent_busy or now < self.director.quiet_until):
            return
        focus = self.store.prefs['study'] or self.services.focus_active
        hour = datetime.now().hour
        choices = (['book'] if focus else ['drowsy', 'yawn', 'sleep', 'stretch', 'sit'] if hour >= 22 or hour < 7
                   else ['curious', 'stretch', 'yawn', 'sit', 'coffee', 'cat', 'sunglasses', 'wave'])
        choices = [s for s in choices if s != self._last_idle_choice] or choices
        action = legacy.random.choice(choices)
        self._last_idle_choice = action
        area = self.screen().availableGeometry()
        floor = abs(self.y() + self.height() - area.bottom() - 1) < 4
        if (self.store.prefs['edge_walk'] and not focus and not self.store.prefs['dnd'] and floor and
                legacy.random.random() < .2):
            self._walk_until = now + legacy.random.uniform(2, 5)
            self._walk_direction = legacy.random.choice((-1, 1))
            self._state_write = True
            try:
                Companion.set_state(self, 'running-right' if self._walk_direction == 1 else 'running-left', force=True)
            finally:
                self._state_write = False
            self.director.enter('walk', now, self._walk_until - now, priority=10)
        else:
            self.play(action, priority=10)
        if (self.store.prefs['active_surprises'] and not focus and not self.store.prefs['dnd'] and
                now - self._last_active_surprise >= 1800):
            self._last_active_surprise = now
            self.show_message('Jett', '口袋里有新惊喜，想看时点 ✦ 就好。')

    def _finish_activity(self, now):
        self._action = None
        self._walk_until = 0
        # Finishing a pose never resets the independent body's position/velocity.
        mode = self.body.mode(now) if self.body else 'idle'
        self._motion = True if mode in ('rise', 'fall', 'drift', 'landing') else None
        if mode=='idle' and self._dash.active(now):
            self._motion=True
            self.director.enter('skill',now,max(.01,.58-(now-self._dash.started)),skill='E',source='manual',priority=80)
        elif mode == 'idle':
            self.director.idle(now)
        else:
            self.director.enter(mode, now, max(0, self.body.landing_until - now) if mode == 'landing' else math.inf, priority=90)
        self._base_idle()
        if self._deferred_preferences and mode == 'idle':
            self._deferred_preferences = False
            Companion.apply_preferences(self)
        self._schedule_companion_idle()
        self._position_timer.start(650)

    def _begin_fall(self, now, reason='drag'):
        area = self.screen().availableGeometry()
        floor = area.bottom() - self.height() + 1
        self._action = None
        self._walk_until = 0
        self.body.release(self.x(), self.y(), self._vx, self._vy,
                          physical=reason != 'drag' or self.store.prefs['physics'], floor=floor, now=now)
        if self.body.airborne:
            self.body.drifting = self.skill_prefs.value['drift'] and floor - self.body.y > self.height() * .75 and self.body.vy >= 0
        self._finish_activity(now)

    def _start_fall(self):
        if not self._director_ready:
            return super()._start_fall()
        self._vx = self._vy = 0.0
        self._begin_fall(time.monotonic(), 'edge')

    def request_skill(self, skill, source='manual'):
        if not self._director_ready or not self.isVisible():
            return 'hidden'
        if skill not in SKILLS:
            return 'blocked'
        now = time.monotonic()
        if source == 'auto' and (self.body.airborne or self.body.held or self._pointer_down or now < self.body.landing_until):
            return 'busy'
        if source == 'manual' and (self._pointer_down or self._dragging):
            # A rejected repeat must not release the mouse or cancel an existing drag.
            cooldown = .18 if skill == 'Q' else .28 if skill=='E' else .9
            if now - self.director.last_skill[skill] < cooldown:
                return 'cooldown'
            self._escape_drag(now)
        self._sync_body_position()
        if skill == 'E':
            return self._request_dash(now, source)
        if skill == 'Q':
            result = self.director.request_impulse(now, source)
            if result != 'started':
                return result
            self._clear_attach()
            self.body.impulse(self.store.prefs['scale'])
            self._motion = True
            self._action = None
            self._walk_until = 0
            self._q_until = now + .24
            self._new_cast('Q', now)
            self._base_idle()
            self._click_timer.stop()
            self._click_pending = None
            self._visual_timer.setInterval(33)
            self.update()
            return 'started'
        current = self.director.skill if self.director.phase == 'skill' else None
        elapsed = now - self.director.started
        cancel_at = {'Q': .04, 'C': .25, 'E': .40, 'X': .48}
        interrupt = source == 'manual' and current is not None and current != skill and elapsed >= cancel_at[current]
        if source == 'manual' and self.director.phase == 'landing':
            if self.director.pending is None:
                self.director.pending = (skill, now)
                return 'queued'
            return 'busy'
        result = self.director.request_skill(skill, now, source, self._pointer_down,
                                             allow_air=True, interrupt=interrupt)
        if result != 'started':
            return result
        if source == 'manual':
            self.director.pending = None
        # Detached world effects keep their own lifespan across pose changes.
        self._action = None
        self._motion = True
        self._walk_until = 0
        self._clear_attach()
        self._click_timer.stop()
        self._click_pending = None
        self._base_idle()
        self._cast_position = (self.body.x, self.body.y)
        area = self.screen().availableGeometry()
        scale = self.store.prefs['scale']
        self._cast_combo = self.skill_prefs.value['combos'] and legacy.random.random() < .18
        self.director.deadline = now + {'C': .72, 'E': .58, 'X': 5.8}[skill]
        if skill == 'X' and self._cast_combo:
            self.director.deadline += 1.6
        self._cast_origin = (self.x() + self.width() * .5, self.y() + self.height() * .50)
        if skill == 'E':
            target, self._facing = dash_target(self.x(), area.left(), area.right() - self.width() + 1,
                                               self._facing, 260 * scale)
            self._cast_target = (target, self.body.y)
            self._ghosts.clear()
        elif skill == 'X':
            self._cast_target = self._cast_origin
        else:
            room = area.right() - self._cast_origin[0] if self._facing == 1 else self._cast_origin[0] - area.left()
            if room < 140 * scale:
                self._facing *= -1
            target_x = max(area.left() + 65, min(area.right() - 65, self._cast_origin[0] + self._facing * 190 * scale))
            self._cast_target = (target_x, self._cast_origin[1] + 15 * scale)
        self._new_cast(skill, now)
        self._visual_timer.setInterval(33)
        self.update()
        return result

    def _skill_tick(self, now):
        if self.director.phase == 'skill' and now >= self.director.deadline:
            self._finish_activity(now)

    def _air_tick(self, now, dt):
        # This is now called for all skills too; locomotion no longer belongs to Q.
        area = self.screen().availableGeometry()
        bounds = (area.left(), area.top(), area.right() - self.width() + 1, area.bottom() - self.height() + 1)
        dash = self._dash.sample(now,dt,self.store.prefs['scale'],self._selected_direction())
        landed = self.body.step(dt, bounds, now=now, scale=self.store.prefs['scale'],
                                drift=self.skill_prefs.value['drift'], height=self.height(), dash=dash)
        self.move(round(self.body.x), round(self.body.y))
        self._vx, self._vy = self.body.vx, self.body.vy
        if self._dash.active(now) and abs(self.body.vx)>50:
            self._facing=1 if self.body.vx>0 else -1
        if self._dash.active(now) and now - self._last_ghost >= .05:
            pix = QPixmap.fromImage(self.body_mask(now).copy())
            self._ghosts.append((self.body.x, self.body.y, now, pix))
            self._last_ghost = now
        if self.director.phase not in ('skill', 'action', 'walk', 'drag'):
            mode = self.body.mode(now)
            if mode != self.director.phase:
                if mode == 'idle':
                    self._finish_activity(now)
                else:
                    duration = max(0, self.body.landing_until - now) if mode == 'landing' else math.inf
                    self.director.enter(mode, now, duration, priority=90)
            self._motion = True if mode != 'idle' else None

    def _automation(self, now):
        if now < self._next_automation_check:
            return
        self._next_automation_check = now + .8
        focus = self.store.prefs['study'] or self.services.focus_active
        panels = any(p is not None and p.isVisible() for p in (self._panel, self._settings, self._skill_panel, self._service_panel))
        if panels or self._pointer_down:
            return
        if self.director.phase == 'idle':
            pending = self.director.take_pending(now)
            if pending:
                self.request_skill(pending)
                return
        chosen = self.director.choose_auto(now, visible=self.isVisible(), focus=focus or self._agent_busy,
                                            dnd=self.store.prefs['dnd'], attached=bool(self._attached_hwnd))
        if chosen and self.request_skill(chosen, 'auto') == 'started':
            return
        if now >= self.director.next_idle:
            self._idle_action()

    def _visual_tick(self):
        if not self._director_ready or not self.isVisible():
            return
        now = time.monotonic()
        dt = max(0, min(.075, now - self._last_tick))
        self._last_tick = now
        self.mood.tick(now, datetime.now().hour, self.store.prefs['study'])
        phase = self.director.phase
        if not self.body.held and (self.body.airborne or phase == 'skill' or self._dash.active(now) or abs(self.body.vx) > .25 or phase == 'landing'):
            self._air_tick(now, dt)
        if self.director.phase == 'skill':
            self._skill_tick(now)
        elif phase == 'action' and now >= self.director.deadline:
            self._finish_activity(now)
        elif phase == 'walk':
            if now >= self.director.deadline:
                self._finish_activity(now)
            else:
                area = self.screen().availableGeometry()
                nx = self.x() + self._walk_direction * max(1, round(30 * dt))
                if nx < area.left() or nx + self.width() > area.right() + 1:
                    self._walk_direction *= -1
                    self._facing = self._walk_direction
                    self._state_write = True
                    try:
                        Companion.set_state(self, 'running-right' if self._walk_direction == 1 else 'running-left', force=True)
                    finally:
                        self._state_write = False
                self._clamp_to_screen(nx, self.y())
                self.body.reset(self.x(), self.y())
        self._drain_skill_buffer(now)
        if not self.body.airborne and not self.body.held and now >= self.body.landing_until:
            self._automation(now)
        self._casts = deque((c for c in self._casts if now - c['started'] < c['life'] and
                             (c.get('retired') is None or now - c['retired'] < .18)), maxlen=12)
        while self._ghosts and now - self._ghosts[0][2] > .3:
            self._ghosts.popleft()
        interval = 33 if self.director.occupied or self._pointer_down or self.body.airborne or self._casts else 66
        if self._visual_timer.interval() != interval:
            self._visual_timer.setInterval(interval)
        self._refresh_effects(now)
        self.update()

    def _refresh_effects(self, now):
        if not self.skill_prefs.value['effects']:
            self._fx.clear()
            return
        base = {'now': now, 'scale': self.store.prefs['scale'], 'direction': self._facing,
                'pet': self.geometry(), 'ghosts': tuple(self._ghosts),
                'origin': (self.x()+self.width()/2, self.y()+self.height()/2),
                'target': (self.x()+self.width()/2, self.y()+self.height()/2)}
        items = []
        mask=None;raw_mask=None
        center = (self.x() + self.width()/2, self.y() + self.height()/2)
        for cast in self._casts:
            elapsed = now - cast['started']
            if elapsed < 0 or elapsed >= cast['life']:
                continue
            fade = max(0, 1 - (now - cast['retired']) / .18) if cast.get('retired') is not None else 1
            item = dict(base, kind=cast['kind'], elapsed=elapsed, alpha=fade, direction=cast['direction'])
            if 'world' in cast:
                item['scale']=cast['world'].scale
                item['mesh_size']=cast['size']
            if cast['kind'] == 'C':
                if elapsed >= .16 and not cast.get('released'):
                    area = self.screen().availableGeometry()
                    hand = (self.x()+self.width()*(.76 if cast['direction']>0 else .24), self.y()+self.height()*.50)
                    cast['origin'] = hand
                    w,h=cast['size'];world=cast['world']
                    cast['target'],world.smoke_radius,world.smoke_height=throw_target(
                        self.body.x,w,h,world.scale,cast['direction'],area,
                        # Restored/window-edge rests may be above the taskbar.
                        # Capture this support height once, never follow the pet.
                        self.y()+h*(.94 if self.body.airborne else 1))
                    cast['released'] = True
                    cast['world'].detach(cast['origin'],cast['target'])
                item.update(origin=cast['origin'], target=cast['target'])
                item['world_sample']=cast['world'].sample(now)
                if raw_mask is None:
                    raw_mask=QImage(self.size(),QImage.Format_ARGB32_Premultiplied);raw_mask.fill(Qt.transparent)
                    painter=QPainter(raw_mask);self._paint_body_raw(painter,now);painter.end()
                item['body_mask']=raw_mask
            elif cast['kind'] == 'X':
                scene_center=cast['world'].anchor
                item['scene_center'] = scene_center
                for i in range(5):
                    for key, release in ((('seq', i), 2.25 + i*.22), (('volley', i), 4.45)):
                        if elapsed >= release and key not in cast['release_centers']:
                            cast['release_centers'][key] = scene_center
                item['release_centers'] = cast['release_centers']
                if mask is None:mask=self.body_mask(now)
                item['body_mask']=mask
            elif cast['kind']=='E':
                item['direction']=self._facing
            items.append(item)
        mode = self.body.mode(now)
        if mode in ('rise', 'fall', 'drift', 'landing') and not self.body.held:
            items.insert(0, dict(base, kind=mode, elapsed=max(0, now-self.director.started)))
        if not items:
            self._fx.clear()
            return
        self._fx.present(dict(base, kind=items[-1]['kind'], elapsed=items[-1]['elapsed'], effects=items))

    def _pose_cell(self, now):
        phase, t = self.director.phase, now - self.director.started
        if phase == 'drag':
            return 0, int(t * 7) % 4
        if self.body and now < self.body.landing_until and not self.body.airborne:
            return 3, 0 if self.body.landing_until - now > .18 else 1
        if phase in ('rise', 'drift', 'fall'):
            return 1, int(t * 5) % 4
        if phase == 'landing':
            return 3, 0 if t < .20 else 1
        if self._dash.active(now) and now>=self._q_until:
            return (2,2)
        if phase != 'skill':return None
        skill = self.director.skill
        if skill != 'Q' and now < self._q_until:
            return (3, 1) if self._q_until-now > .13 else (1, 0)
        if self._dash.active(now):
            return (2,2)
        if skill == 'C':
            return (2, 0) if t < .16 else (2, 1)
        if skill == 'Q':
            return (1, int(t * 9) % 4)
        if skill == 'E':
            return (3, 0) if t < .055 and not self.body.airborne else (2, 2) if t < .44 else (1, 0) if self.body.airborne else (3, 2)
        if skill == 'X':
            return (2, 3) if t < 2.25 else (3, 3) if t < 5.1 else (1, 0) if self.body.airborne else (3, 2)
        return None

    def _current_pix(self, now):
        if (self._director_ready and self.director.phase == 'skill' and self.director.skill == 'X' and
                self._cast_combo and now - self.director.started >= 5.1 and self.store.prefs['skin'] == 'companion'):
            col = int((now - self.director.started - 5.1) * 4) % 4
            return self._atlases['companion'].frame(1, col), ('combo-celebration', 1, col)
        cell = self._pose_cell(now) if self._director_ready else None
        if cell and self.store.prefs['skin'] == 'companion':
            if self._skill_atlas:
                return self._skill_atlas.frame(*cell), ('skill-q', *cell)
            # Explicit, safe fallback: real jumping/waving poses, never surprised.
            row, col = (0, int((now - self.director.started) * 6) % 4)
            return self._atlases['motion'].frame(row, col), ('skill-art-fallback', row, col)
        if cell:
            phase = self.director.phase
            mapped = 'jumping' if phase in ('drag', 'rise', 'drift', 'fall', 'landing') or self.director.skill == 'Q' else 'running' if self.director.skill == 'E' else 'waving'
            row, count, _ = self.cfg.layout[mapped]
            col = int((now - self.director.started) * 7) % count
            return self.sheets['default'].frame(row, col), ('original-skill', mapped, col)
        return super()._current_pix(now)

    def paintEvent(self, event):
        if not self._director_ready:
            return super().paintEvent(event)
        now = time.monotonic()
        p = QPainter(self)
        self._paint_body(p, now)
        p.setPen(QPen(QColor('#d7ffef'), 1))
        p.setBrush(QColor('#126d69'))
        p.drawEllipse(self.pocket_rect())
        p.setPen(QColor('white'))
        p.setFont(QFont('Segoe UI Symbol', max(9, round(13 * self.store.prefs['scale']))))
        p.drawText(self.pocket_rect(), Qt.AlignCenter, '✦')

    def _paint_body_raw(self, p, now):
        pix, key = self._current_pix(now)
        token = (self.store.prefs['skin'], self.director.phase, self.director.skill,
                 self._action, self.current_state, self.director.serial, key[0])
        if token != self._phase_visual_token:
            self._phase_previous_pix = getattr(self, '_phase_last_pix', None)
            previous = self._phase_visual_token
            self._phase_fade = self.director.started if previous is None or previous[5] != self.director.serial else now
            self._phase_visual_token = token
        self._phase_last_pix = pix
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        breath = math.sin(now * 1.65) * .004
        t = now - self.director.started
        angle = math.sin(t * 8) * 4 if self.director.phase == 'drag' else math.sin(t * 2) * 2 if self.director.phase == 'drift' else 0
        if self.body and self.body.airborne:
            angle += max(-6, min(6, self.body.vx / 190))
        if self._action == 'dance':
            angle += math.sin(t * 8) * 3
        jump = math.sin(min(1, max(0, (now - self._action_start) / 1.4)) * math.pi) * self.height() * .07 if self._action == 'jump' else 0
        p.save()
        if self.director.phase == 'skill' and self._facing < 0:
            p.translate(self.width(), 0)
            p.scale(-1, 1)
        p.translate(self.width() / 2, self.height() * .94 - jump)
        p.rotate(angle)
        recoil = max(0, (self._q_until-now)/.24) if self.body and self.body.airborne else 0
        p.scale(1 - breath / 2 - .025*recoil, 1 + breath + .025*recoil)
        p.translate(-self.width() / 2, -self.height() * .94)
        target = QRectF(7, 7, self.width() - 14, self.height() - 14)
        fade = min(1, (now - self._phase_fade) / .12)
        if self._phase_previous_pix is not None and fade < 1:
            p.setOpacity(1 - fade)
            self._draw_pix(p, target, self._phase_previous_pix)
        p.setOpacity(fade if self._phase_previous_pix is not None and fade < 1 else 1)
        self._draw_pix(p, target, pix)
        p.restore()

    def body_mask(self, now):
        if self._body_mask_image.size() != self.size():
            self._body_mask_image = QImage(self.width(), self.height(), QImage.Format_ARGB32_Premultiplied)
        self._body_mask_image.fill(Qt.transparent)
        painter = QPainter(self._body_mask_image)
        self._paint_body(painter, now)
        painter.end()
        return self._body_mask_image

    def _start_drag(self, now):
        self.body.hold(self.x(), self.y())
        self._dash.started=-math.inf
        self._casts=deque((c for c in self._casts if c['kind'] in ('C','X')),maxlen=12)
        self._clear_attach()
        self._click_timer.stop()
        self._click_pending = None
        self.director.drag(now)
        self._action = self._motion = None
        self._walk_until = 0
        self._dragging = self._drag_moved = True
        self._ghosts.clear()
        self._fx.clear()
        self._base_idle()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        now = time.monotonic()
        self.director.interact(now)
        self._mark_interaction()
        self._click_timer.stop()
        self._click_pending = None
        self._double_click = self._ignore_release = False
        self._escaped_press = False
        self._pointer_down = True
        self._press_local = event.position()
        self._pocket_press = self.pocket_rect().contains(event.position())
        self._drag_origin = event.globalPosition().toPoint() - self.pos()
        self._drag_start_pos = event.globalPosition().toPoint()
        self._dragging = self._drag_moved = False
        self._last_pointer = (event.globalPosition(), now)
        self._release_velocity = (0.0, 0.0)
        if (self.director.phase in ('rise', 'fall', 'drift') or self.body.airborne) and not self._pocket_press:
            self._start_drag(now)
        if self.skill_prefs.value['enabled']:
            self.activateWindow()
            self.setFocus(Qt.MouseFocusReason)
        event.accept()

    def mouseMoveEvent(self, event):
        now = time.monotonic()
        if self._escaped_press and event.buttons() & Qt.LeftButton:
            event.accept()
            return
        if self._pointer_down and event.buttons() & Qt.LeftButton:
            if not self._drag_moved and (event.globalPosition().toPoint() - self._drag_start_pos).manhattanLength() > 6:
                self._start_drag(now)
            if self._drag_moved:
                if self._last_pointer:
                    point, stamp = self._last_pointer
                    dt = max(.008, now - stamp)
                    delta = event.globalPosition() - point
                    vx, vy = self._release_velocity
                    self._release_velocity = (.6 * vx + .4 * max(-650, min(650, delta.x() / dt)),
                                              .6 * vy + .4 * max(-500, min(500, delta.y() / dt)))
                    if abs(delta.x()) > 2:
                        self._facing = 1 if delta.x() >= 0 else -1
                point = event.globalPosition().toPoint() - self._drag_origin
                self._clamp_to_screen(point.x(), point.y())
                self.body.x, self.body.y = float(self.x()), float(self.y())
            self._last_pointer = (event.globalPosition(), now)
        elif (event.buttons() == Qt.NoButton and event.position().y() < self.height() * .4 and
              now - self._last_head_move > 2 and not self.director.critical and self.director.phase != 'skill'):
            self._last_head_move = now
            self.director.interact(now)
            self.mood.interact('head', now)
            self.play('happy', priority=40)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self._escaped_press:
            self._escaped_press = False
            self._pointer_down = self._dragging = self._drag_moved = False
            self._ignore_release = False
            self._click_pending = None
            event.accept()
            return
        now = time.monotonic()
        self._pointer_down = False
        moved = self._drag_moved
        self._dragging = self._drag_moved = False
        self._drag_origin = self._drag_start_pos = None
        if moved:
            found = None
            if self.store.prefs['window_attach']:
                try:
                    own = int(self.winId())
                    rect = legacy._win_rect(own)
                    found = legacy._find_top_edge_window((rect[0] + rect[2]) // 2, rect[3], own, 35)
                except (OSError, ValueError):
                    pass
            if found:
                self.body.reset(self.x(), self.y())
                self._finish_activity(now)
                self._attach_to_window(*found)
            else:
                self._vx, self._vy = self._release_velocity
                if not self._last_pointer or now - self._last_pointer[1] > .12:
                    self._vx = self._vy = 0
                self._vy = max(-180, self._vy)
                self._begin_fall(now)
        elif not self._double_click and not self._ignore_release:
            self._click_pending = 'pocket' if self._pocket_press else 'head' if self._press_local.y() < self.height() * .43 else 'poke'
            self._click_timer.start(QApplication.doubleClickInterval())
        self._release_velocity = (0.0, 0.0)
        self._ignore_release = False
        event.accept()

    def _single_click(self):
        kind, self._click_pending = self._click_pending, None
        if not kind or self._pointer_down:
            return
        if kind == 'pocket':
            self.open_pocket()
            return
        if self.director.critical or self.director.phase == 'skill':
            return
        mood = self.mood.interact(kind, time.monotonic())
        if mood == '生气':
            action = 'angry'
        elif kind == 'head':
            action = 'happy'
        else:
            choices = [s for s in ('curious', 'wave', 'jump', 'dance', 'coffee', 'cat', 'phone') if s != self._last_idle_body]
            action = legacy.random.choice(choices)
            self._last_idle_body = action
        if self.play(action, priority=55 if action == 'angry' else 40):
            self.feedback_sound()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self._click_timer.stop()
        self._click_pending = None
        self._pointer_down = False
        self._double_click = self._ignore_release = True
        self.director.interact(time.monotonic())
        action = self.store.prefs['double_click']
        if action == 'pocket':
            self.open_pocket()
        else:
            self.play(action, priority=45)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._direction_order.clear()
            self._control_mode = False
            self.clearFocus()
            event.accept()
            return
        if not self.skill_prefs.value['enabled']:
            return super().keyPressEvent(event)
        if event.isAutoRepeat():
            event.accept()
            return
        combined = event.keyCombination().toCombined()
        if event.key() in self._pressed_keys:
            event.accept()
            return
        for skill, key in self.skill_prefs.value['keys'].items():
            if combined == key_parts(key)[0]:
                self._pressed_keys.add(event.key())
                self.request_skill(skill)
                event.accept()
                return
        if event.key() in (Qt.Key_A,Qt.Key_D) and event.modifiers()==Qt.NoModifier:
            if event.key() not in self._direction_order:
                self._direction_order.append(event.key())
            now=time.monotonic()
            if self._dash.active(now) and now-self._dash.started<.08:
                self._dash.heading=float(self._selected_direction())
                self._dash.desired=self._selected_direction()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat():
            self._pressed_keys.discard(event.key())
            if event.key() in self._direction_order:self._direction_order.remove(event.key())
        event.accept()

    def focusOutEvent(self, event):
        self._pressed_keys.clear()
        self._direction_order.clear()
        self._control_mode = False
        super().focusOutEvent(event)

    def enter_skill_control(self):
        if not self.skill_prefs.value['enabled']:
            self.show_message('Jett', '技能快捷键已关闭，可从“技能与快捷键设置”开启；右键菜单仍可手动释放。')
            return
        self._control_mode = True
        self.activateWindow()
        self.setFocus(Qt.OtherFocusReason)
        self.director.interact(time.monotonic())
        labels = ' · '.join(self.skill_prefs.value['keys'][k] + ' ' + SKILL_NAMES[k].split()[0] for k in SKILLS)
        self.show_message('Jett', '技能控制：' + labels + '。Esc 退出；失去焦点后不接收普通按键。')

    def open_skill_settings(self):
        self.director.interact(time.monotonic())
        if self._skill_panel:
            self._skill_panel.close()
            self._skill_panel.deleteLater()
        self._skill_panel = SkillPanel(self)
        self._skill_panel.show()

    def _show_menu(self, pos):
        if not self._director_ready:
            return super()._show_menu(pos)
        self.director.interact(time.monotonic())
        menu = legacy.PetMenu(self)
        menu.setStyleSheet('QMenu{background:#f7fafb;color:#223c49;padding:6px;}QMenu::item{padding:8px 16px;}QMenu::item:selected{background:#dceee9;}')
        menu.addAction('Jett · '+self.mood.name).setEnabled(False)
        if hasattr(self,'open_chat'):
            menu.addAction('与捷风聊天',self.open_chat)
            menu.addAction('AI 模型配置',self.open_ai_settings)
        skills = menu.addMenu('捷风技能')
        for skill in SKILLS:
            skills.addAction(SKILL_NAMES[skill] + '  [' + self.skill_prefs.value['keys'][skill] + ']',
                             lambda checked=False, s=skill: self.request_skill(s))
        skills.addSeparator()
        skills.addAction('进入技能控制（Esc 退出）', self.enter_skill_control)
        skills.addAction('技能 / 按键 / 自主释放设置', self.open_skill_settings)
        menu.addAction('神秘口袋 / 收藏 / 历史', self.open_pocket)
        actions = menu.addMenu('动作与道具')
        for key, label in ACTION_NAMES.items():
            actions.addAction(label, lambda checked=False, selected=key: self.play(selected, priority=30))
        for page in ('机会雷达', '天气精灵', '英语搭子'):
            menu.addAction(page, lambda checked=False, p=page: self.open_service(p))
        tools = menu.addMenu('学习与效率')
        for page in ('番茄钟', '待办提醒', '随手记录', '每日知识', '快捷入口'):
            tools.addAction(page, lambda checked=False, p=page: self.open_service(p))
        settings = menu.addMenu('设置')
        settings.addAction('角色外观与互动', self.open_settings)
        settings.addAction('技能与快捷键', self.open_skill_settings)
        settings.addAction('信息服务与通知', lambda: self.open_service('服务设置'))
        menu.addAction('原有动作 / 设置 / 其他功能', lambda: super(JettCompanion, self)._show_menu(pos))
        menu.addSeparator()
        menu.addAction('隐藏到托盘', self._hide_to_tray)
        menu.addAction('退出', QApplication.instance().quit)
        menu.exec(pos)

    def save_position(self):
        if self._director_ready and (self.director.occupied or self.body.airborne or self.body.held):
            self._position_timer.start(1000)
            return
        super().save_position()

    def apply_preferences(self):
        if self._director_ready and (self.director.critical or self.director.phase == 'skill'):
            self._deferred_preferences = True
            return
        super().apply_preferences()
        if self._director_ready:
            self._pointer_down = self._dragging = self._drag_moved = False
            self.director.pending = None
            self._finish_activity(time.monotonic())

    def _hide_panels(self):
        super()._hide_panels()
        if self._skill_panel:
            self._skill_panel.hide()

    def hideEvent(self, event):
        if self._director_ready:
            self._casts.clear()
            self._dash.started=-math.inf
            self._direction_order.clear()
            self._ghosts.clear()
            self.body.reset(self.x(), self.y())
            self._escaped_press = False
            self._fx.clear()
            self._hotkeys.unregister()
            self._pointer_down = self._dragging = self._drag_moved = False
            self.director.pending = None
            self._finish_activity(time.monotonic())
            self._pressed_keys.clear()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self._director_ready:
            self.director.auto_after = time.monotonic() + 90
            self._hotkeys.configure(self.skill_prefs.value)

    def shutdown_skills(self):
        if not self._director_ready:
            return
        self._casts.clear()
        self._dash.started=-math.inf
        self._direction_order.clear()
        self.body.reset(self.x(), self.y())
        self._fx.clear()
        self._hotkeys.close()
        self._pointer_down = self._dragging = self._drag_moved = False
        self._action = self._motion = None
        self._walk_until = 0
        self.director.pending = None
        self.director.idle(time.monotonic())
        self._visual_timer.stop()

    def _sync_body_position(self):
        if self.body is not None and not self.body.airborne and not self.body.held:
            # QWidget uses integer pixels; preserve the integrator's fractional
            # position unless an external preference/attachment actually moved it.
            if abs(self.body.x-self.x())>1.01 or abs(self.body.y-self.y())>1.01:
                self.body.x, self.body.y = float(self.x()), float(self.y())

    def _selected_direction(self):
        # First-held wins while both A/D are down; releasing it selects the other.
        if not self._direction_order:return None
        return -1 if self._direction_order[0]==Qt.Key_A else 1

    def _request_dash(self, now, source):
        if now-self.director.last_skill['E']<.28:return 'cooldown'
        if source=='auto' and self.director.phase!='idle':return 'busy'
        direction=self._selected_direction() if source=='manual' else None
        if direction is None:
            area=self.screen().availableGeometry()
            _,direction=dash_target(self.x(),area.left(),area.right()-self.width()+1,self._facing,260*self.store.prefs['scale'])
        self._dash.start(now,direction)
        scale=self.store.prefs['scale']
        self.body.vx=max(-1180*scale,min(1180*scale,self.body.vx+direction*220*scale))
        self.director.last_skill['E']=now
        self.director.auto_after=now+self.director.rng.uniform(90,140)
        if source=='manual':self.director.interact(now)
        if self.director.phase!='skill' or self.director.skill in ('Q','E'):
            self.director.enter('skill',now,.58,skill='E',source=source,priority=80 if source=='manual' else 60)
        self.director.pending=None
        self._action=None;self._walk_until=0;self._motion=True
        self._clear_attach();self._click_timer.stop();self._click_pending=None
        self._cast_origin=(self.x()+self.width()/2,self.y()+self.height()/2)
        self._cast_target=(self._cast_origin[0]+direction*260*scale,self._cast_origin[1])
        self._new_cast('E',now)
        self._base_idle();self._visual_timer.setInterval(33);self.update()
        return 'started'

    def _smoke_samples(self, now):
        if not self.skill_prefs.value['effects']:return []
        rect=(self.x(),self.y(),self.width(),self.height())
        samples=[]
        for cast in self._casts:
            if cast['kind']=='C' and 'world' in cast:
                sample=cast['world'].sample(now)
                if intersects_smoke(sample,rect):samples.append(sample)
        return samples

    def _paint_body(self, p, now):
        samples=self._smoke_samples(now)
        if not samples:
            self._paint_body_raw(p,now)
            return
        key=(int(now*30),self.geometry().getRect(),self.director.serial,self._facing,
             self._q_until,tuple((s['center'],round(s['radius'],1),round(s['height'],1),round(s['base_y'],1),round(s['density'],2)) for s in samples))
        if key==self._fog_frame_key:
            p.drawImage(0,0,self._fog_frame_image)
            return
        raw=QImage(self.size(),QImage.Format_ARGB32_Premultiplied);raw.fill(Qt.transparent)
        painter=QPainter(raw);self._paint_body_raw(painter,now);painter.end()
        field=QImage(self.size(),QImage.Format_ARGB32_Premultiplied);field.fill(Qt.transparent)
        painter=QPainter(field);painter.setRenderHint(QPainter.Antialiasing)
        for sample in samples:
            fill_density(painter,sample,(self.x(),self.y()))
        painter.end()
        # Spatial low-pass layer, masked by local smoke density. The clear part
        # of the sprite is untouched; no whole-character opacity toggle is used.
        blurred=raw.scaled(max(1,self.width()//6),max(1,self.height()//6),Qt.IgnoreAspectRatio,Qt.SmoothTransformation)
        blurred=blurred.scaled(self.size(),Qt.IgnoreAspectRatio,Qt.SmoothTransformation)
        # Historical haze leaves a blurred silhouette in dense overlap, while
        # attenuating the clear layer locally. Never hide the whole actor.
        painter=QPainter(blurred);painter.setCompositionMode(QPainter.CompositionMode_DestinationIn);painter.drawImage(0,0,field);painter.end()
        result=raw.copy();painter=QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationOut);painter.drawImage(0,0,field)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver);painter.setOpacity(.30);painter.drawImage(0,0,blurred);painter.end()
        self._fog_frame_key=key;self._fog_frame_image=result
        p.drawImage(0,0,result)

    def _new_cast(self, skill, now):
        limit = 3 if skill == 'Q' else 4 if skill == 'C' else 2
        same = [c for c in self._casts if c['kind'] == skill and c.get('retired') is None]
        for cast in same[:max(0, len(same) - limit + 1)]:
            cast['retired'] = now
        cast={'kind': skill, 'started': now,
                            'life': {'C': 3.8, 'Q': .60, 'E': .90, 'X': 5.8}[skill],
                            'origin': self._cast_origin, 'target': self._cast_target,
                            'direction': self._facing, 'release_centers': {}}
        if skill in ('C','X'):
            cast['size']=(self.width(),self.height())
            world=WorldEffect(skill,now,self._cast_origin,self._cast_target,self.store.prefs['scale'])
            if skill=='C':world.smoke_radius,world.smoke_height=smoke_dimensions(self.width(),self.height())
            if skill=='X':
                area=self.screen().availableGeometry();reach=self.width()*1.12+18*self.store.prefs['scale']
                world.anchor=(max(area.left()+reach,min(area.right()-reach,self.x()+self.width()/2)),
                              max(area.top()+self.height()*.58+40*self.store.prefs['scale'],
                                  min(self.y()+self.height()/2,area.bottom()-(self.height()*.34+36*self.store.prefs['scale'])*1.2-8)))
            cast['world']=world
            cast['release_centers']=world.release_centers
        self._casts.append(cast)

    def _retire_cast(self, skill, now):
        for cast in self._casts:
            if cast['kind'] == skill and cast.get('retired') is None:
                cast['retired'] = now

    def _escape_drag(self, now):
        self._escaped_press = True
        self._ignore_release = True
        self._pointer_down = self._dragging = self._drag_moved = False
        self._drag_origin = self._drag_start_pos = self._last_drag_x = None
        self._last_pointer = None
        self._release_velocity = (0.0, 0.0)
        self._click_timer.stop()
        self._click_pending = None
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        # Qt also has an implicit Win32 capture during a real button drag.
        # Release only our own HWND; never change another application's capture.
        import ctypes
        user = ctypes.windll.user32
        user.GetCapture.restype = ctypes.c_void_p
        if user.GetCapture() == int(self.winId()):
            user.ReleaseCapture()
        area = self.screen().availableGeometry()
        self.body.release(self.x(), self.y(), physical=True,
                          floor=area.bottom()-self.height()+1, now=now)
        self.director.enter(self.body.mode(now), now, priority=90)
        self._clear_attach()

    def _drain_skill_buffer(self, now):
        pending = self.director.pending
        if pending is None:
            return
        skill, stamp = pending
        if now - stamp > 1.2:
            self.director.pending = None
            return
        allowed = self.director.phase in ('idle', 'rise', 'fall', 'drift')
        if self.director.phase == 'skill':
            elapsed = now-self.director.started
            allowed = self.director.skill != skill and elapsed >= {'Q': .04, 'C': .25, 'E': .40, 'X': .48}[self.director.skill]
        if allowed and not self._pointer_down:
            self.director.pending = None
            self.request_skill(skill)
