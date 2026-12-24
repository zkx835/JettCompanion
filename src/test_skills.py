"""Deterministic arbitration plus real Qt mouse/key/render regression checks.

All data lives in workspace scratch; no production DB, global keys or network used.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import copy
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QKeyEvent, QMouseEvent, QImage
from PySide6.QtWidgets import QApplication, QLineEdit
from PySide6.QtTest import QTest
from engine.animation_state import Director, SkillPreferences, CRITICAL, dash_target, SKILLS
from engine.companion import configure_fonts
from engine.core import LocalStore
from engine import legacy_runtime as legacy
from engine.jett_companion import JettCompanion, SkillAtlas
from engine.skill_controls import validate_keys, key_parts, GlobalHotkeys
from engine.service_store import ServiceStore

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT.parents[1] / 'work' / 'skills' / 'tests'
SCRATCH.mkdir(parents=True, exist_ok=True)
app = QApplication.instance() or QApplication([])
configure_fonts()


class DirectorTests(unittest.TestCase):
    def test_physics_states_block_all_ordinary_and_skill_requests(self):
        for phase in CRITICAL:
            d = Director(100, random.Random(7))
            d.enter(phase, 100)
            self.assertFalse(d.request_action('happy', 110, 2, 99))
            self.assertEqual(d.request_skill('X', 110), 'blocked')
            self.assertEqual(d.phase, phase)

    def test_only_one_manual_request_queues_and_duplicates_do_not_grow(self):
        d = Director(100)
        self.assertEqual(d.request_skill('C', 100, 'auto'), 'started')
        self.assertEqual(d.request_skill('Q', 101), 'queued')
        for i in range(100):
            self.assertIn(d.request_skill('E', 102 + i / 100), ('busy', 'cooldown'))
        d.idle(104)
        self.assertEqual(d.take_pending(104), 'Q')
        self.assertIsNone(d.take_pending(104))

    def test_stale_finish_token_cannot_override_drag(self):
        d = Director(1)
        d.request_skill('C', 1)
        token = d.serial
        d.drag(2)
        self.assertFalse(d.idle(3, expected=token))
        self.assertEqual(d.phase, 'drag')

    def test_drag_clears_pending_and_history_is_bounded(self):
        d = Director()
        d.request_skill('C', 1)
        d.request_skill('Q', 2)
        d.drag(3)
        self.assertIsNone(d.pending)
        for n in range(300):
            d.enter('idle', n)
        self.assertEqual(len(d.history), 160)

    def test_queued_request_expires_instead_of_firing_minutes_later(self):
        d = Director()
        d.request_skill('C', 1)
        d.request_skill('X', 2)
        d.idle(100)
        self.assertIsNone(d.take_pending(100))

    def test_auto_respects_focus_dnd_visibility_and_modes(self):
        d = Director(0, random.Random(1))
        d.auto_due = {k: 1 for k in SKILLS}
        for reason in ({'focus': True}, {'dnd': True}, {'visible': False}, {'attached': True}):
            self.assertIsNone(d.choose_auto(200, **reason))
        self.assertIsNotNone(d.choose_auto(200))
        d.reset_auto(201, '关闭')
        self.assertIsNone(d.choose_auto(999999))

    def test_auto_global_cooldown_and_human_interaction_grace(self):
        d = Director(0, random.Random(3))
        d.auto_due = {k: 1 for k in SKILLS}
        d.interact(190)
        self.assertIsNone(d.choose_auto(200))
        self.assertEqual(d.request_skill('C', 230), 'started')
        d.idle(234)
        self.assertIsNone(d.choose_auto(260))

    def test_auto_distribution_has_rare_ultimate_and_nonmechanical_intervals(self):
        d = Director(0, random.Random(9))
        counts = {k: 0 for k in SKILLS}
        times = []
        for now in range(100, 180000, 2):
            chosen = d.choose_auto(now)
            if chosen:
                self.assertEqual(d.request_skill(chosen, now, 'auto'), 'started')
                counts[chosen] += 1
                times.append(now)
                d.idle(now + 6)
        self.assertGreater(counts['C'], counts['X'] * 2)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreaterEqual(min(gaps), 90)
        self.assertGreater(len(set(gaps)), 12)

    def test_idle_off_and_quiet_frequency(self):
        d = Director(0, random.Random(2))
        d.schedule_idle(5, '关闭')
        self.assertTrue(math.isinf(d.next_idle))
        d.schedule_idle(5, '低', quiet=True)
        self.assertGreaterEqual(d.next_idle, 80)

    def test_dash_clamps_and_reverses_at_each_monitor_edge(self):
        self.assertEqual(dash_target(790, 0, 800, 1, 280), (510, -1))
        self.assertEqual(dash_target(-1900, -1920, -200, -1, 280), (-1620, 1))
        self.assertEqual(dash_target(0, 0, 0, 1, 280)[0], 0)

    def test_settings_restart_and_old_data_untouched(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as folder:
            p = Path(folder)
            old = p / 'state.json'
            old.write_bytes(b'{"existing-data":"keep"}')
            setting = SkillPreferences(p / 'skills.json')
            value = copy.deepcopy(setting.value)
            value.update(auto='关闭', keys={'C': 'Ctrl+1', 'Q': 'Ctrl+2', 'E': 'Ctrl+3', 'X': 'Ctrl+4'})
            setting.save(value)
            self.assertEqual(SkillPreferences(p / 'skills.json').value, value)
            self.assertEqual(old.read_bytes(), b'{"existing-data":"keep"}')

    def test_corrupt_skill_settings_preserved_before_defaults(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as folder:
            path = Path(folder) / 'skills.json'
            path.write_bytes(b'invalid')
            prefs = SkillPreferences(path)
            self.assertTrue(prefs.warning)
            self.assertEqual(path.read_bytes(), b'invalid')
            self.assertEqual(next(Path(folder).glob('*.recovery-*')).read_bytes(), b'invalid')

    def test_custom_keys_validation_and_duplicate_detection(self):
        self.assertEqual(validate_keys(dict(zip(SKILLS, ('Ctrl+1', 'Ctrl+2', 'Alt+E', 'F8'))))['X'], 'F8')
        with self.assertRaises(ValueError):
            validate_keys(dict(zip(SKILLS, ('C', 'C', 'E', 'X'))))
        for bad in ('Esc', 'Tab', 'Ctrl+C, Ctrl+X'):
            with self.assertRaises(ValueError):
                key_parts(bad)


class QtSkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        cls.folder = Path(cls.temp.name).resolve()
        dst = cls.folder / 'jett'
        dst.mkdir()
        for name in ('pet.json', 'spritesheet.webp'):
            shutil.copy2(ROOT / 'pets' / 'jett' / name, dst / name)
        legacy.PETS_ROOT = cls.folder
        cfg = legacy.PetConfig.load('jett')
        store = LocalStore(dst / '.companion' / 'state.json')
        store.set_preferences({'agent_links': False, 'frequency': '关闭', 'active_surprises': False})
        ServiceStore(dst / '.companion' / 'services.sqlite3').set_settings({'network': False, 'auto_refresh': False})
        cls.pet = JettCompanion(cfg, {'default': legacy.SpriteSheet(cfg.sprite_path, cfg.frame_w, cfg.frame_h)}, ROOT / 'pets' / 'jett', store)
        cls.pet.services.timer.stop()
        cls.pet.show()
        app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.pet.shutdown_skills()
        cls.pet.services.shutdown()
        cls.pet.close()
        app.processEvents()
        cls.pet.deleteLater()
        app.processEvents()
        cls.temp.cleanup()

    def setUp(self):
        self.now = 1000.0
        self.clock = patch('engine.jett_companion.time.monotonic', lambda: self.now)
        self.clock.start()
        p = self.pet
        p.show()
        p.director = Director(self.now, random.Random(42))
        p.director.reset_auto(self.now, '关闭')
        p.director.schedule_idle(self.now, '关闭')
        p._last_tick = self.now
        p._next_automation_check = self.now + 1000
        p._action = p._motion = None
        p._pointer_down = p._dragging = p._drag_moved = False
        p._click_timer.stop()
        p._click_pending = None
        p._pressed_keys.clear()
        p._ghosts.clear()
        p._fx.clear()
        p.store.prefs.update(physics=True, skin='companion', frequency='关闭', dnd=False, study=False, window_attach=False)
        p.services.focus_active = False
        p.skill_prefs.value.update(enabled=True, global_keys=False, auto='关闭', drift=True, combos=False, effects=True, keys=dict(zip(SKILLS, SKILLS)))
        p._clear_attach()
        p._base_idle()
        p.move(320, 280)
        p.body.reset(p.x(), p.y())
        p.body.landings=p.body.ceiling_hits=0
        p._dash.started=-math.inf
        p._direction_order.clear()
        p._q_until=0
        p._casts.clear()
        p._escaped_press = False
        self._position = p.pos()

    def tearDown(self):
        self.pet._fx.clear()
        self.clock.stop()

    def advance(self, seconds):
        for n in range(math.ceil(seconds / .033)):
            self.now += .033
            self.pet._visual_tick()

    def mouse(self, kind, local, global_point, buttons):
        event = QMouseEvent(kind, QPointF(*local), QPointF(*global_point),
                            Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(self.pet, event)

    def drag(self, dx=40, dy=-120):
        p = self.pet
        origin = (p.x() + 70, p.y() + 90)
        self.mouse(QEvent.MouseButtonPress, (70, 90), origin, Qt.LeftButton)
        self.now += .08
        moved = (origin[0] + dx, origin[1] + dy)
        self.mouse(QEvent.MouseMove, (70 + dx, 90 + dy), moved, Qt.LeftButton)
        return moved

    def release(self, position):
        self.now += .2
        self.mouse(QEvent.MouseButtonRelease, (70, 90), position, Qt.NoButton)

    def test_new_atlas_all_sixteen_frames_load_without_crossrow_cuts(self):
        self.assertFalse(self.pet.skill_art_warning)
        self.assertEqual(len(self.pet._skill_atlas.frames), 16)
        for key, pix in self.pet._skill_atlas.frames.items():
            self.assertFalse(pix.isNull(), key)

    def test_drag_uses_real_struggle_frames_not_surprise(self):
        self.drag()
        self.assertEqual(self.pet.director.phase, 'drag')
        keys = []
        for i in range(4):
            self.now = self.pet.director.started + i / 7 + .01
            keys.append(self.pet._current_pix(self.now)[1])
        self.assertEqual(len(set(keys)), 4)
        self.assertTrue(all(k[0] == 'skill-q' and k[1] == 0 for k in keys))
        self.assertIsNone(self.pet._action)

    def test_drag_drift_landing_idle_is_exclusive_single_flow(self):
        position = self.drag()
        self.release(position)
        self.assertEqual(self.pet.director.phase, 'drift')
        for i in range(80):
            self.pet.play('surprised')
            self.pet.set_state('waving', force=True)
            self.pet._idle_action()
            self.advance(.08)
            if self.pet.director.phase == 'idle':
                break
        for i in range(10):
            self.pet.play('surprised')
            self.pet._idle_action()
            self.advance(.1)
        self.advance(2)
        phases = [phase for _, phase, _, _ in self.pet.director.history]
        self.assertEqual(phases, ['drag', 'drift', 'landing', 'idle'])
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertIsNone(self.pet._action)

    def test_low_drop_lands_once_without_jump_retrigger(self):
        floor = self.pet.screen().availableGeometry().bottom() - self.pet.height() + 1
        self.pet.move(310, floor - 18)
        position = self.drag(dx=15, dy=0)
        self.release(position)
        self.assertEqual(self.pet.director.phase, 'fall')
        self.advance(2)
        self.assertEqual([p for _, p, _, _ in self.pet.director.history], ['drag', 'fall', 'landing', 'idle'])
        self.assertEqual(self.pet.y(), floor)

    def test_regrab_cancels_flight_and_pending_click(self):
        position = self.drag()
        self.release(position)
        self.advance(.1)
        self.drag(dx=-20, dy=30)
        self.assertEqual(self.pet.director.phase, 'drag')
        self.assertFalse(self.pet._click_timer.isActive())
        self.assertIsNone(self.pet._click_pending)
        # Air-v2 explicitly allows a fresh manual skill to break this new drag.
        self.assertEqual(self.pet.request_skill('X'), 'started')
        self.assertFalse(self.pet._dragging)
        self.assertTrue(self.pet.body.airborne)

    def test_fast_repeated_drags_have_no_queued_random_actions(self):
        for i in range(15):
            self.pet.move(250, 310)
            position = self.drag(dx=15, dy=-10)
            self.release(position)
            self.advance(.1)
        self.advance(7)
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertNotIn('action', [p for _, p, _, _ in self.pet.director.history])
        self.assertIsNone(self.pet.director.pending)

    def test_physics_off_honors_drop_in_place_and_recovery(self):
        self.pet.store.prefs['physics'] = False
        pos = self.drag()
        y = self.pet.y()
        self.release(pos)
        self.assertEqual(self.pet.director.phase, 'landing')
        self.advance(1)
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertEqual(self.pet.y(), y)

    def test_C_has_throw_pose_and_cloud_effect_then_cleans_up(self):
        self.assertEqual(self.pet.request_skill('C'), 'started')
        windup = self.pet._current_pix(self.now)[1]
        self.advance(.5)
        self.assertNotEqual(windup, self.pet._current_pix(self.now)[1])
        self.assertEqual(self.pet._fx.context['kind'], 'C')
        self.advance(4)
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertFalse(self.pet._fx.isVisible())
        self.assertFalse(self.pet._ghosts)

    def test_Q_rises_then_drifts_and_lands_without_ordinary_preemption(self):
        start_y = self.pet.y()
        self.pet.request_skill('Q')
        self.advance(.6)
        self.assertLess(self.pet.y(), start_y)
        self.advance(.45)
        self.assertEqual(self.pet.director.phase, 'drift')
        self.assertFalse(self.pet.play('book', 30))
        self.advance(9)
        self.assertEqual(self.pet.director.phase, 'idle')

    def test_E_reverses_at_right_edge_stays_inside_and_clears_ghosts(self):
        area = self.pet.screen().availableGeometry()
        self.pet.move(area.right() - self.pet.width() + 1, 400)
        start = self.pet.x()
        self.pet._facing = 1
        self.pet.request_skill('E')
        self.advance(.55)
        self.assertLess(self.pet.x(), start)
        self.assertTrue(self.pet._ghosts)
        self.assertGreaterEqual(self.pet.x(), area.left())
        self.advance(1)
        self.assertFalse(self.pet._ghosts)
        self.assertEqual(self.pet.director.phase, 'idle')

    def test_X_orbit_sequence_volley_frames_render_differently(self):
        self.pet.request_skill('X')
        hashes = []
        for timestamp in (.9, 2.9, 4.7):
            self.now = self.pet.director.started + timestamp
            self.pet._refresh_effects(self.now)
            app.processEvents()
            img = self.pet._fx.grab().toImage().convertToFormat(QImage.Format_RGBA8888)
            pixels = bytes(img.constBits())
            self.assertGreater(sum(a > 0 for a in pixels[3::4]), 100)
            hashes.append(hashlib.sha256(pixels).hexdigest())
        self.assertEqual(len(set(hashes)), 3)

    def test_X_rare_combo_celebrates_under_same_protected_skill(self):
        with patch('engine.jett_companion.legacy.random.random', return_value=0):
            self.pet.skill_prefs.value['combos'] = True
            self.pet.request_skill('X')
        self.advance(5.4)
        self.assertEqual(self.pet.director.phase, 'skill')
        self.assertEqual(self.pet._current_pix(self.now)[1][0], 'combo-celebration')
        self.assertFalse(self.pet.play('coffee'))
        self.advance(2.3)
        self.assertEqual(self.pet.director.phase, 'idle')

    def test_key_repeat_and_held_key_do_not_restart_or_grow_queue(self):
        press = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier, 'c')
        QApplication.sendEvent(self.pet, press)
        token = self.pet.director.serial
        for i in range(30):
            event = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier, 'c', True, 1)
            QApplication.sendEvent(self.pet, event)
        self.assertEqual(self.pet.director.serial, token)
        self.assertIsNone(self.pet.director.pending)
        self.assertEqual(self.pet.director.skill, 'C')

    def test_custom_key_and_release_after_modifier_release(self):
        self.pet.skill_prefs.value['keys']['C'] = 'Ctrl+1'
        QApplication.sendEvent(self.pet, QKeyEvent(QEvent.KeyPress, Qt.Key_1, Qt.ControlModifier, '1'))
        self.assertEqual(self.pet.director.skill, 'C')
        QApplication.sendEvent(self.pet, QKeyEvent(QEvent.KeyRelease, Qt.Key_1, Qt.NoModifier, '1'))
        self.assertFalse(self.pet._pressed_keys)

    def test_normal_typing_in_another_widget_cannot_trigger_pet(self):
        edit = QLineEdit()
        edit.show()
        QTest.keyClicks(edit, 'cqex')
        self.assertEqual(edit.text(), 'cqex')
        self.assertEqual(self.pet.director.phase, 'idle')
        edit.close()

    def test_hotkeys_switch_off_and_global_mode_defaults_off(self):
        self.pet.skill_prefs.value['enabled'] = False
        QApplication.sendEvent(self.pet, QKeyEvent(QEvent.KeyPress, Qt.Key_X, Qt.NoModifier, 'x'))
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertFalse(self.pet.skill_prefs.value['global_keys'])
        self.assertFalse(self.pet._hotkeys.registered)

    def test_menu_preserves_skills_pocket_services_and_old_actions(self):
        captured = []
        with patch.object(legacy.PetMenu, 'exec', lambda menu, pos: captured.extend(menu.actions())):
            self.pet._show_menu(self.pet.pos())
        titles = [a.text() for a in captured]
        self.assertIn('捷风技能', titles)
        self.assertIn('神秘口袋 / 收藏 / 历史', titles)
        self.assertIn('机会雷达', titles)
        skill_menu = next(a.menu() for a in captured if a.text() == '捷风技能')
        skill_menu.actions()[0].trigger()
        self.assertEqual(self.pet.director.skill, 'C')

    def test_body_single_click_is_random_action_not_skill(self):
        choices = []
        for i in range(6):
            self.pet.director = Director(self.now)
            self.pet._click_pending = 'poke'
            self.pet._single_click()
            if self.pet.director.action:
                choices.append(self.pet.director.action)
            self.now += 4
        self.assertGreater(len(set(choices)), 1)
        self.assertTrue(all(s in CLIP_NAMES for s in choices))
        self.assertNotEqual(self.pet.director.phase, 'skill')

    def test_double_click_survives_release_without_delayed_single(self):
        event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(70, 110), QPointF(390, 390), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(self.pet, event)
        self.mouse(QEvent.MouseButtonRelease, (70, 110), (390, 390), Qt.NoButton)
        self.assertEqual(self.pet._action, 'dance')
        self.assertFalse(self.pet._click_timer.isActive())

    def test_service_feedback_cannot_steal_skill_or_landing(self):
        self.pet.request_skill('X')
        serial = self.pet.director.serial
        self.pet.weather_feedback({'current': {'weather_code': 61}})
        self.pet.play('phone', 2)
        self.pet._idle_action()
        self.pet.set_state('idle', force=True)
        self.assertEqual(self.pet.director.serial, serial)
        self.assertEqual(self.pet.director.skill, 'X')

    def test_focus_mode_blocks_automatic_skills(self):
        p = self.pet
        p.services.focus_active = True
        p.director.reset_auto(self.now, '正常')
        p.director.auto_due = {k: self.now - 1 for k in SKILLS}
        p.director.auto_after = self.now - 1
        p.director.last_interaction = self.now - 100
        p._next_automation_check = 0
        p._automation(self.now)
        self.assertEqual(p.director.phase, 'idle')

    def test_runtime_automatic_skill_uses_same_lock_as_manual_and_idle(self):
        p = self.pet
        p.director.reset_auto(self.now, '正常')
        p.director.auto_due = {k: self.now + 1000 for k in SKILLS}
        p.director.auto_due['C'] = self.now - 1
        p.director.auto_after = self.now - 1
        p.director.last_interaction = self.now - 100
        p._next_automation_check = 0
        p._automation(self.now)
        self.assertEqual((p.director.phase, p.director.skill, p.director.source), ('skill', 'C', 'auto'))
        p._idle_action()
        self.assertEqual(p.director.skill, 'C')
        self.now += 1
        self.assertEqual(p.request_skill('Q'), 'started')
        self.assertLess(p.body.vy, 0)
        self.assertIsNone(p.director.pending)

    def test_preference_apply_defers_resize_until_critical_animation_finishes(self):
        self.pet.request_skill('E')
        serial = self.pet.director.serial
        self.pet.apply_preferences()
        self.assertEqual(self.pet.director.serial, serial)
        self.assertTrue(self.pet._deferred_preferences)
        self.advance(1.4)
        self.assertEqual(self.pet.director.phase, 'idle')
        self.assertFalse(self.pet._deferred_preferences)

    def test_effect_window_does_not_accept_mouse_or_focus(self):
        overlay = self.pet._fx
        self.assertTrue(overlay.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(overlay.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(overlay.windowFlags() & Qt.WindowDoesNotAcceptFocus)

    def test_global_registration_failure_rolls_back_without_keyboard_hook(self):
        value = copy.deepcopy(self.pet.skill_prefs.value)
        value['global_keys'] = True
        with patch('ctypes.windll.user32.RegisterHotKey', side_effect=(1, 0)) as register, \
                patch('ctypes.windll.user32.UnregisterHotKey') as unregister:
            error = self.pet._hotkeys.configure(value)
            self.assertIn('占用', error)
            self.assertEqual(register.call_count, 2)
            unregister.assert_called_once()
            self.assertFalse(self.pet._hotkeys.registered)

    def test_native_hotkey_dispatch_targets_only_registered_skill(self):
        import ctypes
        from ctypes import wintypes
        msg = wintypes.MSG()
        msg.message, msg.wParam = 0x0312, 0x6A42
        self.pet._hotkeys.registered = {0x6A42: 'E'}
        try:
            handled, result = self.pet._hotkeys.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(msg))
            self.assertTrue(handled)
            self.assertEqual(self.pet.director.skill, 'E')
        finally:
            self.pet._hotkeys.registered.clear()

    def test_hide_cancels_effects_keys_and_animation_timers(self):
        self.pet.request_skill('X')
        self.advance(.2)
        self.pet.hide()
        self.assertFalse(self.pet._fx.isVisible())
        self.assertFalse(self.pet._visual_timer.isActive())
        self.assertFalse(self.pet.anim_timer.isActive())
        self.assertFalse(self.pet._hotkeys.registered)
        self.assertEqual(self.pet.director.phase, 'idle')
        self.pet.show()


CLIP_NAMES = frozenset(('curious', 'wave', 'jump', 'dance', 'coffee', 'cat', 'phone', 'angry', 'happy'))

if __name__ == '__main__':
    unittest.main(verbosity=2)
