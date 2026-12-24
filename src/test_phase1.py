"""Regression checks: local data integrity, interaction transitions, and rendering.
Run with: python test_phase1.py --work-dir <writable scratch directory>
"""
import argparse
import copy
import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent, QRectF
from PySide6.QtGui import QMouseEvent, QImage, QPainter, QColor, QFont
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from engine.core import LocalStore, Pocket, Motion, Mood, clean_preferences, safe_url
from engine.content import ITEMS
from engine import legacy_runtime as legacy
from engine.companion import Companion, CLIPS, configure_fonts

ROOT = Path(__file__).resolve().parent
app = QApplication.instance() or QApplication([])
configure_fonts()
SCRATCH = ROOT.parents[1] / "work" / "phase1-tests"


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.directory = Path(self.temp.name).resolve()
        self.assertTrue(self.directory.is_relative_to(SCRATCH.resolve()))
        self.state_path = self.directory / "state.json"
        self.store = LocalStore(self.state_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_no_repeat_and_restart(self):
        pocket = Pocket(self.store, ITEMS, random.Random(42))
        first = [pocket.draw()["id"] for _ in range(20)]
        self.assertEqual(len(set(first)), 20)
        restarted = Pocket(LocalStore(self.state_path), ITEMS, random.Random(43))
        rest = [restarted.draw()["id"] for _ in range(len(ITEMS) - 20)]
        self.assertEqual(len(set(first + rest)), len(ITEMS))
        self.assertNotEqual(rest[-1], restarted.draw()["id"])

    def test_category_and_boundaries(self):
        pocket = Pocket(self.store, ITEMS, random.Random(3))
        for category in pocket.categories:
            expected = [item for item in ITEMS if item["category"] == category]
            ids = [pocket.draw(category)["id"] for _ in expected]
            self.assertEqual(len(ids), len(set(ids)))
        with self.assertRaises(ValueError):
            pocket.draw("不存在")

    def test_history_is_bounded_favorites_survive(self):
        pocket = Pocket(self.store, ITEMS, random.Random(9))
        favorite = pocket.draw()
        self.store.toggle_favorite(favorite)
        for _ in range(420):
            pocket.draw()
        reloaded = LocalStore(self.state_path)
        self.assertEqual(len(reloaded.data["history"]), 400)
        self.assertEqual(reloaded.data["favorites"][favorite["id"]]["title"], favorite["title"])

    def test_corrupt_state_retains_original_bytes(self):
        original = b'{"truncated"'
        self.state_path.write_bytes(original)
        restored = LocalStore(self.state_path)
        self.assertTrue(restored.warning)
        backup = next(self.directory.glob("state.json.recovery-*"))
        self.assertEqual(backup.read_bytes(), original)
        restored.save()
        self.assertEqual(json.loads(self.state_path.read_text(encoding="utf-8"))["schema"], 1)

    def test_schema_future_not_silently_lost(self):
        self.state_path.write_text('{"schema": 99, "new_field": "valuable"}', encoding="utf-8")
        restored = LocalStore(self.state_path)
        self.assertTrue(restored.warning)
        self.assertIn("valuable", next(self.directory.glob("state.json.recovery-*")).read_text())

    def test_atomic_failure_preserves_disk_and_memory(self):
        self.store.save()
        old_bytes = self.state_path.read_bytes()
        old_data = copy.deepcopy(self.store.data)
        with patch("engine.core.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                Pocket(self.store, ITEMS).draw()
            self.assertEqual(self.store.data, old_data)
            with self.assertRaises(OSError):
                self.store.set_preferences({"sound": True})
            self.assertEqual(self.store.data, old_data)
        self.assertEqual(self.state_path.read_bytes(), old_bytes)

    def test_preferences_reject_bad_values(self):
        prefs = clean_preferences({"scale": float("nan"), "opacity": -1, "sound": "false",
                                   "position": [10, "100"], "frequency": "invalid"})
        self.assertEqual(prefs["scale"], 1)
        self.assertEqual(prefs["opacity"], .25)
        self.assertFalse(prefs["sound"])
        self.assertIsNone(prefs["position"])

    def test_transient_windows_lock_is_retried(self):
        real_replace = os.replace
        error = OSError("sharing violation")
        error.winerror = 32
        attempts = []
        def locked_then_success(source, destination):
            attempts.append(1)
            if len(attempts) < 3:
                raise error
            return real_replace(source, destination)
        with patch("engine.core.os.replace", side_effect=locked_then_success):
            self.store.set_preferences({"study": True})
        self.assertEqual(len(attempts), 3)
        self.assertTrue(LocalStore(self.state_path).prefs["study"])

    def test_malformed_card_is_backed_up_other_history_kept(self):
        good = Pocket(self.store, ITEMS).draw()
        self.store.data["history"].append({"id": "broken", "source": [1, 2]})
        self.store.save()
        restored = LocalStore(self.state_path)
        self.assertTrue(restored.warning)
        self.assertEqual(restored.data["history"], [good])
        self.assertIn("broken", next(self.directory.glob("state.json.recovery-*")).read_text(encoding="utf-8"))

    def test_links_and_sources(self):
        self.assertFalse(safe_url("javascript:alert(1)"))
        self.assertFalse(safe_url("file:///C:/Windows"))
        self.assertFalse(safe_url("https://user:pass@example.com/"))
        for item in ITEMS:
            if item["source"]:
                self.assertTrue(safe_url(item["source"]))
                self.assertTrue(item["verified_at"])
            else:
                self.assertEqual(item["kind"], "原创练习 / 娱乐内容")

    def test_physics_settles_across_framerates(self):
        results = []
        for fps in (30, 60, 120):
            motion = Motion(300, 30, 300, -100)
            for _ in range(fps * 10):
                motion.step(1 / fps, (0, 0, 600, 500))
                self.assertTrue(0 <= motion.x <= 600 and 0 <= motion.y <= 500)
                if not motion.active:
                    break
            self.assertFalse(motion.active)
            self.assertEqual(motion.y, 500)
            self.assertLessEqual(motion.bounces, 2)
            results.append(motion.x)
        self.assertLess(max(results) - min(results), 3)

    def test_large_dt_does_not_teleport(self):
        motion = Motion(100, 100, 0, 0)
        motion.step(1000, (0, 0, 800, 600))
        self.assertLess(motion.y, 110)

    def test_mood_recovers_and_respects_time(self):
        mood = Mood()
        for timestamp in (1, 1.5, 2, 2.5):
            mood.interact("poke", timestamp)
        self.assertEqual(mood.name, "生气")
        mood.tick(15, 23)
        self.assertEqual(mood.name, "困倦")
        mood.interact("head", 16)
        self.assertEqual(mood.name, "开心")
        mood.tick(30, 10, study=True)
        self.assertEqual(mood.name, "专注")


class InteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        cls.directory = Path(cls.temp.name).resolve()
        assert cls.directory.is_relative_to(SCRATCH.resolve())
        shutil.copytree(ROOT / "pets" / "jett", cls.directory / "pets" / "jett",
                        ignore=shutil.ignore_patterns(".runtime", ".companion", ".inbox"))
        legacy.PETS_ROOT = cls.directory / "pets"
        cfg = legacy.PetConfig.load("jett")
        cls.store = LocalStore(cls.directory / "state.json")
        cls.store.set_preferences({"agent_links": False, "frequency": "关闭"})
        cls.pet = Companion(cfg, {"default": legacy.SpriteSheet(cfg.sprite_path, cfg.frame_w, cfg.frame_h)},
                            ROOT / "pets" / "jett", cls.store)
        cls.pet.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.pet.close()
        cls.pet.deleteLater()
        app.processEvents()
        cls.temp.cleanup()

    def setUp(self):
        self.pet._clear_attach()
        self.pet._motion = None
        self.pet._action = None
        self.pet._dragging = self.pet._drag_moved = False
        self.pet._double_click = False
        self.pet._click_timer.stop()
        self.store.set_preferences({"skin": "companion", "dnd": False, "study": False,
                                    "physics": True, "double_click": "dance"})
        self.pet.apply_preferences()
        self.pet.set_state("idle", force=True)
        self.pet.show()
        app.processEvents()

    def release(self, moved=False):
        self.pet._drag_moved = moved
        event = QMouseEvent(QEvent.MouseButtonRelease, QPointF(100, 110),
                            QPointF(self.pet.x() + 100, self.pet.y() + 110),
                            Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        self.pet.mouseReleaseEvent(event)

    def test_double_click_action_survives_release(self):
        event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(100, 110),
                            QPointF(self.pet.x() + 100, self.pet.y() + 110),
                            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        self.pet.mouseDoubleClickEvent(event)
        self.release()
        self.assertEqual(self.pet._action, "dance")
        self.assertFalse(self.pet._click_timer.isActive())

    def test_manual_action_not_overwritten_by_poll(self):
        self.pet.play("cat")
        self.pet._recompute_state()
        self.assertEqual(self.pet._action, "cat")

    def test_menu_action_triggers_actual_selected_clip(self):
        def choose(menu, pos):
            for action in menu.actions():
                if action.menu() and action.text() == "动作与道具":
                    for child in action.menu().actions():
                        if child.text() == "小猫":
                            child.trigger()
        with patch.object(legacy.PetMenu, "exec", choose):
            self.pet._show_menu(QPoint(100, 100))
        self.assertEqual(self.pet._action, "cat")

    def test_detached_sit_recovers(self):
        self.pet.current_state = "sit"
        self.pet._attached_hwnd = None
        self.pet.set_state("idle", force=True)
        self.assertEqual(self.pet.current_state, "idle")

    def test_drag_release_uses_physics_without_missing_atlas(self):
        self.pet._release_velocity = (320, -60)
        self.release(moved=True)
        self.assertIsNotNone(self.pet._motion)
        self.assertNotEqual(self.pet.current_state, "fall")

    def test_missing_pack_falls_back_without_crash(self):
        atlases = self.pet._atlases
        self.pet._atlases = {}
        pix, key = self.pet._current_pix(time.monotonic())
        self.assertFalse(pix.isNull())
        self.assertEqual(key[0], "original")
        self.pet._atlases = atlases

    def test_hidden_animation_timers_stop_and_restart(self):
        self.pet.hide()
        app.processEvents()
        self.assertFalse(self.pet._visual_timer.isActive())
        self.assertFalse(self.pet.anim_timer.isActive())
        self.pet.show()
        app.processEvents()
        self.assertTrue(self.pet._visual_timer.isActive())

    def test_pocket_history_favorite_copy_answer(self):
        self.pet.open_pocket()
        panel = self.pet._panel
        panel.category.setCurrentText("挑战")
        panel.generate()
        item = panel.item
        panel.toggle_favorite()
        self.assertIn(item["id"], self.store.data["favorites"])
        panel.copy_item()
        self.assertIn(item["title"], app.clipboard().text())
        panel.reveal()
        self.assertIn(item["answer"], panel.body.toPlainText())
        reloaded = LocalStore(self.store.path)
        self.assertEqual(reloaded.data["favorites"][item["id"]]["text"], item["text"])
        panel.hide()

    def test_settings_dnd_and_study(self):
        self.pet.quick_setting("dnd", True)
        with patch.object(legacy.PetWidget, "show_message") as base:
            self.pet.show_message("Jett", "test")
            base.assert_not_called()
        self.pet.quick_setting("study", True)
        self.pet.mood.tick(time.monotonic() + 100, 10, True)
        self.assertEqual(self.pet.mood.name, "专注")

    def test_autostart_setting_calls_integration_only_on_change(self):
        self.store.set_preferences({"autostart": False})
        self.pet.open_settings()
        self.pet._settings.controls["autostart"].setChecked(True)
        with patch("engine.companion.set_autostart", return_value=None) as register:
            self.pet._settings.apply()
            register.assert_called_once()
            self.assertTrue(self.store.prefs["autostart"])
        self.store.set_preferences({"autostart": False})

    def test_autostart_rolls_back_if_state_cannot_save(self):
        self.store.set_preferences({"autostart": False})
        self.pet.open_settings()
        self.pet._settings.controls["autostart"].setChecked(True)
        previous = ("old-command", 1)
        with patch("engine.companion.set_autostart", return_value=previous), \
             patch("engine.companion.restore_autostart") as restore, \
             patch.object(self.store, "set_preferences", side_effect=OSError("disk full")):
            self.pet._settings.apply()
            restore.assert_called_once_with(previous)
            self.assertFalse(self.store.prefs["autostart"])

    def test_window_close_detaches_and_falls_without_sit_lock(self):
        self.pet.cfg.layout["sit"] = (0, 1, "loop")
        self.pet.current_state = "sit"
        self.pet._attached_hwnd = 999
        with patch.object(legacy._USER32, "IsWindow", return_value=False):
            self.pet._reposition_on_window()
        self.assertIsNone(self.pet._attached_hwnd)
        self.assertIsNotNone(self.pet._motion)
        self.assertEqual(self.pet.current_state, "idle")

    def test_all_real_clips_render(self):
        for action in CLIPS:
            self.pet.play(action)
            for fraction in (.0, .4, .8, .999):
                pix, _ = self.pet._current_pix(self.pet._action_start + fraction * CLIPS[action][2])
                self.assertFalse(pix.isNull(), action)

    def test_atlas_gutters_do_not_cut_neighbors(self):
        for atlas in self.pet._atlases.values():
            image = QImage(str(atlas.path))
            for boundary in atlas.row_cuts[1:-1]:
                self.assertTrue(all(image.pixelColor(x, boundary).alpha() <= 128
                                    for x in range(image.width())))

    def test_setting_clears_agent_polling(self):
        self.pet.quick_setting("agent_links", False)
        self.assertFalse(self.pet.poll_timer.isActive())
        self.assertFalse(self.pet._recompute_timer.isActive())
        self.assertIsNone(self.pet._trae_snap)


def render_qa():
    pet = InteractionTests.pet
    # Composite on an opaque backdrop for QA: hidden transparent RGB is not visible.
    actions = list(CLIPS)
    width, cell_w, cell_h = 900, 180, 220
    canvas = QImage(width, 5 * cell_h, QImage.Format_ARGB32)
    canvas.fill(QColor("#eef3f5"))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setFont(QFont("Microsoft YaHei", 10))
    for i, action in enumerate(actions):
        pet.play(action)
        pix, _ = pet._current_pix(pet._action_start + CLIPS[action][2] * .4)
        x, y = (i % 5) * cell_w, (i // 5) * cell_h
        pet._draw_pix(painter, QRectF(x + 12, y + 4, 156, 176), pix)
        painter.setPen(QColor("#244c5b"))
        painter.drawText(x + 14, y + 203, action)
    painter.end()
    canvas.save(str(SCRATCH / "actions.png"))
    pet.open_pocket()
    pet._panel.category.setCurrentText("知识")
    pet._panel.generate()
    app.processEvents()
    pet._panel.grab().save(str(SCRATCH / "pocket.png"))
    pet.open_settings()
    app.processEvents()
    pet._settings.grab().save(str(SCRATCH / "settings.png"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path)
    args, unknown = parser.parse_known_args()
    if args.work_dir:
        SCRATCH = args.work_dir.resolve()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    # Recreate a fixture for inspectable screenshots after tests have released their temp data.
    InteractionTests.setUpClass()
    render_qa()
    InteractionTests.tearDownClass()
    raise SystemExit(not result.wasSuccessful())
