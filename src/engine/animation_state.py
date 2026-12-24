"""Single-owner animation arbitration and bounded idle/skill scheduling. No Qt."""
from __future__ import annotations

import copy
import json
import math
import os
import random
import time
from collections import deque
from pathlib import Path

SKILLS = ('C', 'Q', 'E', 'X')
SKILL_NAMES = {'C': '瞬云 Cloudburst', 'Q': '凌空 Updraft', 'E': '逐风 Tailwind', 'X': '飓刃 Blade Storm'}
DURATIONS = {'C': 3.8, 'Q': .95, 'E': 1.2, 'X': 5.8}
CRITICAL = frozenset(('drag', 'rise', 'fall', 'drift', 'landing'))
DEFAULT_SETTINGS = {'enabled': True, 'keys': dict(zip(SKILLS, SKILLS)),
                    'global_keys': False, 'auto': '正常', 'combos': True,
                    'drift': True, 'effects': True}


class SkillPreferences:
    """A separate file; never rewrites the old character/service preferences."""
    def __init__(self, path):
        self.path = Path(path)
        self.warning = ''
        self.value = copy.deepcopy(DEFAULT_SETTINGS)
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(raw, dict):
                    raise ValueError('invalid settings')
                self.value = self.clean(raw)
            except (ValueError, OSError) as exc:
                backup = self.path.with_name(self.path.name + '.recovery-' + str(time.time_ns()))
                backup.write_bytes(self.path.read_bytes())
                self.warning = '技能设置异常，原文件已备份；使用安全默认设置。'

    @staticmethod
    def clean(raw):
        result = copy.deepcopy(DEFAULT_SETTINGS)
        for name in ('enabled', 'global_keys', 'combos', 'drift', 'effects'):
            if isinstance(raw.get(name), bool):
                result[name] = raw[name]
        if raw.get('auto') in ('关闭', '安静', '正常', '活跃'):
            result['auto'] = raw['auto']
        keys = raw.get('keys')
        if isinstance(keys, dict) and set(keys) == set(SKILLS):
            # Full Qt key validation takes place in the UI/hotkey adapter.
            values = [keys[k] for k in SKILLS]
            if all(isinstance(v, str) and 0 < len(v) < 40 for v in values) and len(set(values)) == 4:
                result['keys'] = dict(keys)
        return result

    def save(self, value):
        cleaned = self.clean(value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.tmp')
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(cleaned, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt, delay in enumerate((.01, .025, .05, 0)):
            try:
                os.replace(temp, self.path)
                break
            except OSError as exc:
                if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 3:
                    raise
                time.sleep(delay)
        self.value = cleaned


class Director:
    """Exactly one phase, one optional manual request and no delayed callbacks."""
    def __init__(self, now=0.0, rng=None):
        self.rng = rng or random.Random()
        self.phase = 'idle'
        self.skill = None
        self.source = ''
        self.action = None
        self.started = now
        self.deadline = math.inf
        self.serial = 0
        self.pending = None
        self.priority = 0
        self.history = deque(maxlen=160)
        self.last_interaction = now
        self.quiet_until = now
        self.last_skill = {k: -math.inf for k in SKILLS}
        self.auto_after = now + 90
        self.auto_due = {}
        self.next_idle = math.inf
        self.reset_auto(now, '正常')

    @property
    def critical(self):
        return self.phase in CRITICAL

    @property
    def occupied(self):
        return self.phase != 'idle'

    def enter(self, phase, now, duration=math.inf, *, skill=None, source='', action=None, priority=0):
        self.serial += 1
        self.phase, self.started, self.deadline = phase, now, now + duration
        self.skill, self.source, self.action, self.priority = skill, source, action, priority
        self.history.append((self.serial, phase, skill, source))
        return self.serial

    def idle(self, now, expected=None):
        if expected is not None and expected != self.serial:
            return False
        self.enter('idle', now)
        self.quiet_until = max(self.quiet_until, now + 1.4)
        return True

    def interact(self, now):
        self.last_interaction = now

    def drag(self, now):
        self.pending = None
        self.interact(now)
        return self.enter('drag', now, priority=100)

    def request_action(self, action, now, duration, priority=20):
        if self.critical or self.phase == 'skill' or now < self.quiet_until:
            return False
        if self.phase == 'action' and (self.priority >= priority or now - self.started < .35):
            return False
        self.enter('action', now, duration, action=action, priority=priority)
        return True

    def request_skill(self, skill, now, source='manual', pointer_down=False, *, allow_air=False, interrupt=False):
        airborne_request = allow_air and source == 'manual' and self.phase in ('rise', 'fall', 'drift')
        if skill not in SKILLS or (self.critical and not airborne_request) or pointer_down:
            return 'blocked'
        if now - self.last_skill[skill] < .9:
            return 'cooldown'
        if self.phase == 'skill' and not interrupt:
            if source == 'manual' and self.skill != skill and self.pending is None:
                self.pending = (skill, now)
                return 'queued'
            return 'busy'
        if source == 'auto' and (self.phase != 'idle' or now < self.quiet_until):
            return 'busy'
        self.last_skill[skill] = now
        self.auto_after = now + self.rng.uniform(90, 140)
        self.enter('skill', now, DURATIONS[skill], skill=skill, source=source, priority=80 if source == 'manual' else 60)
        if source == 'manual':
            self.interact(now)
        return 'started'

    def request_impulse(self, now, source='manual'):
        if now - self.last_skill['Q'] < .18:
            return 'cooldown'
        if source == 'auto' and self.phase != 'idle':
            return 'busy'
        self.last_skill['Q'] = now
        self.auto_after = now + self.rng.uniform(90, 140)
        if source == 'manual':
            self.interact(now)
        # Q adds motion without canceling a C/E/X already in progress.
        if self.phase != 'skill' or self.skill == 'Q':
            self.enter('skill', now, .28, skill='Q', source=source, priority=80 if source == 'manual' else 60)
        return 'started'

    def take_pending(self, now, max_age=12, allow_air=False):
        if (self.phase != 'idle' and not (allow_air and self.phase in ('rise', 'fall', 'drift'))) or not self.pending:
            return None
        skill, requested = self.pending
        self.pending = None
        if now - requested > max_age:
            return None
        return skill

    def reset_auto(self, now, mode):
        factor = {'安静': 2.0, '正常': 1.0, '活跃': .55}.get(mode)
        self.auto_due = {k: now + self._skill_wait(k, factor or 1) for k in SKILLS}
        self.auto_mode = mode
        self.auto_after = max(self.auto_after, now + 90)

    def _skill_wait(self, skill, factor):
        mean = {'C': 450, 'Q': 690, 'E': 900, 'X': 2700}[skill] * factor
        return max(60 * factor, self.rng.expovariate(1 / mean))

    def choose_auto(self, now, *, visible=True, focus=False, dnd=False, attached=False):
        if (self.auto_mode == '关闭' or not visible or focus or dnd or attached or
                self.phase != 'idle' or now < max(self.auto_after, self.quiet_until) or
                now - self.last_interaction < 30):
            return None
        eligible = [k for k in SKILLS if now >= self.auto_due[k]]
        if not eligible:
            return None
        # Independent waiting times make X intrinsically rarer than the basic skills.
        selected = min(eligible, key=self.auto_due.get)
        factor = {'安静': 2.0, '正常': 1.0, '活跃': .55}[self.auto_mode]
        self.auto_due[selected] = now + self._skill_wait(selected, factor)
        return selected

    def schedule_idle(self, now, frequency, quiet=False):
        limits = {'低': (25, 55), '中': (12, 30), '高': (6, 15)}
        self.next_idle = (now + self.rng.uniform(*limits[frequency]) * (3 if quiet else 1)
                          if frequency in limits else math.inf)


def dash_target(x, left, right, direction, distance):
    """Logical screen coordinates, including negative monitor origins."""
    direction = 1 if direction >= 0 else -1
    room = right - x if direction == 1 else x - left
    other = x - left if direction == 1 else right - x
    if room < min(70, distance * .35) and other > room:
        direction *= -1
        room = other
    return max(left, min(right, x + direction * min(distance, max(0, room)))), direction


def smooth(value):
    t = max(0.0, min(1.0, value))
    return t * t * (3 - 2 * t)
