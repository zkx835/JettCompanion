"""Local entry point. Existing config is read unchanged, new state is kept separate."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
import hashlib
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage,QPainter
from engine import legacy_runtime as legacy
from engine.core import LocalStore
from engine.companion import configure_fonts
from engine.ai_companion import AICompanion
from engine.release_paths import data_root, seed_pet, APP_VERSION

ROOT = Path(__file__).resolve().parent


def acquire_mutex(pet_id):
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_bool
    names=("Global\\WorkBuddyPet_"+pet_id,"WorkBuddyPet_"+pet_id)
    if getattr(sys,'frozen',False):
        digest=hashlib.sha256(pet_id.casefold().encode()).hexdigest()[:24]
        names=("Local\\JettCompanion_"+digest,)
    for name in names:
        handle = kernel.CreateMutexW(None, True, name)
        if handle:
            if ctypes.GetLastError() == 183:
                kernel.CloseHandle(handle)
                return None
            return handle
    raise OSError("无法取得桌宠单例锁")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pet-dir", type=Path)
    parser.add_argument("--data-dir", type=Path,help="自定义本地数据目录，默认当前用户 LocalAppData")
    parser.add_argument("--preview-skill", choices=("C", "Q", "E", "X"))
    parser.add_argument("--preview-air", action="store_true", help="启动后演示 Q/Q/C/E/X，运动由实时物理积分")
    parser.add_argument("--preview-smoke",action="store_true",help="启动后一次性演示 C→E→Q，使用正常技能和物理")
    parser.add_argument("--open-chat",action="store_true",help="打开AI聊天窗口，不自动发送消息")
    args = parser.parse_args()
    app = QApplication(sys.argv)
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(ROOT/'jett.ico')))
    configure_fonts()
    app.setQuitOnLastWindowClosed(False)
    folder = (args.pet_dir or ((args.data_dir or data_root())/'pets/jett'
              if getattr(sys,'frozen',False) or args.data_dir else ROOT/'pets/jett')).resolve()
    # Named mutex matches original runtime; do not silently kill a running original instance.
    handle = acquire_mutex(str(folder) if getattr(sys,'frozen',False) else folder.name)
    if handle is None:
        QMessageBox.information(None, "Jett 已在运行", "捷风桌宠已在运行，请查看桌面或系统托盘。")
        return 0
    legacy.PETS_ROOT = folder.parent
    try:
        if getattr(sys,'frozen',False) or args.data_dir:
            seed_pet(ROOT/'pets/jett',folder)
        if getattr(sys,'frozen',False):
            from engine import core
            core.DEFAULTS['agent_links']=False
            legacy.DB_PATH=folder/'.companion/unlinked-workbuddy.db'
        cfg = legacy.PetConfig.load(folder.name)
        store = LocalStore(folder / ".companion" / "state.json")
        sheets = {"default": legacy.SpriteSheet(cfg.sprite_path, cfg.frame_w, cfg.frame_h)}
        for state, path in cfg.extra_sprites.items():
            sheets[state] = legacy.SpriteSheet(path, cfg.frame_w, cfg.frame_h)
        pet = AICompanion(cfg, sheets, ROOT / "pets" / "jett", store)
        runtime = folder / ".runtime"
        runtime.mkdir(exist_ok=True)
        (runtime / "pet.pid").write_text(str(os.getpid()), encoding="utf-8")
        features = {"version": APP_VERSION, "distribution": "standalone-windows-x64", "pid": os.getpid(),
            "capabilities": ["physical-multi-Q","orthogonal-QE","AD-direction","smooth-steering","world-smoke","local-fog-mask","world-3D-knives","ai-3.1","original-natural-smoke","soft-haze","physical-CE-alignment","double-click-chat","hunyuan-hy3","simple-model-setup","minimal-singlebox-chat"],
            "entry": str(Path(__file__).resolve()), "skill_art": not bool(pet.skill_art_warning),
            "art_warning": pet.skill_art_warning, "boot_checks": []}
        (runtime / "features.json").write_text(json.dumps(features, ensure_ascii=False, indent=2), encoding="utf-8")
        app.aboutToQuit.connect(pet.shutdown_skills)
        app.aboutToQuit.connect(pet.shutdown_ai)
        app.aboutToQuit.connect(pet.save_position)
        app.aboutToQuit.connect(pet._hide_panels)
        app.aboutToQuit.connect(pet.services.shutdown)
        pet.show()
        pet.raise_()
        control_timer = QTimer(pet)
        control_timer.setInterval(500)
        stop_file = runtime / "stop.request"
        if stop_file.exists():
            stop_file.unlink()
        def check_stop():
            if stop_file.exists():
                stop_file.unlink()
                app.quit()
        control_timer.timeout.connect(check_stop)
        control_timer.start()
        if args.preview_skill:
            QTimer.singleShot(1800, lambda: pet.request_skill(args.preview_skill))
        if args.open_chat:QTimer.singleShot(1000,pet.open_chat)
        if args.preview_air:
            for delay, skill in ((1400,'Q'),(1660,'Q'),(1920,'Q'),(2180,'C'),(2520,'E'),(2960,'X')):
                QTimer.singleShot(delay, lambda s=skill: pet.request_skill(s))
        if args.preview_smoke:
            for delay,skill in ((1400,'C'),(2650,'E'),(3500,'Q'),(3760,'Q'),(4020,'Q')):
                QTimer.singleShot(delay,lambda s=skill:pet.request_skill(s))
        # Startup-only checks let launchers verify the GUI from its own process.
        # No ongoing heartbeat, desktop inspection or keyboard capture.
        boot_time = time.monotonic()
        def check_boot():
            smoke=pet._smoke_samples(time.monotonic())
            mask=pet.body_mask(time.monotonic()) if smoke else None
            converted=mask.convertToFormat(QImage.Format_RGBA8888) if mask is not None else None
            maximum_alpha=max(bytes(converted.constBits())[3::4]) if converted is not None else None
            haze_ratio=None
            if converted is not None:
                raw=QImage(pet.size(),QImage.Format_ARGB32_Premultiplied);raw.fill(0)
                painter=QPainter(raw);pet._paint_body_raw(painter,time.monotonic());painter.end()
                clear=raw.convertToFormat(QImage.Format_RGBA8888)
                haze_ratio=round(sum(bytes(converted.constBits())[3::4])/max(1,sum(bytes(clear.constBits())[3::4])),4)
            features["boot_checks"].append({"uptime": round(time.monotonic() - boot_time, 2),
                "visible": pet.isVisible(), "native_platform": app.platformName(),
                "phase": pet.director.phase, "skill": pet.director.skill,
                "effects_visible": pet._fx.isVisible(),
                "body": {"x": round(pet.body.x,2), "y": round(pet.body.y,2),
                         "vx": round(pet.body.vx,2), "vy": round(pet.body.vy,2),
                         "mode": pet.body.mode(time.monotonic()), "landings": pet.body.landings},
                "blade_mesh_faces": len(pet._fx._mesh_cache_faces or ()),
                "world_effects": sum(c['kind'] in ('C','X') for c in pet._casts),
                "smoke_body_max_alpha": maximum_alpha,
                "smoke_haze_alpha_ratio": haze_ratio,
                "smoke_centers": [s['center'] for s in smoke],
                "dash_active": pet._dash.active(time.monotonic()),
                "ai_loaded": bool(pet.ai),
                "chat_visible": bool(pet._chat_panel and pet._chat_panel.isVisible()),
                "chat_singlebox": bool(pet._chat_panel and pet._chat_panel.input is pet._chat_panel),
                "chat_size": [pet._chat_panel.width(),pet._chat_panel.height()] if pet._chat_panel else None,
                "chat_offset": [pet._chat_panel.x()-pet.x(),pet._chat_panel.y()-pet.y()] if pet._chat_panel else None,
                "ai_generations": len(pet.ai.active) if pet.ai else 0,
                "global_hotkeys_registered": bool(pet._hotkeys.registered)})
            try:
                (runtime / "features.json").write_text(json.dumps(features, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as error:
                print("启动核验记录未能保存：", error, flush=True)
        QTimer.singleShot(3000, check_boot)
        if args.preview_smoke:QTimer.singleShot(3450,check_boot)
        QTimer.singleShot(4200, check_boot)
        QTimer.singleShot(12000, check_boot)
        result = app.exec()
    except Exception as exc:
        print(f"Jett 启动失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        QMessageBox.critical(None, "Jett 启动失败", f"{exc}\n请查看 companion.log。原配置仍被保留。")
        result = 1
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
