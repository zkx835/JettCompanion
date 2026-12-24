#!/usr/bin/env python3
"""
WorkBuddy Pet Runtime · 通用桌宠引擎
====================================
从 ~/.workbuddy/pets/<pet_id>/ 加载 pet.json + sprite，启动一只联动 WorkBuddy 的桌宠。

用法：
    python3 wb_pet_runtime.py <pet_id>

pet.json 必填字段：
    id, displayName, spritesheetPath
可选字段（带默认值）：
    frameWidth=192, frameHeight=208, sheetCols=8,
    displayScale=0.85, animFps=8, pollIntervalMs=2000,
    layout={state:[row,count,mode]} 覆盖默认状态布局
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import ctypes
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QPoint, QRect, Signal, QObject
from PySide6.QtGui import (
    QAction,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPixmap,
    QColor,
    QPen,
    QPolygon,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget, QLabel, QVBoxLayout, QSystemTrayIcon

HOME = Path.home()
DB_PATH = HOME / ".workbuddy" / "workbuddy.db"
PETS_ROOT = HOME / ".workbuddy" / "pets"

DEFAULT_LAYOUT = {
    "idle":          (0, 6, "loop"),
    "running-right": (1, 8, "loop"),
    "running-left":  (2, 8, "loop"),
    "waving":        (3, 4, "once"),
    "jumping":       (4, 5, "once"),
    "failed":        (5, 8, "loop"),
    "waiting":       (6, 6, "loop"),
    "running":       (7, 6, "loop"),
    "review":        (8, 6, "loop"),
    "thinking":      (6, 6, "loop"),  # 复用 waiting 行；思考优先级最高
    "fall":          (0, 8, "fall"),  # 额外精灵表 drop-panic-recover.webp，自定义掉落逻辑
}

WB_STATUS_TO_ANIM = {
    "working":   "running",
    "Pending":   "waiting",
    "pending":   "waiting",
    "Completed": "jumping",
    "completed": "jumping",
    "Failed":    "failed",
    "failed":    "failed",
    "Error":     "failed",
    "error":     "failed",
    "Cancelled": "failed",
    "cancelled": "failed",
    "Terminated": "failed",
    "terminated": "failed",
}

# 掉落物理参数（基于时间积分，帧率无关，下落过程流畅自然）
FALL_TICK_MS = 16            # 掉落过程的定时器刷新间隔（~60fps），保证流畅
FALL_GRAVITY = 1260.0       # 重力加速度 px/s^2（越大掉得越快）= 原 1800 的 0.7 倍
FALL_VMAX = 1120.0          # 终端速度上限 px/s = 原 1600 的 0.7 倍
FALL_RECOVER_FRAME_MS = 500 # 着地恢复每帧时长（3→4→5→6→7，共 2.5s）

# ---------------------------------------------------------------------------
# 应用上边框吸附辅助（仅 Windows 平台有效）
# 桌宠被拖到某应用窗口上边框附近并松手时，自动吸附并坐到该窗口上边框上，
# 之后跟随该窗口的移动/缩放。实现依赖 Win32 API 枚举顶层窗口。
# ---------------------------------------------------------------------------
_USER32 = ctypes.windll.user32
# 64 位句柄必须显式声明，否则 ctypes 默认按 int 截断
_USER32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_USER32.GetWindow.restype = ctypes.c_void_p
_USER32.GetDesktopWindow.restype = ctypes.c_void_p
_USER32.IsZoomed.argtypes = [ctypes.c_void_p]
_USER32.IsZoomed.restype = ctypes.c_int
# 64 位 HWND 必须显式按指针传递，否则 ctypes 默认按 32 位 int 截断句柄高位，
# 导致 IsWindow/IsWindowVisible/GetWindowRect 在窗口关闭/隐藏后偶发误判为“仍存在”，
# 桌宠继续吸附在已消失窗口的残留位置上 → 关闭窗口后还坐在半空（那条线还能坐）。
_USER32.IsWindow.argtypes = [ctypes.c_void_p]
_USER32.IsWindow.restype = ctypes.c_int
_USER32.IsWindowVisible.argtypes = [ctypes.c_void_p]
_USER32.IsWindowVisible.restype = ctypes.c_int
_USER32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_USER32.GetWindowRect.restype = ctypes.c_int
_USER32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
_USER32.GetClassNameW.restype = ctypes.c_int
# 下列函数用于过滤"假可见"窗口（cloaked / 工具窗 / 完全透明覆盖层）
_USER32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
_USER32.GetWindowLongW.restype = ctypes.c_int
_USER32.GetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_byte), ctypes.c_void_p]
_USER32.GetLayeredWindowAttributes.restype = ctypes.c_int


def _win_rect(hwnd):
    """返回窗口在物理像素下的 (left, top, right, bottom)。"""
    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    r = _RECT()
    _USER32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _win_class(hwnd):
    buf = ctypes.create_unicode_buffer(260)
    _USER32.GetClassNameW(hwnd, buf, 260)
    return buf.value


# DWM 用于检测"被遮盖(cloaked)"的窗口。cloaked 窗口的 WS_VISIBLE 仍为 TRUE，
# 但被 DWM 隐藏（虚拟桌面后台的 UWP/应用框架窗、Peek 预览、Invisible 等）。
# IsWindowVisible 会据此谎报为"可见"，导致桌宠"坐"在一个根本看不到的窗口上
# （表现为某固定位置凭空能坐下）。必须显式用 DWMWA_CLOAKED 排除。
_DWM = ctypes.windll.dwmapi
_DWM.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
_DWM.DwmGetWindowAttribute.restype = ctypes.c_long
_DWMWA_CLOAKED = 14
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x80
_WS_EX_LAYERED = 0x80000


def _is_cloaked(hwnd):
    val = ctypes.c_int(0)
    res = _DWM.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return res == 0 and val.value != 0


def _is_toolwindow(hwnd):
    try:
        ex = _USER32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    except Exception:
        return False
    return bool(ex & _WS_EX_TOOLWINDOW)


def _is_fully_transparent(hwnd):
    """分层(LAYERED)且整体 alpha=0 的完全透明覆盖层 —— 常见幽灵覆盖窗。"""
    try:
        ex = _USER32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    except Exception:
        return False
    if not (ex & _WS_EX_LAYERED):
        return False
    alpha = ctypes.c_byte(0)
    try:
        if _USER32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), None):
            return alpha.value == 0
    except Exception:
        pass
    return False


def _find_top_edge_window(cx, pet_bottom, exclude_hwnd, threshold=60):
    """在水平位置 cx、垂直位置 pet_bottom 附近，沿 Z 序（最前→后）寻找第一个可见的
    应用窗口，其顶边 top 满足 |top - pet_bottom| <= threshold，且 cx 落在其水平跨度内。
    只允许坐在当前最上方的可坐窗口上：Z 序最前者优先，绝不坐在被遮挡的窗口上。
    返回 (hwnd, top) 或 None。排除宠物自身、任务栏、桌面等系统窗口。"""
    SKIP_CLASS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}

    def _qualifies(hwnd):
        if hwnd == exclude_hwnd or not _USER32.IsWindowVisible(hwnd):
            return None
        if _win_class(hwnd) in SKIP_CLASS:
            return None
        # 排除"假可见"窗口：cloaked / 工具窗 / 完全透明覆盖层。
        # 它们 IsWindowVisible 都返回 TRUE，但根本不在屏幕上渲染，
        # 会造成"某固定位置凭空能坐下"的幽灵窗口现象。
        if _is_cloaked(hwnd) or _is_toolwindow(hwnd) or _is_fully_transparent(hwnd):
            return None
        try:
            left, top, right, bottom = _win_rect(hwnd)
        except Exception:
            return None
        if (right - left) < 200 or (bottom - top) < 100:
            return None
        if not (left <= cx <= right):
            return None
        if abs(top - pet_bottom) > threshold:
            return None
        return (hwnd, top)

    # 从桌面最顶层窗口沿 Z 序向下走（GW_CHILD=5 取最上层，GW_HWNDNEXT=2 取下一层）
    hwnd = _USER32.GetWindow(_USER32.GetDesktopWindow(), 5)
    while hwnd:
        hit = _qualifies(hwnd)
        if hit is not None:
            return hit
        hwnd = _USER32.GetWindow(hwnd, 2)
    return None


@dataclass
class PetConfig:
    pet_id: str
    display_name: str
    pet_dir: Path
    sprite_path: Path
    frame_w: int
    frame_h: int
    sheet_cols: int
    display_scale: float
    anim_fps: int
    sit_fps: float
    sit_contact_y: int
    sit_enabled: bool
    poll_interval_ms: int
    layout: dict
    hover_action: str
    hover_repeat: int
    hover_fps: int
    completed_repeat: int
    thinking_statuses: list
    thinking_fps: int
    running_fps: int
    extra_sprites: dict
    idle_cycle: list
    idle_alt_fps: float
    review_fps: int
    idle_switch_min_ms: int
    idle_switch_max_ms: int
    bubble_timeout_ms: int
    idle_nudge_min: int
    idle_nudge_msg: str
    fall_dupe_msg: str
    fall_dupe_window_sec: int
    agent_link_enabled: bool
    agent_link_path: Path
    agent_link_timeout_ms: int
    agent_link_thinking_statuses: list
    hermes_enabled: bool
    hermes_db_path: Path
    hermes_think_grace_ms: int       # 思考中判定：会话打开且最近一条“进行中”消息的时间宽限
    hermes_event_grace_ms: int       # 完成/失败事件判定：事件发生后保持动画的时长（自然过期，不卡住）
    wb_event_grace_ms: int           # WorkBuddy 完成(jumping)事件发生后保持动画的时长（自然过期，不卡住）
    failed_grace_ms: int             # failed 动画专属时长（默认 2.5s ≈ 2~3 轮）；completed 不受影响
    hermes_failure_reasons: list     # 视为“失败/中断”的 end_reason 集合
    hermes_active_file: Optional[Path]    # 手动联动：touch → running（思考/干活）
    hermes_failed_file: Optional[Path]    # 手动停止：touch → failed（任务失败/中断）
    hermes_completed_file: Optional[Path] # 手动完成：touch → completed（任务完成）
    trae_enabled: bool                    # 联动 TRAE SOLO CN（快照 git 仓库信号）
    trae_snapshot_root: Optional[Path]    # TRAE 会话快照根目录
    trae_active_file: Optional[Path]      # 手动：touch → running
    trae_failed_file: Optional[Path]      # 手动：touch → failed（取消/中断）
    trae_completed_file: Optional[Path]   # 手动：touch → completed
    wb_cancel_log_path: Optional[Path]    # WorkBuddy 桌面端日志（检测 USER_CANCEL 事件，区分取消 vs 完成）
    wb_cancel_suppress_ms: int            # 取消后抑制 completed→jumping 的窗口（默认 30s）
    wb_active_fresh_ms: int               # 「正在忙」判定：会话 updated_at 需在此窗口内才算活跃（默认 120s）
    wb_active_max_ms: int                 # 同一会话持续 working/thinking 超过此时长视为挂起 → 回落 idle（默认 5min）
    work_rest_msg: str
    work_rest_goal_min: int
    work_rest_gap_min: int


    @classmethod
    def load(cls, pet_id: str) -> "PetConfig":
        pet_dir = PETS_ROOT / pet_id
        cfg_path = pet_dir / "pet.json"
        if not cfg_path.exists():
            raise FileNotFoundError(f"pet.json not found: {cfg_path}")
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        sprite_rel = cfg.get("spritesheetPath", "spritesheet.webp")
        sprite = pet_dir / sprite_rel
        if not sprite.exists():
            raise FileNotFoundError(f"sprite not found: {sprite}")
        layout = {**DEFAULT_LAYOUT}
        for k, v in (cfg.get("layout") or {}).items():
            if isinstance(v, (list, tuple)) and len(v) == 3:
                layout[k] = (int(v[0]), int(v[1]), str(v[2]))
        return cls(
            pet_id=pet_id,
            display_name=cfg.get("displayName") or pet_id,
            pet_dir=pet_dir,
            sprite_path=sprite,
            frame_w=int(cfg.get("frameWidth", 192)),
            frame_h=int(cfg.get("frameHeight", 208)),
            sheet_cols=int(cfg.get("sheetCols", 8)),
            display_scale=float(cfg.get("displayScale", 0.85)),
            anim_fps=int(cfg.get("animFps", 8)),
            sit_fps=float(cfg.get("sitFps", round(int(cfg.get("animFps", 8)) * 0.3, 3))),
            sit_contact_y=int(cfg.get("sitContactY", 0)),
            sit_enabled=bool(cfg.get("sitEnabled", True)),
            poll_interval_ms=int(cfg.get("pollIntervalMs", 2000)),
            layout=layout,
            hover_action=cfg.get("hoverAction", "jumping"),
            hover_repeat=int(cfg.get("hoverRepeat", 1)),
            hover_fps=int(cfg.get("hoverFps", max(1, int(cfg.get("animFps", 8)) // 2))),
            completed_repeat=int(cfg.get("completedRepeat", 1)),
            thinking_statuses=_as_list(cfg.get("thinkingStatuses", ["thinking"])),
            thinking_fps=int(cfg.get("thinkingFps", 4)),
            running_fps=int(cfg.get("runningFps", max(1, int(cfg.get("animFps", 8)) // 2))),
            extra_sprites={
                k: pet_dir / v
                for k, v in (cfg.get("extraSprites") or {}).items()
                if (pet_dir / v).exists()
            },
            idle_cycle=_as_list(cfg.get("idleCycle")) or ["idle", "review"],
            idle_alt_fps=float(cfg.get("idleAltFps", round(int(cfg.get("animFps", 8)) * 0.1, 3))),
            review_fps=int(cfg.get("reviewFps", 0)),  # 0 = review 保持静态帧（向后兼容）；>0 = 连续循环播放，速度=该 fps
            idle_switch_min_ms=int(cfg.get("idleSwitchMinMs", 1500)),
            idle_switch_max_ms=int(cfg.get("idleSwitchMaxMs", 12000)),
            bubble_timeout_ms=int(cfg.get("bubbleTimeoutMs", 15000)),
            idle_nudge_min=int(cfg.get("idleNudgeMin", 30)),
            idle_nudge_msg=cfg.get("idleNudgeMsg", "你在干嘛呀...我想你了！"),
            fall_dupe_msg=cfg.get("fallDupeMsg", "不要再摔我啦...好痛www"),
            fall_dupe_window_sec=int(cfg.get("fallDupeWindowSec", 120)),
            agent_link_enabled=bool(cfg.get("agentLinkEnabled", False)),
            agent_link_path=Path(cfg.get("agentLinkPath") or (pet_dir / ".agent_link" / "status.json")),
            agent_link_timeout_ms=int(cfg.get("agentLinkTimeoutMs", 8000)),
            agent_link_thinking_statuses=_as_list(cfg.get("agentLinkThinkingStatuses", ["thinking"])),
            hermes_enabled=bool(cfg.get("hermesEnabled", False)),
            hermes_db_path=Path(cfg.get("hermesDbPath") or os.path.join(
                os.environ.get("LOCALAPPDATA", ""), "hermes", "state.db")),
            hermes_think_grace_ms=int(cfg.get("hermesThinkGraceMs", 10000)),
            hermes_event_grace_ms=int(cfg.get("hermesEventGraceMs", 6000)),
            wb_event_grace_ms=int(cfg.get("wbEventGraceMs", 6000)),
            failed_grace_ms=int(cfg.get("failedGraceMs", 2500)),
            hermes_failure_reasons=_as_list(cfg.get("hermesFailureReasons")) or [
                "interrupted", "error", "failed", "user_cancelled", "timeout",
                "aborted", "exception", "crash", "keyboard_interrupt", "api_error",
                "max_turns",
            ],
            hermes_active_file=(Path(cfg["hermesActiveFile"]) if cfg.get("hermesActiveFile") else None),
            hermes_failed_file=(Path(cfg["hermesFailedFile"]) if cfg.get("hermesFailedFile") else None),
            hermes_completed_file=(Path(cfg["hermesCompletedFile"]) if cfg.get("hermesCompletedFile") else None),
            trae_enabled=bool(cfg.get("traeEnabled", False)),
            trae_snapshot_root=(Path(cfg["traeSnapshotRoot"]) if cfg.get("traeSnapshotRoot")
                                else (Path(os.environ.get("APPDATA", "")) / "TRAE SOLO CN"
                                      / "ModularData" / "ai-agent" / "snapshot"
                                      if os.environ.get("APPDATA") else None)),
            trae_active_file=(Path(cfg["traeActiveFile"]) if cfg.get("traeActiveFile") else None),
            trae_failed_file=(Path(cfg["traeFailedFile"]) if cfg.get("traeFailedFile") else None),
            trae_completed_file=(Path(cfg["traeCompletedFile"]) if cfg.get("traeCompletedFile") else None),
            wb_cancel_log_path=(Path(cfg["wbCancelLogPath"]) if cfg.get("wbCancelLogPath") else None),
            wb_cancel_suppress_ms=int(cfg.get("wbCancelSuppressMs", 30000)),
            wb_active_fresh_ms=int(cfg.get("wbActiveFreshMs", 120000)),
            wb_active_max_ms=int(cfg.get("wbActiveMaxMs", 300000)),
            work_rest_msg=cfg.get("workRestMsg", "今天工作这么辛苦呀，要记得休息一下哦，太累我会心疼的www"),
            work_rest_goal_min=int(cfg.get("workRestGoalMin", 60)),
            work_rest_gap_min=int(cfg.get("workRestGapMin", 20)),
        )


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    return [str(v)]


@dataclass
class WBSnapshot:
    active_status: Optional[str]
    active_session_title: Optional[str]
    has_running_automation: bool
    timestamp: float


# 被 WorkBuddy 视为“正在干活”的活跃状态。其余均为结束/空闲态。
WB_ACTIVE_STATUSES = {"working", "running"}


class WorkBuddyWatcher(QObject):
    snapshot_changed = Signal(object)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self._last_status: Optional[str] = None
        self._last_auto: bool = False
        # 过渡锁存：盯住“正在使用的会话”，并缓存已播放且过期的事件，避免重复触发
        self._watched_id: Optional[str] = None
        self._watched_active: bool = False
        self._latched: Optional[dict] = None          # {"id", "status", "at"}
        self._consumed: set = set()                  # {(id, status)} 已播放并过期，不再重播
        # 手动信号文件（最高优先级，便于即时验证 / 手动联动）：与 Hermes 对称
        pet_dir = getattr(cfg, "pet_dir", None)
        base = pet_dir if pet_dir is not None else Path(os.path.expanduser("~")) / ".workbuddy" / "pets" / "anime-girl"
        self._wb_failed_path = base / "wb_failed.json"
        self._wb_completed_path = base / "wb_completed.json"
        self._wb_active_path = base / "wb_active.json"
        # WorkBuddy 桌面端取消事件检测：日志 tail（DB 层无法区分取消 vs 完成——
        # WorkBuddy 点"停止"会把会话 status 写成 completed，与正常完成完全一致。
        # 桌面端 main.log 会记录 USER_CANCEL (stop button) / stopReason:"cancelled"，
        # 这是唯一可靠的取消信号，与 Hermes pet_signal 插件的思路对称。)
        self._cancel_log_path = getattr(cfg, "wb_cancel_log_path", None)
        if self._cancel_log_path is None:
            la = os.environ.get("LOCALAPPDATA", "")
            if la:
                self._cancel_log_path = Path(la) / "WorkBuddy" / "logs" / "main.log"
        self._cancel_log_offset = 0
        self._cancel_at = 0.0            # 最近一次检测到取消事件的时间戳
        self._cancel_sid = None          # 被取消的会话 id（用于抑制其 completed→jumping）
        self._cancel_suppress_until = 0.0  # 抑制窗口截止时间
        self._active_since = None          # 当前 working/thinking 会话开始“持续活跃”的时间戳

    @property
    def _grace(self) -> float:
        return (getattr(self.cfg, "wb_event_grace_ms", 6000) or 6000) / 1000.0

    @property
    def _failed_grace(self) -> float:
        return (getattr(self.cfg, "failed_grace_ms", 2500) or 2500) / 1000.0

    def _active_set(self) -> set:
        return WB_ACTIVE_STATUSES | set(getattr(self.cfg, "thinking_statuses", []) or [])

    @staticmethod
    def _terminal_anim(status: Optional[str]) -> Optional[str]:
        a = WB_STATUS_TO_ANIM.get(status) if status else None
        return a if a in ("failed", "jumping") else None

    def _check_signal(self, now: float) -> Optional[str]:
        """手动信号文件（最高优先级）：存在且近期被更新即触发，超过宽限自动失效。
        failed 用更短的 failed_grace；completed/working 用 wb_event_grace。"""
        graces = {
            "terminated": self._failed_grace * 1000.0,   # 失败动画（更短：2~3 轮）
            "completed":  self._grace * 1000.0,          # 跳跃动画
            "working":    self._grace * 1000.0,          # 跑步/思考动画
        }
        for path, status in (
            (self._wb_failed_path, "terminated"),     # 失败动画
            (self._wb_completed_path, "completed"),   # 跳跃动画
            (self._wb_active_path, "working"),        # 跑步/思考动画
        ):
            if path.exists():
                try:
                    grace_ms = graces.get(status, self._grace * 1000.0)
                    if (now - os.path.getmtime(path)) * 1000.0 <= grace_ms:
                        return status
                except OSError:
                    pass
        return None

    def _scan_cancel_log(self, now: float) -> None:
        """增量扫描 WorkBuddy 桌面端 main.log，检测取消事件。

        WorkBuddy 点“停止”取消任务时，会把会话 status 写成 completed（与正常完成完全一致，
        DB 层无法区分），但桌面端日志会记录 ``USER_CANCEL (stop button)`` 与
        ``stopReason:"cancelled"``。检测到取消后：
          - 在 failed_grace 内持续返回 failed 动画（与 Hermes 的 pet_signal 插件对称）；
          - 在抑制窗口（wbCancelSuppressMs，默认 30s）内压制同一会话的 completed→jumping，
            防止 failed 播完后 DB 又把取消误判成“完成”而跳跳跃。
        """
        if not self._cancel_log_path or not self._cancel_log_path.exists():
            return
        try:
            size = self._cancel_log_path.stat().st_size
            if size < self._cancel_log_offset:      # 日志轮转 -> 从新文件头开始
                self._cancel_log_offset = 0
            if size == self._cancel_log_offset:
                return
            with open(self._cancel_log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(self._cancel_log_offset)
                chunk = f.read(size - self._cancel_log_offset)
                self._cancel_log_offset = f.tell()
        except OSError:
            return
        for line in chunk.splitlines():
            if "USER_CANCEL" not in line and '"stopReason":"cancelled"' not in line and "stopReason=cancelled" not in line:
                continue
            # 只认“近期”的取消事件（重启后从头扫日志时，避免把历史取消误触发）
            ev_t = self._parse_log_ts(line)
            if ev_t is not None and (now - ev_t) > 60.0:
                continue
            self._cancel_at = now
            sid = None
            i = line.find('"sessionId":"')
            if i >= 0:
                sid = line[i + len('"sessionId":"'):].split('"')[0] or None
            self._cancel_sid = sid
            suppress_ms = getattr(self.cfg, "wb_cancel_suppress_ms", 30000) or 30000
            self._cancel_suppress_until = now + suppress_ms / 1000.0

    @staticmethod
    def _parse_log_ts(line: str) -> Optional[float]:
        """从日志行提取 ISO8601 时间戳（如 2026-08-05T07:26:15.764Z / +08:00），失败返回 None。"""
        try:
            i = line.find('"timestamp":"')
            if i < 0:
                return None
            ts = line[i + len('"timestamp":"'):].split('"')[0]   # 2026-08-05T07:26:15.764Z
            if "T" not in ts:
                return None
            main = ts[:19]
            frac = 0.0
            rest = ts[19:]
            if "." in rest:
                f = rest.split(".", 1)[1]
                f = f.rstrip("Z+")
                f = (f.split("+")[0] if "+" in f else f)[:6]
                frac = float(f.ljust(6, "0")) / 1e6
            st = time.strptime(main, "%Y-%m-%dT%H:%M:%S")
            import calendar
            utc = calendar.timegm(st) + frac
            # Z = UTC；否则按本地时区（脚本运行环境 timezone 偏移换算回 UTC 时间戳）
            if not ts.endswith("Z"):
                utc = utc - time.timezone
            return utc
        except Exception:
            return None

    def poll(self) -> Optional[WBSnapshot]:
        if not DB_PATH.exists():
            return None
        try:
            now = time.time()
            # 0) 手动信号文件（最高优先级，便于即时验证 / 手动联动）
            sig = self._check_signal(now)
            if sig is not None:
                return WBSnapshot(sig, "手动信号(wb)", False, now)
            # 0.5) WorkBuddy 桌面端取消事件（日志检测；DB 层无法区分取消 vs 完成）
            self._scan_cancel_log(now)
            if self._cancel_at and (now - self._cancel_at) <= self._failed_grace:
                return WBSnapshot("terminated", "手动取消(wb)", False, now)
            conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.0)
            cur = conn.cursor()
            # 取最新会话（不再用 60s 硬 cutoff：手动停止往往不会更新 updated_at）
            cur.execute(
                """
                SELECT id, title, status, updated_at FROM sessions
                WHERE deleted_at IS NULL
                ORDER BY updated_at DESC LIMIT 1
                """
            )
            row = cur.fetchone()
            latest_id, title, latest_status, updated_at = row if row else (None, None, None, None)
            cur.execute("SELECT COUNT(*) FROM automation_runtime_state WHERE running=1")
            running_auto = cur.fetchone()[0] > 0
            # 额外查“我们正在盯的会话”的当前状态，防止被其它更晚更新的会话掩盖
            watched_status = None
            if self._watched_id:
                cur.execute("SELECT status FROM sessions WHERE id=?", (self._watched_id,))
                wr = cur.fetchone()
                watched_status = wr[0] if wr else None
            conn.close()
            now = time.time()
            active_set = self._active_set()

            # 1) 最新会话处于活跃态且“足够新鲜” -> 实时忙碌，清锁存。
            #    关键修复：WorkBuddy 偶尔会把会话卡在 working/thinking 等活跃态不回落
            #    （实测存在 40+ 分钟未更新的 working 会话）。这类陈旧活跃会话不能继续
            #    驱动桌宠的忙碌/思考动画，否则 agent 早结束了桌宠还停在思考/跑步动作。
            #    仅当 updated_at 在 wb_active_fresh_ms（默认 120s）内才视为“正在忙”。
            ua_s = (updated_at / 1000.0) if updated_at and updated_at > 1e12 else (updated_at or 0)
            fresh_ms = self.cfg.wb_active_fresh_ms
            if latest_status and latest_status in active_set and (now - ua_s) * 1000.0 <= fresh_ms:
                max_ms = self.cfg.wb_active_max_ms
                same_active = (self._watched_id == latest_id and self._active_since is not None)
                # 同一会话持续 working/thinking 超过上限（卡死/挂起，WB 未落库终止态）
                # -> 视为非活跃，回落 idle；但保留 _watched_id/_watched_active，
                #    会话真正变成 completed/terminated 时仍触发结束动画，避免回归。
                if same_active and (now - self._active_since) * 1000.0 > max_ms:
                    return WBSnapshot(None, title, running_auto, now)
                self._latched = None
                self._consumed.clear()
                self._watched_id = latest_id
                self._watched_active = True
                if not same_active:
                    self._active_since = now  # 新一轮活跃开始计时
                return WBSnapshot(latest_status, title, running_auto, now)

            # 2) 我们盯着的会话刚刚结束（active -> 终止态）：最可靠的“停止/完成”信号
            event_status = None
            event_id = None
            if self._watched_active and self._watched_id:
                a = self._terminal_anim(watched_status)
                if a:
                    event_status, event_id = watched_status, self._watched_id
            # 兜底：最新会话本身是“最近（<=30s）的终止态事件”
            if event_status is None and latest_status:
                ua_s = (updated_at / 1000.0) if updated_at and updated_at > 1e12 else (updated_at or 0)
                if ua_s > (now - 30) and self._terminal_anim(latest_status):
                    event_status, event_id = latest_status, latest_id

            if event_status:
                # 取消抑制窗口内：同一会话的 completed→jumping 视为“取消残留”，压成空闲
                if (self._cancel_suppress_until > now
                        and event_id == self._cancel_sid
                        and self._terminal_anim(event_status) == "jumping"):
                    self._consumed.add((event_id, event_status))
                    self._latched = None
                    self._watched_active = False
                    self._active_since = None
                    return WBSnapshot(None, title, running_auto, now)
                key = (event_id, event_status)
                if key in self._consumed:
                    self._watched_active = False
                    self._active_since = None
                    return WBSnapshot(None, title, running_auto, now)
                if self._latched is None or self._latched["id"] != event_id or self._latched["status"] != event_status:
                    self._latched = {"id": event_id, "status": event_status, "at": now}
                # failed 用更短的 failed_grace；completed(jumping) 用 wb_event_grace
                is_failed = (self._terminal_anim(event_status) == "failed")
                grace = self._failed_grace if is_failed else self._grace
                if (now - self._latched["at"]) <= grace:
                    self._watched_active = False
                    self._active_since = None
                    return WBSnapshot(event_status, title, running_auto, now)
                # 宽限过期 -> 回落空闲，并标记已消费避免重播
                self._consumed.add(key)
                self._latched = None
                self._watched_active = False
                self._active_since = None
                return WBSnapshot(None, title, running_auto, now)

            # 3) 无活跃、无事件 -> 空闲
            self._watched_active = False
            self._active_since = None
            return WBSnapshot(None, title, running_auto, now)
        except Exception as e:
            print(f"[wb-pet] poll failed: {e}", file=sys.stderr)
            return None

    def tick(self):
        snap = self.poll()
        if snap is None:
            return
        key = (snap.active_status, snap.has_running_automation)
        last_key = (self._last_status, self._last_auto)
        if key != last_key:
            self._last_status = snap.active_status
            self._last_auto = snap.has_running_automation
            self.snapshot_changed.emit(snap)


class ExtSnapshot:
    """外部 agent 状态快照（普通数据类，不依赖 Qt）。"""
    def __init__(self, status: Optional[str], source: Optional[str], updated_at: int):
        self.status = status
        self.source = source
        self.updated_at = updated_at


def read_agent_link(path: Path, timeout_ms: int) -> Optional[ExtSnapshot]:
    """读取外部 agent 状态文件。

    - 文件不存在 / 解析失败 → None（视为无外部源，不参与合并）
    - updated_at 距今超过 timeout_ms → status=None（视为该源空闲，但保留 source 供日志）
    """
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    status = data.get("status")
    source = data.get("source")
    updated_at = int(data.get("updated_at", 0) or 0)
    now = int(time.time() * 1000)
    if now - updated_at > timeout_ms:
        return ExtSnapshot(None, source, updated_at)
    return ExtSnapshot(status, source, updated_at)


class ExternalAgentWatcher(QObject):
    """轮询一个约定 JSON 状态文件（由 Claude Code / 任意终端 agent 写入），
    去重后 emit snapshot_changed。与 WorkBuddyWatcher 平行，最终由 PetWidget 合并。"""
    snapshot_changed = Signal(object)

    def __init__(self, path: Path, timeout_ms: int):
        super().__init__()
        self._path = path
        self._timeout_ms = timeout_ms
        self._last_status: Optional[str] = None
        self._last_source: Optional[str] = None

    def poll(self) -> Optional[ExtSnapshot]:
        return read_agent_link(self._path, self._timeout_ms)

    def tick(self):
        snap = self.poll()
        if snap is None:
            if self._last_status is not None or self._last_source is not None:
                self._last_status = None
                self._last_source = None
                self.snapshot_changed.emit(None)
            return
        key = (snap.status, snap.source)
        last_key = (self._last_status, self._last_source)
        if key != last_key:
            self._last_status = snap.status
            self._last_source = snap.source
            self.snapshot_changed.emit(snap)


class HermesWatcher(QObject):
    """轮询 Hermes 本地 state.db，按“会话是否打开 + 最新消息角色/完成原因”把 Hermes 拆成三态：

    与 WorkBuddyWatcher / ExternalAgentWatcher 平行，最终由 PetWidget._recompute_state 合并。
    返回状态语义（ExtSnapshot.status）：
      - "running"   ：Hermes 正在思考/干活（会话打开 end_reason IS NULL，且最近一条消息是
                       user 刚发 / tool 执行中 / assistant 仍在调工具）→ 桌宠跑步
      - "completed" ：刚刚完成一轮（最新消息是 assistant 正常收尾 finish_reason='stop'，
                       或会话以 'agent_close' 正常关闭），且是近期的 → 桌宠跳跃庆祝
      - "failed"    ：会话以失败/中断原因结束（end_reason ∈ hermes_failure_reasons），
                       且是近期的 → 桌宠失败动画
      - None        ：空闲（桌宠只看其它源）
    关键区别：不再用“最近消息时间 20 秒窗口”笼统地当 working——那样会在回复完后还跑步 20 秒。
    现在 running 只在“会话打开且确有进行中消息”时成立（真正思考期间），完成后立即转 jumping，
    事件用“近期窗口”自然过期，不会卡住。
    """
    snapshot_changed = Signal(object)

    def __init__(self, db_path: Path, think_grace_ms: int, event_grace_ms: int,
                 failure_reasons: list, override_path: Optional[Path] = None,
                 failed_path: Optional[Path] = None, completed_path: Optional[Path] = None,
                 failed_grace_ms: int = 2500):
        super().__init__()
        self._db_path = db_path
        self._think_grace_ms = think_grace_ms    # running 判定：最近一条“进行中”消息的时间宽限
        self._event_grace_ms = event_grace_ms    # completed 判定：事件发生后保持动画的时长
        self._failed_grace_ms = failed_grace_ms  # failed 专属时长（更短：2~3 轮即回落），completed 不受影响
        self._failure_reasons = set(failure_reasons or [])
        self._override_path = override_path      # 手动：touch → running（思考/干活）
        self._failed_path = failed_path          # 手动：touch → failed（手动停止=失败）
        self._completed_path = completed_path    # 手动：touch → completed（手动完成）
        self._last_status: Optional[str] = None

    def poll(self) -> Optional[ExtSnapshot]:
        now = time.time()
        result: Optional[ExtSnapshot] = None
        try:
            # 0) 手动信号文件（优先级最高，覆盖 DB 自动判定）：
            #    - failed：用户手动停止任务 → 失败动画
            #    - completed：用户手动标记完成 → 跳跃动画
            #    - active(running)：手动联动 / 即时验证
            #    文件存在且近期被更新即触发，超过 event_grace_ms / think_grace_ms 自动失效（自然过期，不卡住）。
            if self._failed_path is not None and self._failed_path.exists():
                try:
                    age = (now - os.path.getmtime(self._failed_path)) * 1000.0
                    if age <= self._failed_grace_ms:
                        result = ExtSnapshot("failed", "hermes", int(now * 1000))
                        return result
                except OSError:
                    pass
            if self._completed_path is not None and self._completed_path.exists():
                try:
                    age = (now - os.path.getmtime(self._completed_path)) * 1000.0
                    if age <= self._event_grace_ms:
                        result = ExtSnapshot("completed", "hermes", int(now * 1000))
                        return result
                except OSError:
                    pass
            # 1) 人工开关文件：存在且近期被更新 → 直接视为在思考/干活（即时验证 / 手动联动）
            if self._override_path is not None and self._override_path.exists():
                try:
                    age = (now - os.path.getmtime(self._override_path)) * 1000.0
                    if age <= self._think_grace_ms:
                        result = ExtSnapshot("running", "hermes", int(now * 1000))
                        return result
                except OSError:
                    pass
            if not self._db_path.exists():
                return None
            conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True, timeout=1.0)
            cur = conn.cursor()
            # 取“全局最新一条消息”及其所属会话的结束状态
            cur.execute(
                "SELECT m.role, m.finish_reason, m.timestamp, s.end_reason, s.ended_at "
                "FROM messages m LEFT JOIN sessions s ON m.session_id = s.id "
                "ORDER BY m.timestamp DESC LIMIT 1"
            )
            row = cur.fetchone()
            conn.close()
            if not row:
                return None
            role, finish_reason, msg_ts, end_reason, ended_at = row
            msg_age = (now - float(msg_ts)) * 1000.0
            end_age = (now - float(ended_at)) * 1000.0 if ended_at else 1e9

            # 2) 失败/中断：会话以失败原因结束，且是近期发生的（旧失败不会一直卡 failed）
            if end_reason is not None and end_reason in self._failure_reasons \
                    and end_age <= self._failed_grace_ms:
                result = ExtSnapshot("failed", "hermes", int(now * 1000))
                return result

            # 3) 思考中（running）：会话仍打开（end_reason IS NULL），且最近一条消息是“进行中”
            #    （user 刚发 / tool 执行中 / assistant 还在调工具），消息是近期产生的。
            #    —— 真正的思考期才成立；回复完后最新消息变成 assistant 'stop'，本分支即不成立。
            if end_reason is None and msg_age <= self._think_grace_ms:
                if role in ("user", "tool") or finish_reason == "tool_calls":
                    result = ExtSnapshot("running", "hermes", int(now * 1000))
                    return result

            # 4) 完成（jumping）：最新消息是 assistant 正常收尾，或会话正常关闭，且是近期的
            if finish_reason == "stop" and msg_age <= self._event_grace_ms:
                result = ExtSnapshot("completed", "hermes", int(now * 1000))
                return result
            if end_reason == "agent_close" and end_age <= self._event_grace_ms:
                result = ExtSnapshot("completed", "hermes", int(now * 1000))
                return result

            result = None  # 空闲
            return result
        except Exception as e:
            print(f"[wb-pet] hermes poll failed: {e}", file=sys.stderr)
            return None

    def tick(self):
        snap = self.poll()
        if snap is None:
            if self._last_status is not None:
                self._last_status = None
                self.snapshot_changed.emit(None)
            return
        if snap.status != self._last_status:
            self._last_status = snap.status
            self.snapshot_changed.emit(snap)


class TraeWatcher(QObject):
    """轮询 TRAE SOLO CN 的会话快照 git 仓库，把 TRAE 的 AI 工作拆成三态：

    TRAE（VS Code 内核 AI IDE）把每个 AI 会话的快照存为独立 git 仓库：
      <APPDATA>/TRAE SOLO CN/ModularData/ai-agent/snapshot/<session_id>/v2/.git/
    每轮 AI 对话（chat turn）开始前打 ``before-chat-turn-*`` tag、结束后打
    ``after-chat-turn-*`` tag；工作期间快照 objects 持续写入。

    返回状态语义（与 HermesWatcher 对齐，ExtSnapshot.status）：
      - "running"   ：最新会话存在“未配对的 before tag”（本轮已开始、尚未结束）
                      或快照 objects 近期持续写入（大任务执行中）→ 桌宠跑步
      - "completed" ：刚刚出现 after-chat-turn tag（本轮结束），且是近期的 → 桌宠跳跃
      - "failed"    ：手动信号文件 trae_failed.json（用户取消/中断 → 失败动画）
      - None        ：空闲（TRAE 未开或不在干活）

    注：TRAE 的会话状态库 database.db 是加密的（非 SQLite），无法直接读；
    快照 git 仓库是本方案唯一可靠的自动信号源。
    """
    snapshot_changed = Signal(object)

    def __init__(self, snapshot_root: Path, think_grace_ms: int, event_grace_ms: int,
                 failed_grace_ms: int = 2500,
                 failed_path: Optional[Path] = None,
                 completed_path: Optional[Path] = None,
                 active_path: Optional[Path] = None):
        super().__init__()
        self._snapshot_root = snapshot_root
        self._think_grace_ms = think_grace_ms    # running：before tag 未配对后的持续宽限
        self._event_grace_ms = event_grace_ms    # completed：after tag 出现后保持动画时长
        self._failed_grace_ms = failed_grace_ms  # failed 专属时长
        self._failed_path = failed_path          # 手动：touch → failed（取消/中断）
        self._completed_path = completed_path    # 手动：touch → completed
        self._active_path = active_path          # 手动：touch → running
        self._last_status: Optional[str] = None

    # -- 内部工具 --
    @staticmethod
    def _list_session_dirs(root: Path):
        """快照根下的会话目录（按目录 mtime 从新到旧排序）。"""
        if not root.is_dir():
            return []
        dirs = [d for d in root.iterdir() if d.is_dir()]
        return sorted(dirs, key=lambda d: d.stat().st_mtime, reverse=True)

    @staticmethod
    def _git_dir(session_dir: Path) -> Optional[Path]:
        for v in ("v2", "v1", ""):
            g = session_dir / v / ".git" if v else session_dir / ".git"
            if g.is_dir():
                return g
        return None

    @staticmethod
    def _list_tags(git_dir: Path) -> list:
        tags_dir = git_dir / "refs" / "tags"
        if not tags_dir.is_dir():
            return []
        out = []
        for f in tags_dir.iterdir():
            try:
                out.append((f.stat().st_mtime, f.name))
            except OSError:
                pass
        return sorted(out)

    def _check_signal_files(self, now: float) -> Optional[str]:
        """手动信号文件（优先级最高）：与 Hermes/WorkBuddy 对称。"""
        checks = (
            (self._failed_path, "failed", self._failed_grace_ms),
            (self._completed_path, "completed", self._event_grace_ms),
            (self._active_path, "running", self._think_grace_ms),
        )
        for path, status, grace_ms in checks:
            if path is not None and path.exists():
                try:
                    age = (now - os.path.getmtime(path)) * 1000.0
                    if age <= grace_ms:
                        return status
                except OSError:
                    pass
        return None

    def poll(self) -> Optional[ExtSnapshot]:
        now = time.time()
        sig = self._check_signal_files(now)
        if sig is not None:
            return ExtSnapshot(sig, "trae", int(now * 1000))
        try:
            sessions = self._list_session_dirs(self._snapshot_root)
            if not sessions:
                return None
            # 只看最新会话（最近活跃的）
            latest = sessions[0]
            git_dir = self._git_dir(latest)
            if git_dir is None:
                return None
            tags = self._list_tags(git_dir)
            before = {n.replace("before-chat-turn-", "") for _, n in tags if n.startswith("before-chat-turn-")}
            after = {n.replace("after-chat-turn-", "") for _, n in tags if n.startswith("after-chat-turn-")}
            open_turn = before - after   # 已开始未结束的本轮

            # objects 目录活跃度（大任务执行中持续写快照）
            objects_dir = git_dir / "objects"
            obj_mtime = objects_dir.stat().st_mtime if objects_dir.is_dir() else 0.0

            # 0) completed 优先：最新 after tag 是近期出现的 → 本轮刚完成
            #    （after 出现意味着 TRAE 刚结束一轮，优先跳跳跃；objects 活跃让位于此）
            after_tags = [(mt, n) for mt, n in tags if n.startswith("after-chat-turn-")]
            if after_tags:
                mt, _ = after_tags[-1]
                if (now - mt) * 1000.0 <= self._event_grace_ms:
                    result = ExtSnapshot("completed", "trae", int(now * 1000))
                    return result

            # 1) running：未配对的 before tag（本轮进行中）且“足够新”；或 objects 近期持续写入
            #    关键修复：TRAE 中途崩溃/关闭会留下“未配对 before”残骸（无对应 after），
            #    若不卡新鲜度，残骸会永久驱动 running → 桌宠一直思考。
            #    仅当未配对 before tag 在 think_grace_ms 内才视为进行中（与 __init__ 注释一致）。
            if open_turn:
                open_before_mtimes = [mt for mt, n in tags
                                     if n.startswith("before-chat-turn-")
                                     and n.replace("before-chat-turn-", "") in open_turn]
                if open_before_mtimes and (now - max(open_before_mtimes)) * 1000.0 <= self._think_grace_ms:
                    return ExtSnapshot("running", "trae", int(now * 1000))
                # 陈旧未配对 before -> 落到 objects 检查 / 空闲
            if (now - obj_mtime) * 1000.0 <= self._think_grace_ms:
                result = ExtSnapshot("running", "trae", int(now * 1000))
                return result

            return None  # 空闲
        except Exception as e:
            print(f"[wb-pet] trae poll failed: {e}", file=sys.stderr)
            return None

    def tick(self):
        snap = self.poll()
        if snap is None:
            if self._last_status is not None:
                self._last_status = None
                self.snapshot_changed.emit(None)
            return
        if snap.status != self._last_status:
            self._last_status = snap.status
            self.snapshot_changed.emit(snap)


class SpriteSheet:
    def __init__(self, path: Path, frame_w: int, frame_h: int):
        img = QImage(str(path))
        if img.isNull():
            raise RuntimeError(f"Failed to load spritesheet: {path}")
        self.img = img.convertToFormat(QImage.Format_ARGB32)
        self.fw = frame_w
        self.fh = frame_h
        self._cache: dict[tuple[int, int], QPixmap] = {}

    def frame(self, row: int, col: int) -> QPixmap:
        key = (row, col)
        if key not in self._cache:
            rect = QRect(col * self.fw, row * self.fh, self.fw, self.fh)
            sub = self.img.copy(rect)
            self._cache[key] = QPixmap.fromImage(sub)
        return self._cache[key]


class MessageBubble(QWidget):
    """桌宠头顶的消息气泡：显示微信联系人发来的消息，点击即跳转到微信回复。
    作为独立置顶窗口悬浮在桌宠上方，内容与位置由 PetWidget 控制。
    """

    def __init__(self, pet: "PetWidget"):
        super().__init__()
        self.pet = pet
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 18)
        self._sender = QLabel("")
        self._sender.setStyleSheet(
            "color:#ff5b8d; font-weight:700; font-size:13px; font-family:'Microsoft YaHei',sans-serif;"
        )
        self._text = QLabel("")
        self._text.setStyleSheet(
            "color:#2b2b2b; font-size:13px; font-family:'Microsoft YaHei',sans-serif;"
        )
        self._text.setWordWrap(True)
        self._text.setMaximumWidth(240)
        lay.addWidget(self._sender)
        lay.addWidget(self._text)
        self._contact = None
        self._tail_down = True  # 气泡在桌宠上方时，尾巴朝下指向桌宠
        self.setCursor(Qt.PointingHandCursor)

    def set_message(self, sender: str, text: str, contact=None):
        self._sender.setText(sender or "微信消息")
        self._text.setText(text or "")
        self._contact = contact
        self.adjustSize()

    def set_tail_down(self, down: bool):
        self._tail_down = down
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.pet._hide_bubble()
            event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        bg = QColor(255, 255, 255, 248)
        p.setPen(QPen(QColor(255, 150, 190, 220), 1.5))
        p.setBrush(bg)
        tail = 12
        if self._tail_down:
            rect = QRect(0, 0, self.width(), self.height() - tail)
        else:
            rect = QRect(0, tail, self.width(), self.height() - tail)
        p.drawRoundedRect(rect, 14, 14)
        p.setPen(Qt.NoPen)
        cx = min(max(self.width() // 2, 16), self.width() - 16)
        if self._tail_down:
            p.drawPolygon(QPolygon([
                QPoint(cx - 9, rect.bottom() - 1),
                QPoint(cx + 9, rect.bottom() - 1),
                QPoint(cx, self.height() - 1),
            ]))
        else:
            p.drawPolygon(QPolygon([
                QPoint(cx - 9, rect.top() + 1),
                QPoint(cx + 9, rect.top() + 1),
                QPoint(cx, 0),
            ]))


class PetMenu(QMenu):
    """右键只负责“调出菜单”；菜单项只能由左键触发，右键点菜单项绝不触发任何动作。

    这样避免“右键桌宠 → 菜单里手滑右键点到‘退出’”这类误触。
    - 右键点在菜单项上：吞掉事件，不触发，菜单保持打开（等左键选择）。
    - 右键点在空白/分隔符：关闭菜单（等同取消）。
    - 左键：完全沿用 QMenu 默认行为（高亮 + 触发 + 关闭）。
    """

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            if self.actionAt(event.pos()) is None:
                self.close()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            # 右键松开也绝不触发菜单项（覆盖“打开菜单的那一下右键松开”误触退出）
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PetWidget(QWidget):
    def __init__(self, cfg: PetConfig, sheets: dict[str, SpriteSheet]):
        super().__init__()
        self.cfg = cfg
        self.sheets = sheets
        self.sheet = sheets["default"]
        self._bubble = None  # 微信消息气泡（懒加载）

        flags = (
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setAttribute(Qt.WA_InputMethodEnabled, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoFillBackground(False)
        self.setMouseTracking(True)  # 启用悬停检测，用于 enterEvent
        self.hover_action = cfg.hover_action
        self.hover_repeat = max(1, cfg.hover_repeat)
        self._repeats_remaining = 0

        w = int(cfg.frame_w * cfg.display_scale)
        h = int(cfg.frame_h * cfg.display_scale)
        self.resize(w, h)
        # 每次启动都出现在桌面右下角（availableGeometry 已排除任务栏区域）
        screen = QGuiApplication.primaryScreen().availableGeometry()
        margin = 4
        x = screen.right() - w - margin
        y = screen.bottom() - h - margin
        self._clamp_to_screen(x, y)
        print(
            f"[wb-pet:{cfg.pet_id}] window {w}x{h} at ({self.x()},{self.y()}) | screen avail="
            f"{screen.x()},{screen.y()} {screen.width()}x{screen.height()}",
            flush=True,
        )

        self.current_state = "waving"
        self._fallback_state = "idle"
        self._terminal_fired = None   # 一次"结束事件"(completed/failed)只播一次结束动画，避免重复信号反复触发
        self.frame_idx = 0
        self.last_wb_snapshot: Optional[WBSnapshot] = None
        self._animating = True

        self.anim_timer = QTimer(self)
        self.anim_timer.setTimerType(Qt.PreciseTimer)
        self.anim_timer.timeout.connect(self._next_frame)
        self.anim_timer.start(int(1000 / cfg.anim_fps))

        # 待机循环定时器：空闲时在 idle_cycle 各状态间缓慢交替（默认 idle ↔ review）
        self.idle_cycle_timer = QTimer(self)
        self.idle_cycle_timer.timeout.connect(self._tick_idle_cycle)

        self._drag_origin: Optional[QPoint] = None
        self._dragging = False
        self._drag_moved = False      # 用于区分“点击”和“真正拖动”
        self._drag_start_pos: Optional[QPoint] = None
        self._last_drag_x: Optional[int] = None
        self._drag_vx = 0.0          # 拖动水平速度（EMA 平滑），仅用于方向判定

        # 应用上边框吸附：拖到应用上边框松手 → 坐上去并跟随该窗口移动
        self._attached_hwnd = None          # 当前吸附的窗口 HWND（None 表示未吸附）
        self._attach_offset_x = 0.0         # 宠物相对窗口左缘的水平偏移（逻辑像素）
        self._sit_hover = False             # 坐在应用上边框时，鼠标悬停 → 定格招手帧
        self._attach_timer = QTimer(self)
        self._attach_timer.timeout.connect(self._reposition_on_window)

        self.watcher = WorkBuddyWatcher(cfg)
        self.watcher.snapshot_changed.connect(self._on_wb_changed)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.watcher.tick)
        self.poll_timer.start(cfg.poll_interval_ms)

        # 周期性强制重算：即便某个 watcher 的变化事件被漏掉，桌宠也持续按最新快照自校准，
        # 避免“agent 已结束却卡在思考/忙碌动作”之类的状态滞留（与上方陈旧会话新鲜度门槛配合）。
        self._recompute_timer = QTimer(self)
        self._recompute_timer.timeout.connect(self._recompute_state)
        self._recompute_timer.start(max(1000, int(cfg.poll_interval_ms)))

        # 外部 agent 联动（如 Claude Code / 终端 agent）：轮询约定状态文件并合并
        self._wb_snap = None
        self._ext_snap = None
        self._ext_watcher = None
        if cfg.agent_link_enabled:
            self._ext_watcher = ExternalAgentWatcher(cfg.agent_link_path, cfg.agent_link_timeout_ms)
            self._ext_watcher.snapshot_changed.connect(self._on_ext_changed)
            self._ext_timer = QTimer(self)
            self._ext_timer.timeout.connect(self._ext_watcher.tick)
            self._ext_timer.start(cfg.poll_interval_ms)

        # Hermes 联动：轮询 Hermes 本地 state.db，判断其是否在干活并合并
        self._hermes_snap = None
        self._hermes_watcher = None
        if cfg.hermes_enabled:
            hermes_active_file = cfg.hermes_active_file or (cfg.pet_dir / "hermes_active.json")
            hermes_failed_file = cfg.hermes_failed_file or (cfg.pet_dir / "hermes_failed.json")
            hermes_completed_file = cfg.hermes_completed_file or (cfg.pet_dir / "hermes_completed.json")
            self._hermes_watcher = HermesWatcher(
                cfg.hermes_db_path, cfg.hermes_think_grace_ms, cfg.hermes_event_grace_ms,
                cfg.hermes_failure_reasons, hermes_active_file,
                hermes_failed_file, hermes_completed_file,
                failed_grace_ms=cfg.failed_grace_ms)
            self._hermes_watcher.snapshot_changed.connect(self._on_hermes_changed)
            self._hermes_timer = QTimer(self)
            self._hermes_timer.timeout.connect(self._hermes_watcher.tick)
            self._hermes_timer.start(cfg.poll_interval_ms)

        # TRAE SOLO CN 联动：轮询会话快照 git 仓库（before/after chat-turn tags）并合并
        self._trae_snap = None
        self._trae_watcher = None
        if cfg.trae_enabled and cfg.trae_snapshot_root is not None:
            trae_active_file = cfg.trae_active_file or (cfg.pet_dir / "trae_active.json")
            trae_failed_file = cfg.trae_failed_file or (cfg.pet_dir / "trae_failed.json")
            trae_completed_file = cfg.trae_completed_file or (cfg.pet_dir / "trae_completed.json")
            self._trae_watcher = TraeWatcher(
                cfg.trae_snapshot_root, cfg.hermes_think_grace_ms, cfg.hermes_event_grace_ms,
                failed_grace_ms=cfg.failed_grace_ms,
                failed_path=trae_failed_file,
                completed_path=trae_completed_file,
                active_path=trae_active_file)
            self._trae_watcher.snapshot_changed.connect(self._on_trae_changed)
            self._trae_timer = QTimer(self)
            self._trae_timer.timeout.connect(self._trae_watcher.tick)
            self._trae_timer.start(cfg.poll_interval_ms)

        # 收件箱气泡：任何来源往 .inbox/ 写入 {sender,text,contact} 的 JSON，运行时即弹气泡
        self._bubble = None
        self._bubble_timer = None
        self._bubble_keep_timer = QTimer(self)
        self._bubble_keep_timer.timeout.connect(self._raise_bubble)
        self._inbox_dir = self.cfg.pet_dir / ".inbox"
        self._inbox_dir.mkdir(parents=True, exist_ok=True)
        (self._inbox_dir / ".done").mkdir(parents=True, exist_ok=True)
        self._inbox_timer = QTimer(self)
        self._inbox_timer.timeout.connect(self._scan_inbox)
        self._inbox_timer.start(500)

        # 互动计时与“主动关心 / 被摔抱怨”气泡
        self._last_interaction = time.time()   # 最近一次用户互动时间
        self._fall_streak = 0                  # 连续摔落计数
        self._last_fall_time = 0.0             # 上一次摔落时间
        self._idle_nudge_timer = QTimer(self)
        self._idle_nudge_timer.timeout.connect(self._check_idle_nudge)
        self._idle_nudge_timer.start(30000)    # 每 30 秒检查一次是否半小时没互动

        # 累计 agent 工作时长（用于“辛苦了”气泡）：忙时累加、中途休息超时清零重计
        self._agent_busy = False
        self._work_total_sec = 0.0
        self._work_last_active = 0.0
        self._work_bubble_shown = False
        self._work_goal_sec = self.cfg.work_rest_goal_min * 60
        self._work_rest_sec = self.cfg.work_rest_gap_min * 60
        self._work_tracker_timer = QTimer(self)
        self._work_tracker_timer.timeout.connect(self._work_tracker_tick)
        self._work_tracker_timer.start(1000)    # 每秒累计一次

        QTimer.singleShot(2500, self, lambda: self.set_state("idle"))

        # 系统托盘：右键菜单“隐藏到状态栏”后，从这里重新打开桌宠
        self._tray = self._build_tray()

    def set_state(self, state: str, fallback: str = "idle", force: bool = False, repeat: int = 1):
        if state not in self.cfg.layout:
            return
        # sit 最高优先级：坐姿不被任何动作打断（包括 force 的思考/跑动/待机）。
        # 仅允许：仍是 sit、掉落(fall，窗口失效时)、或用户正在拖拽（拖拽=主动解除吸附）。
        if self.current_state == "sit" and state not in ("sit", "fall"):
            if not getattr(self, "_dragging", False):
                return
        # 优先级最高的动作：思考 与 掉落。非强制的其它动作（悬停/拖动/右键切换）不得打断它们。
        if (not force) and self.current_state in ("thinking", "fall"):
            return
        in_cycle = state in self.cfg.idle_cycle
        if state == self.current_state:
            # 相同状态再次触发时刷新重复次数（用于 once 动作重播）
            self._repeats_remaining = max(1, repeat)
            if in_cycle:
                self._schedule_idle_switch()
            return
        self.current_state = state
        self._fallback_state = fallback
        self.frame_idx = 0
        self._repeats_remaining = max(1, repeat)
        self._animating = True  # 所有状态都推进帧（含待机循环）；速度由 _apply_anim_speed 控制
        self._apply_anim_speed()
        if state == "fall":
            # 掉落用高帧率定时器（~60fps），保证下落过程流畅自然
            self.anim_timer.setInterval(FALL_TICK_MS)
            self._fall_initialized = False
            self.frame_idx = 1
        # 进入待机循环内状态才启动随机切换定时器；离开则停止
        if in_cycle:
            _row, count, _m = self.cfg.layout[state]
            if state == "review" and self.cfg.review_fps > 0:
                # review 连续播放：从头开始
                self.frame_idx = 0
            else:
                # 进入待机即随机挑一帧静态显示（否则会先停在第 0 帧再等下一次随机）
                self.frame_idx = random.randrange(max(1, count))
            self._schedule_idle_switch()
        else:
            self.idle_cycle_timer.stop()
        self.update()

    def _clamp_to_screen(self, x: int = None, y: int = None):
        """将窗口限制在屏幕可用工作区内，确保宠物身体不离开屏幕。"""
        screen = QGuiApplication.primaryScreen().availableGeometry()
        w, h = self.width(), self.height()
        nx = x if x is not None else self.x()
        ny = y if y is not None else self.y()
        nx = max(screen.left(), min(nx, screen.right() - w))
        ny = max(screen.top(), min(ny, screen.bottom() - h))
        self.move(nx, ny)

    def _apply_anim_speed(self):
        """根据当前状态决定动画帧率：
        - thinking：更慢的 thinking_fps（原速 0.5 倍）
        - idle 循环（idle/review 交替）：更慢的 idle_alt_fps（原速 0.1 倍）
        - hover 动作（waving）：更慢的 hover_fps（原速 0.5 倍）
        - sit：更慢的 sit_fps（默认原速 0.3 倍）
        - 其它：常规 anim_fps
        """
        if self.current_state == "thinking":
            fps = self.cfg.thinking_fps
        elif self.current_state == "running":
            fps = self.cfg.running_fps
        elif self.current_state == "sit":
            fps = self.cfg.sit_fps
        elif self.current_state in self.cfg.idle_cycle:
            if self.current_state == "review" and self.cfg.review_fps > 0:
                fps = self.cfg.review_fps
            else:
                fps = self.cfg.idle_alt_fps
        elif self.current_state == self.hover_action:
            fps = self.cfg.hover_fps
        else:
            fps = self.cfg.anim_fps
        interval = max(16, int(1000 / max(0.1, fps)))
        if self.anim_timer.interval() != interval:
            self.anim_timer.setInterval(interval)

    def _next_frame(self):
        if not self._animating:
            return
        if self.current_state == "sit" and self._sit_hover:
            # 坐在应用上边框且鼠标悬停：定格在第二帧（招手动作），不推进动画
            if self.frame_idx != 1:
                self.frame_idx = 1
                self.update()
            return
        row, count, mode = self.cfg.layout[self.current_state]
        if mode == "fall":
            self._handle_fall_frame()
            return
        # 待机循环（idle/review）：idle 静态显示随机帧；若配置了 reviewFps(>0)，
        # review 改为连续循环播放（速度由 _apply_anim_speed 决定）。切换仍由
        # idle_cycle_timer 驱动。
        if self.current_state in self.cfg.idle_cycle:
            if self.current_state == "review" and self.cfg.review_fps > 0:
                self.frame_idx += 1
                if self.frame_idx >= count:
                    self.frame_idx = 0
                self.update()
            return
        self.frame_idx += 1
        if self.frame_idx >= count:
            if mode == "once":
                # once 动作可重复播放 N 次（如 hover 的 waving、完成时的 jumping）：
                # 还有剩余次数时重播，否则播完回到 fallback（idle）。
                if self._repeats_remaining > 1:
                    self._repeats_remaining -= 1
                    self.frame_idx = 0
                    self.update()
                    return
                self.frame_idx = 0
                self.set_state(self._fallback_state)
                return
            self.frame_idx = 0
        self.update()

    def _handle_fall_frame(self):
        """拖拽松手后的掉落动作（共 6 帧序列），基于时间积分实现流畅加速：
        - 下落阶段：全程保持第 2 帧（帧索引 1），速度随重力加速度越来越快；
          定时器以 ~60fps 刷新、按真实 dt 位移，故过程流畅不卡顿。
        - 着地恢复：帧 3 脸朝下 → 4 躺着哭 → 5 起身 → 6 坐 → 7 站立（每帧固定时长），完成后回 idle。
        整体呈现：下落惊慌(第2帧) → 脸着地 → 躺着哭 → 起身 → 坐 → 站
        """
        now = time.time()
        if not getattr(self, "_fall_initialized", False):
            self._fall_initialized = True
            self._fall_phase = "falling"
            self._fall_vy = 0.0
            self._fall_last_t = now
            self._fall_y = float(self.y())
            self._fall_target_y = QGuiApplication.primaryScreen().availableGeometry().bottom() - self.height() + 2
            self.frame_idx = 1
            self.update()
            return

        if self._fall_phase == "falling":
            # dt 做上限钳制，避免系统卡顿后一次性跳跃造成视觉撕裂
            dt = max(0.0, min(0.05, now - self._fall_last_t))
            self._fall_last_t = now
            # 重力加速：越掉越快，并钳制到终端速度
            self._fall_vy = min(self._fall_vy + FALL_GRAVITY * dt, FALL_VMAX)
            self._fall_y += self._fall_vy * dt
            self.frame_idx = 1  # 下落全程保持第 2 帧（帧索引 1）
            if self._fall_y >= self._fall_target_y:
                self._fall_y = self._fall_target_y
                self._fall_phase = "landed"
                self._fall_recover_t0 = now
                self.frame_idx = 3  # 脸着地
                self._count_fall_landing()  # 真正着地才算一次摔落（连续摔弹窗用）
            self._clamp_to_screen(self.x(), int(round(self._fall_y)))
            self.update()
        else:
            # 着地恢复：3 脸朝下 → 4 躺着哭 → 5 起身 → 6 坐 → 7 站立（每帧固定时长）
            elapsed = (now - self._fall_recover_t0) * 1000.0
            step = int(elapsed / FALL_RECOVER_FRAME_MS)
            if step < 5:
                self.frame_idx = 3 + step
                self.update()
            else:
                # 恢复完成，回 idle
                self._fall_initialized = False
                self._fall_phase = "done"
                self.set_state("idle", fallback="idle", force=True)

    def _schedule_idle_switch(self):
        """待机循环：用随机间隔重新安排下一次切换（取消固定 4 秒交替）。"""
        lo = max(200, int(self.cfg.idle_switch_min_ms))
        hi = max(lo + 1, int(self.cfg.idle_switch_max_ms))
        self.idle_cycle_timer.start(int(random.uniform(lo, hi)))

    def _tick_idle_cycle(self):
        """待机循环：随机挑一个循环内状态（idle/review）+ 随机挑一帧，静态显示并保持
        随机时长，然后再随机安排下一次。可能仍是当前状态/当前帧，从而长时间停留在某一帧
        （“有可能长时间为 idle 的帧，也可能长时间为 review 的帧”）。仅当真正空闲
        （无拖动 / 非思考 / 非掉落 / 当前正处于循环内状态）时才切换。
        """
        if getattr(self, "_dragging", False):
            return
        if self.current_state in ("thinking", "fall"):
            return
        cycle = self.cfg.idle_cycle
        if not cycle or self.current_state not in cycle:
            return
        self._show_random_idle_frame()
        self._schedule_idle_switch()

    def _show_random_idle_frame(self):
        """待机：直接切到随机状态 + 随机帧并静态显示（不经过 set_state，避免归零重播）。"""
        cycle = self.cfg.idle_cycle
        nxt = random.choice(cycle) if cycle else self.current_state
        if nxt not in self.cfg.layout:
            nxt = self.current_state
        _row, count, _mode = self.cfg.layout[nxt]
        self.current_state = nxt
        self._fallback_state = nxt
        self.frame_idx = random.randrange(max(1, count))
        self._animating = True
        self.update()

    def _on_wb_changed(self, snap: WBSnapshot):
        # 拖动过程中不被 WorkBuddy 状态变化打断跑步动画
        if getattr(self, "_dragging", False):
            return
        self._wb_snap = snap
        self.last_wb_snapshot = snap
        self._recompute_state()

    def _on_ext_changed(self, snap: Optional[ExtSnapshot]):
        if getattr(self, "_dragging", False):
            return
        self._ext_snap = snap
        self._recompute_state()

    def _on_hermes_changed(self, snap: Optional[ExtSnapshot]):
        if getattr(self, "_dragging", False):
            return
        self._hermes_snap = snap
        self._recompute_state()

    def _on_trae_changed(self, snap: Optional[ExtSnapshot]):
        if getattr(self, "_dragging", False):
            return
        self._trae_snap = snap
        self._recompute_state()

    def _recompute_state(self):
        """合并 WorkBuddy / 外部 agent 文件 / Hermes / TRAE 四路状态，决定最终动画。
        优先级：fall 物理动画持续播放（最高，不被打断）>
        thinking（任一源在思考）> running（任一源忙）> completed/failed > 都空闲→idle。
        思考状态由状态源驱动：一旦没有源再报 thinking，即回到 idle/running。
        """
        # 掉落为最高优先级且持续保持：物理动画必须播完，不被任何状态变化打断或切换
        if self.current_state == "fall":
            return
        wb = self._wb_snap
        ext = self._ext_snap
        hermes = self._hermes_snap
        trae = self._trae_snap
        statuses = []
        if wb and wb.active_status:
            statuses.append(wb.active_status)
        if ext and ext.status:
            statuses.append(ext.status)
        if hermes and hermes.status:
            statuses.append(hermes.status)
        if trae and trae.status:
            statuses.append(trae.status)
        has_auto = bool(wb and wb.has_running_automation)

        # 思考优先（WB 或外部任一在思考）
        if any(s in self.cfg.thinking_statuses for s in statuses) or \
           any(s in self.cfg.agent_link_thinking_statuses for s in statuses):
            self._terminal_fired = None
            self._agent_busy = True
            self._mark_interaction()  # agent 思考 = 互动，重置"问在干嘛"计时
            self.set_state("thinking", fallback="idle", force=True)
            return
        # 任一忙 → 跑步
        if "working" in statuses or "running" in statuses or has_auto:
            self._terminal_fired = None
            self._agent_busy = True
            self._mark_interaction()  # agent 工作 = 互动，重置"问在干嘛"计时
            self.set_state("running", fallback="idle", force=True)
            return
        # 完成 / 失败 —— 一次"结束事件"只播一次结束动画(_terminal_fired 去重)，
        # 避免多源同时报 completed / 宽限窗口内反复触发导致"跳好多下"。
        for st in statuses:
            anim = WB_STATUS_TO_ANIM.get(st)
            if anim == "jumping":
                if self._terminal_fired is None:
                    self._agent_busy = False
                    self._terminal_fired = "jumping"
                    self.set_state("jumping", fallback="idle", force=True, repeat=self.cfg.completed_repeat)
                return
            if anim == "failed":
                if self._terminal_fired is None:
                    self._agent_busy = False
                    self._terminal_fired = "failed"
                    self.set_state("failed", fallback="idle", force=True)
                return
        # 都空闲
        self._agent_busy = False
        self._terminal_fired = None
        self.set_state("idle", fallback="idle", force=True)

    def paintEvent(self, event):
        row, count, _ = self.cfg.layout[self.current_state]
        col = min(self.frame_idx, count - 1)
        # 当前状态可能使用额外精灵表；否则使用 default
        sheet = self.sheets.get(self.current_state, self.sheets["default"])
        pix = sheet.frame(row, col)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(self.rect(), pix)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._clear_attach()   # 开始新一次拖拽：解除对旧窗口的跟随
            if self.current_state == "fall":
                # 坠落中被长按接住：停止坠落，转入正常拖拽动作
                self._catch_from_fall(event)
                event.accept()
                return
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_start_pos = event.globalPosition().toPoint()
            self._drag_moved = False
            self._dragging = True
            self._last_drag_x = self.x()
            self._drag_vx = 0.0
            self._apply_anim_speed()
            self._mark_interaction()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._show_menu(event.globalPosition().toPoint())
            event.accept()

    def _catch_from_fall(self, event):
        """坠落过程中被鼠标长按接住：停止坠落并切换为正常拖拽（宠物贴光标、按方向跑）。"""
        # 1) 清除坠落状态，避免 _next_frame 继续走掉落逻辑
        self._fall_initialized = False
        self._fall_phase = "done"
        # 注意：接住不算一次摔落（未着地），也不清零已着地累计的 _fall_streak
        # 2) 转入正常拖拽：把拖拽原点设成光标相对窗口左上角的偏移，
        #    宠物从此贴着光标、不再继续下落
        self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        self._drag_start_pos = event.globalPosition().toPoint()
        self._drag_moved = False
        self._dragging = True
        self._last_drag_x = self.x()
        self._drag_vx = 0.0
        # 3) 强制切出 fall 状态（_next_frame 的 mode=='fall' 判定依赖 current_state）
        self.set_state("idle", force=True)
        self._mark_interaction()

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None and event.buttons() & Qt.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_origin
            new_x = new_pos.x()
            # 区分“点击”和“真正拖动”：移动超过 5px 视为拖动
            if not self._drag_moved:
                if (event.globalPosition().toPoint() - self._drag_start_pos).manhattanLength() > 5:
                    self._drag_moved = True
            # 用 EMA 平滑后的水平速度做方向判定，避免转弯时方向卡住 / 抖动
            if self._last_drag_x is not None:
                dx = new_x - self._last_drag_x
                self._drag_vx = self._drag_vx * 0.6 + dx * 0.4
                if self._drag_vx < -0.8:
                    self.set_state("running-left", fallback="idle")
                elif self._drag_vx > 0.8:
                    self.set_state("running-right", fallback="idle")
            self._last_drag_x = new_x
            self._clamp_to_screen(new_x, new_pos.y())

    def mouseReleaseEvent(self, event):
        self._mark_interaction()
        if self._drag_moved:
            # 真正拖动后松手：优先检测是否吸附到附近应用窗口的上边框
            try:
                hwnd_self = int(self.winId())
                prec = _win_rect(hwnd_self)
                pcx = (prec[0] + prec[2]) // 2
                pbottom = prec[3]
                found = _find_top_edge_window(pcx, pbottom, hwnd_self, threshold=60)
            except Exception:
                found = None
            if found is not None:
                # 吸附到应用上边框：坐上去并跟随该窗口
                self._attach_to_window(found[0], found[1])
            else:
                # 否则沿用原逻辑：在屏幕最顶/底部直接待机，否则掉落
                screen = QGuiApplication.primaryScreen().availableGeometry()
                at_bottom = (self.y() + self.height()) >= (screen.bottom() - 4)
                at_top = self.y() <= (screen.top() + 4)
                if at_bottom or at_top:
                    self.set_state("idle")
                else:
                    self._start_fall()
        else:
            # 只是点击，回 idle
            self.set_state("idle")
        self._drag_origin = None
        self._dragging = False
        self._drag_moved = False
        self._drag_start_pos = None
        self._last_drag_x = None
        self._drag_vx = 0.0

    def mouseDoubleClickEvent(self, event):
        self._fall_streak = 0  # 摸摸头，原谅你
        self._mark_interaction()
        self.set_state("waving", fallback="idle")

    def enterEvent(self, event):
        # 鼠标触碰到桌宠 → 执行 hover 动作（waving），按 hoverRepeat 次数重播。
        # 掉落 / 思考进行中时不打断（优先级更高）。
        if self.current_state in ("fall", "thinking"):
            event.accept()
            return
        if self.current_state == "sit":
            # 坐在应用上边框时，鼠标移入 → 定格在第二帧（招手动作）不动
            self._sit_hover = True
            self.frame_idx = 1
            self.update()
            event.accept()
            return
        self._mark_interaction()
        self.set_state(self.hover_action, fallback="idle", repeat=self.hover_repeat)
        event.accept()

    def leaveEvent(self, event):
        self._mark_interaction()
        if self.current_state == "sit":
            # 鼠标移出 → 立即回到 sit 基础帧并恢复循环播放（立刻重绘，不再停留招手帧）
            self._sit_hover = False
            self.frame_idx = 0
            self._animating = True
            self.update()
            event.accept()
            return
        # 鼠标移走：若正在播放悬停动作(waiting)，回到待机循环(idle↔review)
        if self.current_state == self.hover_action:
            self.set_state("idle")
        event.accept()

    # ---- 应用上边框吸附：吸附/跟随/解除 ----
    def _clear_attach(self):
        """停止跟随、清除吸附目标（不改变当前动画状态）。每次重新拖拽前调用。"""
        was = self._attached_hwnd is not None
        self._attached_hwnd = None
        if getattr(self, "_attach_timer", None) is not None:
            self._attach_timer.stop()
        if was:
            try:
                ctypes.windll.winmm.timeEndPeriod(1)  # 与 attach 时的 timeBeginPeriod 配对
            except Exception:
                pass

    def _detach(self):
        """窗口失效（关闭/最小化）→ 解除吸附并回到待机。"""
        was = self._attached_hwnd is not None
        self._clear_attach()
        if was:
            self.set_state("idle", force=True)

    def _fall_from_sit(self):
        """坐着时窗口失效 / 最大化 / 无位置可坐 → 解除吸附并触发掉落动画。"""
        was = self._attached_hwnd is not None
        self._clear_attach()
        if was:
            self._start_fall()

    def _attach_to_window(self, hwnd, win_top_phys):
        """吸附到指定窗口：记录相对偏移、切换为 sit 动作、立即定位到其上边框。"""
        if not getattr(self.cfg, "sit_enabled", True):
            # 坐姿功能被临时关闭：不吸附、不切 sit，直接掉落
            self._start_fall()
            return
        left, top, right, bottom = _win_rect(hwnd)
        dpr = self.devicePixelRatioF() or 1.0
        self._attached_hwnd = hwnd
        # 记录宠物相对窗口左缘的水平偏移（逻辑像素），跟随移动时保持相对位置
        self._attach_offset_x = self.x() - left / dpr
        self._sit_hover = False
        self.set_state("sit", fallback="idle", force=True)
        self._reposition_on_window()
        # 高帧率跟随：8ms ≈ 120Hz 轮询；timeBeginPeriod(1) 把系统定时器分辨率提到 1ms，
        # 否则 Windows 默认 ~15.6ms 精度下 8ms 定时器触发不准
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
        self._attach_timer.start(8)

    def _reposition_on_window(self):
        """周期性把宠物重新定位到所吸附窗口的上边框，并检测窗口是否仍然有效。

        跟随规则：
        - 窗口位置改变 → 宠物跟着窗口走（保持相对水平偏移）；
        - 窗口关闭 / 最小化 / 最大化（全屏）→ 没有可坐的边框 → 触发掉落；
        - 计算出的坐姿位置超出屏幕上沿（窗口顶边太高，坐不上去）→ 触发掉落。
        """
        hwnd = self._attached_hwnd
        if hwnd is None:
            return
        if not _USER32.IsWindow(hwnd) or not _USER32.IsWindowVisible(hwnd):
            self._fall_from_sit()
            return
        if _USER32.IsZoomed(hwnd):
            # 窗口最大化（放大到全屏）→ 没有边框可以坐 → 掉落
            self._fall_from_sit()
            return
        try:
            left, top, right, bottom = _win_rect(hwnd)
        except Exception:
            self._fall_from_sit()
            return
        if (right - left) < 10 or (bottom - top) < 10 or top <= -30000:
            # 窗口已最小化或坐标无效
            self._fall_from_sit()
            return
        dpr = self.devicePixelRatioF() or 1.0
        pet_w = self.width()
        pet_h = self.height()
        win_left_log = left / dpr
        win_top_log = top / dpr
        # 坐在上边框：让 sit_contact_y（手掌撑着的水平线）对齐窗口顶边，
        # 而不是让脚底对齐，这样看起来是“手掌撑在边框上”，脚自然垂下。
        nx = win_left_log + self._attach_offset_x
        if self.cfg.sit_contact_y > 0:
            contact_offset = int(round(pet_h * self.cfg.sit_contact_y / self.cfg.frame_h))
        else:
            contact_offset = pet_h
        ny = win_top_log - contact_offset
        screen = QGuiApplication.primaryScreen().availableGeometry()
        if ny < screen.top():
            # 窗口顶边太高、坐上去会超出屏幕上沿 → 没有可坐的位置 → 掉落
            self._fall_from_sit()
            return
        nx = max(screen.left(), min(nx, screen.right() - pet_w))
        ny = max(screen.top(), min(ny, screen.bottom() - pet_h))
        # 直接瞬移（不插值），靠高帧率轮询保证跟随顺滑
        self.move(int(round(nx)), int(round(ny)))

    def moveEvent(self, event):
        super().moveEvent(event)
        if getattr(self, "_bubble", None) is not None:
            self._reposition_bubble()

    def _mark_interaction(self):
        """记录一次用户互动（点击 / 拖动 / 悬停），用于『半小时无互动』计时。"""
        self._last_interaction = time.time()

    def _check_idle_nudge(self):
        """若用户超过 idleNudgeMin 分钟未与桌宠互动，主动弹出关心气泡。"""
        if getattr(self, "_dragging", False):
            return
        if self.current_state in ("thinking", "fall"):
            return
        if time.time() - self._last_interaction >= self.cfg.idle_nudge_min * 60:
            self._mark_interaction()  # 重置计时，避免 30 分钟内重复弹
            self.show_message(self.cfg.display_name, self.cfg.idle_nudge_msg)

    def _work_tracker_tick(self):
        """每秒累计 agent 工作时长。

        - 任一 agent（WorkBuddy 或外部）处于思考/工作状态 = 正在工作，累加时长；
        - 两次工作之间若休息超过阈值（默认 20 分钟），视为中断，累计清零、重新开始；
        - 累计达到目标时长（默认 1 小时）则弹“辛苦了”气泡，并清零以便下一个周期再次提醒。
        """
        now = time.time()
        if not self._agent_busy:
            return  # 未在用 agent 工作：保持 _work_last_active 不变以检测休息时间
        gap = now - self._work_last_active
        if self._work_last_active > 0 and gap > self._work_rest_sec:
            # 中途休息超过阈值 → 累计清零，重新计时
            self._work_total_sec = 0.0
            self._work_bubble_shown = False
        if self._work_last_active > 0:
            # 累加实际工作时长；封顶到 2 秒，避免把长休息误计为工作
            self._work_total_sec += min(gap, 2.0)
        self._work_last_active = now
        if (not self._work_bubble_shown) and self._work_total_sec >= self._work_goal_sec:
            self._work_bubble_shown = True
            self.show_message(self.cfg.display_name, self.cfg.work_rest_msg)
            self._work_total_sec = 0.0  # 触发后清零，下一个“累计 1 小时”再次提醒

    def _start_fall(self):
        """开始一次坠落动画（仅启动；是否计入“连续摔”在真正着地时判定）。"""
        self.set_state("fall", fallback="idle")

    def _count_fall_landing(self):
        """桌宠真正着地时调用：记录一次摔落；若与上一次着地间隔很短（连续摔），
        第 2 次起弹出抱怨气泡。被接住、未着地的坠落不算数。"""
        now = time.time()
        if now - self._last_fall_time > self.cfg.fall_dupe_window_sec:
            self._fall_streak = 0  # 间隔太久，上一轮“连续”已中断
        self._fall_streak += 1
        self._last_fall_time = now
        if self._fall_streak >= 2:
            self._fall_streak = 0
            self.show_message(self.cfg.display_name, self.cfg.fall_dupe_msg)

    def _list_installed_pets(self) -> list[tuple[str, str]]:
        """返回 [(pet_id, display_name), ...]，按 id 排序。"""
        out = []
        if not PETS_ROOT.exists():
            return out
        for sub in sorted(PETS_ROOT.iterdir()):
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            pid = sub.name
            name = pid
            cfg = sub / "pet.json"
            if cfg.exists():
                try:
                    name = json.loads(cfg.read_text(encoding="utf-8")).get("displayName", pid)
                except Exception:
                    pass
            out.append((pid, name))
        return out

    def _switch_to(self, pet_id: str):
        """调 pet_ctl.sh switch <id>；脚本会停掉当前进程再起目标。"""
        if pet_id == self.cfg.pet_id:
            return
        ctl = Path(__file__).resolve().parent / "pet_ctl.sh"
        try:
            subprocess.Popen(
                ["bash", str(ctl), "switch", pet_id],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except Exception as e:
            print(f"[wb-pet:{self.cfg.pet_id}] switch failed: {e}", flush=True)

    def _show_menu(self, pos):
        menu = PetMenu(self)
        menu.addAction(f"🐾 {self.cfg.display_name} ({self.cfg.pet_id})").setEnabled(False)
        title = self.last_wb_snapshot.active_session_title if self.last_wb_snapshot else None
        if title:
            menu.addAction(f"📌 当前会话: {title[:24]}").setEnabled(False)
        status = self.last_wb_snapshot.active_status if self.last_wb_snapshot else "—"
        menu.addAction(f"状态: {status}  →  {self.current_state}").setEnabled(False)
        menu.addSeparator()

        # 切换宠物子菜单
        installed = self._list_installed_pets()
        switch_menu = PetMenu(self)
        switch_menu.setTitle("🔄 切换宠物")
        menu.addMenu(switch_menu)
        if len(installed) <= 1:
            empty = QAction("（没有其它桌宠，先用 install_pet.py 安装）", self)
            empty.setEnabled(False)
            switch_menu.addAction(empty)
        else:
            for pid, name in installed:
                if pid == self.cfg.pet_id:
                    cur = QAction(f"★ {name}（当前）", self)
                    cur.setEnabled(False)
                    switch_menu.addAction(cur)
                else:
                    act = QAction(f"切到 {name}", self)
                    act.triggered.connect(lambda _=False, p=pid: self._switch_to(p))
                    switch_menu.addAction(act)

        # 手动切动作子菜单
        action_menu = PetMenu(self)
        action_menu.setTitle("🎬 切换动作")
        menu.addMenu(action_menu)
        for state in ["idle", "waving", "jumping", "running", "waiting", "review", "running-right", "running-left", "failed"]:
            act = QAction(state, self)
            act.triggered.connect(lambda _=False, s=state: self.set_state(s, fallback="idle"))
            action_menu.addAction(act)

        hide_act = QAction("隐藏 30 秒", self)
        hide_act.triggered.connect(self._hide_temp)
        menu.addAction(hide_act)
        if self._tray is not None:
            tray_act = QAction("隐藏到状态栏", self)
            tray_act.triggered.connect(self._hide_to_tray)
            menu.addAction(tray_act)
        quit_act = QAction("退出", self)
        quit_act.triggered.connect(QApplication.instance().quit)
        menu.addAction(quit_act)
        menu.exec(pos)

    def _hide_temp(self):
        self._hide_bubble()
        self.hide()
        QTimer.singleShot(30000, self.show)

    # ---------- 系统托盘 ----------
    def _build_tray(self):
        """构造系统托盘图标（仅当系统支持托盘时）。用 idle 首帧做图标。"""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(self)
        try:
            pix = self.sheet.frame(0, 0).scaled(
                32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            tray.setIcon(QIcon(pix))
        except Exception:
            tray.setIcon(QIcon())  # 退化：空图标，Windows 仍显示占位
        tray.setToolTip(f"{self.cfg.display_name}（点击托盘图标可重新打开）")
        tray_menu = QMenu(self)
        show_act = QAction("打开桌宠", self)
        show_act.triggered.connect(self._show_from_tray)
        tray_menu.addAction(show_act)
        tray_menu.addSeparator()
        quit_act = QAction("退出", self)
        quit_act.triggered.connect(QApplication.instance().quit)
        tray_menu.addAction(quit_act)
        tray.setContextMenu(tray_menu)
        tray.activated.connect(self._on_tray_activated)
        tray.hide()  # 默认不显示；仅在“隐藏到状态栏”时显示
        return tray

    def _on_tray_activated(self, reason):
        # 左键单击 / 双击托盘图标 → 恢复显示桌宠
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._show_from_tray()

    def _hide_to_tray(self):
        """隐藏到系统托盘：桌宠窗口隐藏，托盘图标出现；从托盘可再次打开。"""
        self._hide_bubble()
        self.hide()
        if self._tray is not None:
            self._tray.show()
            try:
                self._tray.showMessage(
                    self.cfg.display_name,
                    "已隐藏到状态栏，点击托盘图标可重新打开我~",
                    QSystemTrayIcon.Information,
                    2000,
                )
            except Exception:
                pass

    def _show_from_tray(self):
        """从托盘恢复显示桌宠，并隐藏托盘图标。"""
        self.show()
        self.raise_()
        self.activateWindow()
        if self._tray is not None:
            self._tray.hide()

    # ---------- 微信消息气泡 ----------
    def show_message(self, sender: str, text: str, contact=None):
        """在桌宠头顶弹出消息气泡。contact 为该联系人的微信标识，点击气泡时用于跳转。"""
        if self._bubble is None:
            self._bubble = MessageBubble(self)
        self._bubble.set_message(sender, text, contact)
        self._bubble.show()
        self._reposition_bubble()
        self._bubble.raise_()
        self._bubble_keep_timer.start(1000)
        if self._bubble_timer is None:
            self._bubble_timer = QTimer(self)
            self._bubble_timer.timeout.connect(self._hide_bubble)
        self._bubble_timer.start(self.cfg.bubble_timeout_ms)

    def _reposition_bubble(self):
        if self._bubble is None or not self._bubble.isVisible():
            return
        bw, bh = self._bubble.width(), self._bubble.height()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        x = self.x() + (self.width() - bw) // 2
        y = self.y() - bh - 10
        tail_down = True
        if y < screen.top():
            # 上方空间不足，改放在桌宠下方，尾巴朝上指向桌宠
            y = self.y() + self.height() + 10
            tail_down = False
        x = max(screen.left(), min(x, screen.right() - bw))
        y = max(screen.top(), min(y, screen.bottom() - bh))
        self._bubble.set_tail_down(tail_down)
        self._bubble.move(x, y)
        self._bubble.raise_()

    def _raise_bubble(self):
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.raise_()

    def _hide_bubble(self):
        if self._bubble_timer is not None and self._bubble_timer.isActive():
            self._bubble_timer.stop()
        self._bubble_keep_timer.stop()
        if self._bubble is not None:
            self._bubble.hide()

    def _scan_inbox(self):
        """轮询收件箱目录，把 JSON 消息转为气泡弹出。这是与微信解耦的集成接口：
        后续接 WeChatFerry 时，桥接脚本只需往 .inbox/ 写同样结构的 JSON 即可。
        JSON 字段：sender(名称) / text(内容) / contact(微信标识，可选)。"""
        try:
            for f in self._inbox_dir.glob("*.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue  # 正在写入或非合法 JSON，跳过
                sender = data.get("sender") or data.get("name") or "微信消息"
                text = data.get("text") or data.get("content") or ""
                contact = data.get("contact") or data.get("wxid")
                self.show_message(sender, text, contact)
                done = self._inbox_dir / ".done" / f.name
                try:
                    f.rename(done)
                except Exception:
                    try:
                        f.unlink()
                    except Exception:
                        pass
        except Exception as e:
            print(f"[wb-pet:{self.cfg.pet_id}] inbox scan error: {e}", flush=True)



def runtime_dir(pet_id: str) -> Path:
    d = HOME / ".workbuddy" / "pets" / pet_id / ".runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d


def main():
    if len(sys.argv) < 2:
        print("Usage: wb_pet_runtime.py <pet_id>", file=sys.stderr)
        return 2
    pet_id = sys.argv[1]
    try:
        cfg = PetConfig.load(pet_id)
    except FileNotFoundError as e:
        print(f"[wb-pet] {e}", file=sys.stderr)
        return 3

    rt = runtime_dir(pet_id)
    pid_file = rt / "pet.pid"
    self_pid = os.getpid()

    # 系统级单例：Windows 命名互斥锁。CreateMutexW 在系统范围内原子获取，同一时刻
    # 只有一个进程能拿到锁；进程退出时由 OS 自动释放，无需删除任何文件，因此彻底消除
    # (a) 并发启动的 TOCTOU 竞态（旧 pid 文件判断会叠出多只桌宠），
    # (b) safe-delete shim 拦截 os.unlink 导致锁/pid 残留、下次误判“已在运行”而再次叠加。
    # macOS/Linux 下回退到 pid 文件 + 进程存活检测。
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        ERROR_ALREADY_EXISTS = 183
        base_name = "WorkBuddyPet_%s" % pet_id
        acquired_h = None
        # 优先用 Global\ 命名空间（跨会话唯一），若当前进程无权限（如非交互会话）
        # 则回退到会话级同名互斥锁。任一候选“已存在”即说明已有实例在跑。
        for candidate in ("Global\\" + base_name, base_name):
            h = kernel32.CreateMutexW(None, True, candidate)
            last_err = ctypes.GetLastError()
            if h and last_err != ERROR_ALREADY_EXISTS:
                acquired_h = h  # 成功新建并持有
                break
            if h and last_err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(h)
                print(f"{cfg.display_name} 已在运行", file=sys.stderr)
                return 0
            # h 为 None（如 Global 命名空间无权限）：尝试下一个候选名
        if acquired_h is None:
            # 两个候选都创建失败（极端情况），安全退出，避免叠出多只桌宠
            print(f"{cfg.display_name} 无法获取单例锁", file=sys.stderr)
            return 0
        # 句柄保活到进程结束，OS 在进程退出时自动释放，无需手动清理
    else:
        if pid_file.exists():
            try:
                old_pid = int(pid_file.read_text().strip())
                if old_pid != self_pid:
                    os.kill(old_pid, 0)
                    print(f"{cfg.display_name} 已在运行 (pid={old_pid})", file=sys.stderr)
                    return 0
            except (OSError, ValueError):
                pass
    # 写出 pid 文件供 launch_pet.py 的 _already_running 读取（单例以互斥锁为准）
    try:
        pid_file.write_text(str(self_pid))
    except Exception:
        pass

    try:
        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(True)
        if sys.platform == "darwin":
            try:
                from AppKit import NSApp, NSApplicationActivationPolicyAccessory  # type: ignore
                NSApp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
            except Exception:
                pass

        sheets = {"default": SpriteSheet(cfg.sprite_path, cfg.frame_w, cfg.frame_h)}
        for state, path in cfg.extra_sprites.items():
            sheets[state] = SpriteSheet(path, cfg.frame_w, cfg.frame_h)
        pet = PetWidget(cfg, sheets)
        pet.show()
        pet.raise_()

        # macOS：NSWindow 配置（不抢焦点 + 切 app 不隐藏 + 关阴影）
        ns_window_ref = None
        if sys.platform == "darwin":
            try:
                from AppKit import (  # type: ignore
                    NSColor,
                    NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorStationary,
                    NSWindowCollectionBehaviorIgnoresCycle,
                    NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSStatusWindowLevel,
                )
                import objc  # type: ignore
                ns_view = objc.objc_object(c_void_p=ctypes.c_void_p(int(pet.winId())))
                ns_window = ns_view.window()
                if ns_window is not None:
                    ns_window.setHasShadow_(False)
                    ns_window.setOpaque_(False)
                    ns_window.setBackgroundColor_(NSColor.clearColor())
                    ns_window.setLevel_(NSStatusWindowLevel)
                    behavior = (
                        NSWindowCollectionBehaviorCanJoinAllSpaces
                        | NSWindowCollectionBehaviorStationary
                        | NSWindowCollectionBehaviorIgnoresCycle
                        | NSWindowCollectionBehaviorFullScreenAuxiliary
                    )
                    ns_window.setCollectionBehavior_(behavior)
                    ns_window.setHidesOnDeactivate_(False)
                    ns_window.setCanHide_(False)
                    ns_window.invalidateShadow()
                    ns_window_ref = ns_window
            except Exception as e:
                print(f"[wb-pet:{pet_id}] NSWindow setup failed: {e}", flush=True)

        def _keep_front():
            if ns_window_ref is not None:
                try:
                    ns_window_ref.orderFrontRegardless()
                    return
                except Exception:
                    pass
            pet.raise_()

        keep_top = QTimer()
        keep_top.timeout.connect(_keep_front)
        keep_top.start(3000)
        print(f"[wb-pet:{pet_id}] visible={pet.isVisible()} geom={pet.geometry()}", flush=True)
        return app.exec()
    finally:
        # pid 文件的最佳努力清理：在用户真实会话里回收站可用、删除成功；
        # 单例以互斥锁为准，pid 文件残留不影响正确性。
        try:
            pid_file.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
