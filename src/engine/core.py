"""Pure local state, surprise selection and motion. No network or screen access."""
from __future__ import annotations

import copy
import json
import math
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

DEFAULTS = {
    "scale": 1.0, "opacity": 1.0, "frequency": "低", "sound": False,
    "dnd": False, "study": False, "skin": "companion", "physics": True,
    "edge_walk": False, "window_attach": False, "position": None,
    "double_click": "dance", "agent_links": True, "active_surprises": False,
    "autostart": False,
}


def safe_url(url):
    if not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        return parts.scheme == "https" and bool(parts.hostname) and not parts.username
    except ValueError:
        return False


def valid_item(item):
    return (isinstance(item, dict) and
            all(isinstance(item.get(key), str) for key in ("id", "title", "text", "category")) and
            all(isinstance(item.get(key, ""), str) for key in
                ("source", "answer", "kind", "verified_at", "drawn_at", "action")))


def reject_nonfinite(value):
    raise ValueError("non-finite JSON number: " + value)


def clean_preferences(raw):
    result = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return result
    for key in ("scale", "opacity"):
        value = raw.get(key, result[key])
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            result[key] = max(0.55 if key == "scale" else 0.25,
                              min(1.8 if key == "scale" else 1.0, value))
    for key in ("sound", "dnd", "study", "physics", "edge_walk", "window_attach",
                "agent_links", "active_surprises", "autostart"):
        if isinstance(raw.get(key), bool):
            result[key] = raw[key]
    for key, choices in {"frequency": ("关闭", "低", "中", "高"),
                         "skin": ("original", "companion"),
                         "double_click": ("dance", "jump", "pocket")}.items():
        if raw.get(key) in choices:
            result[key] = raw[key]
    pos = raw.get("position")
    if (isinstance(pos, list) and len(pos) == 2 and
            all(isinstance(n, int) and not isinstance(n, bool) and abs(n) < 100000 for n in pos)):
        result["position"] = pos
    return result


class LocalStore:
    """Bounded history; atomically replace only our own state, never original pet.json."""
    def __init__(self, path: Path):
        self.path = Path(path)
        self.warning = None
        self.data = {"schema": 1, "preferences": copy.deepcopy(DEFAULTS),
                     "history": [], "favorites": {}, "bags": {}, "last_id": None}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"), parse_constant=reject_nonfinite)
                if not isinstance(loaded, dict) or loaded.get("schema") != 1:
                    raise ValueError("unsupported state schema")
                for name, kind in (("history", list), ("favorites", dict), ("bags", dict)):
                    if not isinstance(loaded.get(name, self.data[name]), kind):
                        raise ValueError("invalid " + name)
                self.data.update(loaded)
                invalid_entries = (any(not valid_item(item) for item in self.data["history"]) or
                                   any(not valid_item(item) for item in self.data["favorites"].values()))
                if invalid_entries:
                    backup = self.path.with_name(self.path.name + ".recovery-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
                    backup.write_bytes(self.path.read_bytes())
                    self.warning = "部分卡片记录异常，完整原文件已备份；其余记录已保留。"
                self.data["history"] = [item for item in self.data["history"] if valid_item(item)][-400:]
                self.data["favorites"] = {k: v for k, v in self.data["favorites"].items()
                                          if valid_item(v)}
            except (OSError, ValueError, TypeError) as exc:
                # Keep original bytes untouched; do not silently replace an unsupported/corrupt file.
                backup = self.path.with_name(self.path.name + ".recovery-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
                try:
                    backup.write_bytes(self.path.read_bytes())
                    self.warning = "状态文件异常，原文件已另存备份，已启用恢复状态。"
                except OSError:
                    raise OSError("状态文件无法备份，停止写入以保护原数据") from exc
        self.data["preferences"] = clean_preferences(self.data.get("preferences"))

    @property
    def prefs(self):
        return self.data["preferences"]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        encoded = json.dumps(self.data, ensure_ascii=False, indent=2, allow_nan=False)
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows scanners can briefly hold a file without delete sharing. Retry only
        # sharing/access errors, bounded to 85ms; persistent failures still surface.
        for attempt, delay in enumerate((.01, .025, .05, 0)):
            try:
                os.replace(temporary, self.path)
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 3:
                    raise
                time.sleep(delay)

    def set_preferences(self, changes):
        previous = copy.deepcopy(self.data)
        self.data["preferences"] = clean_preferences({**self.prefs, **changes})
        try:
            self.save()
        except OSError:
            self.data = previous
            raise

    def toggle_favorite(self, item):
        previous = copy.deepcopy(self.data)
        favorites = self.data["favorites"]
        if item["id"] in favorites:
            del favorites[item["id"]]
        else:
            favorites[item["id"]] = copy.deepcopy(item)
        try:
            self.save()
        except OSError:
            self.data = previous
            raise
        return item["id"] in favorites


class Pocket:
    def __init__(self, store, items, rng=None):
        self.store, self.rng = store, rng or random.Random()
        self.items = {item["id"]: item for item in items}
        if len(self.items) != len(items):
            raise ValueError("duplicate pocket ids")

    @property
    def categories(self):
        return sorted({item["category"] for item in self.items.values()})

    def draw(self, category="全部"):
        eligible = {key for key, item in self.items.items()
                    if category == "全部" or item["category"] == category}
        if not eligible:
            raise ValueError("这个分类暂时没有内容")
        previous = copy.deepcopy(self.store.data)
        bags = self.store.data["bags"]
        raw_bag = bags.get(category, [])
        bag = list(dict.fromkeys(key for key in raw_bag if isinstance(key, str) and key in eligible)) if isinstance(raw_bag, list) else []
        if not bag:
            bag = sorted(eligible)
            self.rng.shuffle(bag)
        # Also avoid cross-category immediate repetition, without consuming unseen cards.
        last = self.store.data.get("last_id")
        if len(bag) > 1 and bag[-1] == last:
            bag[-1], bag[0] = bag[0], bag[-1]
        selected = bag.pop()
        bags[category] = bag
        self.store.data["last_id"] = selected
        item = copy.deepcopy(self.items[selected])
        item["drawn_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self.store.data["history"] = (self.store.data["history"] + [item])[-400:]
        try:
            self.store.save()
        except OSError:
            self.store.data = previous
            raise
        return item


class Mood:
    def __init__(self):
        self.name = "好奇"
        self.until = 0.0
        self.pokes = []
        self.last_interaction = 0.0

    def interact(self, kind, now):
        self.last_interaction = now
        if kind == "poke":
            self.pokes = [t for t in self.pokes if now - t < 3.0] + [now]
            self.name = "生气" if len(self.pokes) >= 4 else "好奇"
        else:
            self.pokes = []
            self.name = {"head": "开心", "drag": "惊讶", "pocket": "好奇",
                         "dance": "开心", "shy": "害羞"}.get(kind, "开心")
        self.until = now + (8 if self.name == "生气" else 5)
        return self.name

    def tick(self, now, hour, study=False):
        if now >= self.until:
            self.name = "专注" if study else ("困倦" if hour >= 22 or hour < 7 else
                        "无聊" if now - self.last_interaction > 180 else "好奇")
        return self.name


@dataclass
class Motion:
    x: float
    y: float
    vx: float = 0.0
    vy: float = 0.0
    active: bool = True
    bounces: int = 0

    def step(self, dt, bounds):
        """Substeps bound large event-loop gaps; velocity uses pixels / second."""
        dt = max(0.0, min(float(dt), 0.1))
        left, top, right, bottom = bounds
        landed = False
        count = max(1, math.ceil(dt / (1 / 120)))
        for _ in range(count):
            step = dt / count
            self.vy = min(1150, self.vy + 1250 * step)
            self.x += self.vx * step
            self.y += self.vy * step
            self.vx *= math.exp(-1.7 * step)
            if self.x <= left or self.x >= right:
                self.x = max(left, min(right, self.x))
                self.vx *= -0.42
            if self.y < top:
                self.y, self.vy = top, abs(self.vy) * 0.3
            if self.y >= bottom:
                self.y = bottom
                if abs(self.vy) > 100 and self.bounces < 2:
                    self.vy *= -0.32
                    self.bounces += 1
                    landed = True
                else:
                    self.vy = 0
                    self.vx *= math.exp(-9 * step)
                    if abs(self.vx) < 8:
                        self.vx = 0
                        self.active = False
        return landed
