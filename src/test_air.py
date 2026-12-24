"""Continuous physics, real Qt input/combos and spatial blade regression tests.

Only isolated test pet data is used. No network, screen inspection or global keys.
"""
import math
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QEvent, QRect, QRectF
from PySide6.QtGui import QKeyEvent, QImage, QPainter, QColor
from PySide6.QtWidgets import QApplication
from engine.air_motion import AirBody, dash_velocity
from engine.knife3d import VERTICES, FACES, project_faces, knife_motion, scene_faces
from test_skills import QtSkillTests as Fixture


class PhysicsTests(unittest.TestCase):
    def test_impulses_change_velocity_never_position_and_have_speed_cap(self):
        b = AirBody(x=100, y=500)
        b.impulse()
        self.assertEqual((b.x,b.y,b.vy),(100,500,-500))
        b.impulse()
        self.assertEqual(b.vy,-740)
        for _ in range(200):b.impulse()
        self.assertEqual((b.y,b.vy),(500,-850))

    def test_falling_impulse_reverses_velocity(self):
        b=AirBody(y=200,vy=300,airborne=True,drifting=True)
        b.impulse()
        self.assertEqual(b.y,200)
        self.assertLess(b.vy,-500)
        self.assertFalse(b.drifting)

    def test_explicit_timed_jumps_reach_higher_than_single(self):
        def trajectory(repeat):
            b=AirBody(y=950); b.impulse()
            for i in range(120):
                if repeat and i in (24,48): b.impulse()
                b.step(1/120,(0,-500,1000,950),now=i/120,drift=False)
            return b.y
        self.assertLess(trajectory(True),trajectory(False)-200)

    def test_integration_is_frame_independent(self):
        states=[]
        for hz in (30,60,120):
            b=AirBody(y=800);b.impulse()
            for i in range(hz):b.step(1/hz,(0,-500,1000,800),now=i/hz,drift=False)
            states.append(b.y)
        self.assertLess(max(states)-min(states),.01)

    def test_ceiling_stops_upward_velocity_without_jitter(self):
        b=AirBody(x=10,y=1,vy=-850,airborne=True)
        b.step(.033,(0,0,100,600),now=1)
        self.assertGreaterEqual(b.y,0);self.assertGreaterEqual(b.vy,0)
        hits=b.ceiling_hits
        for i in range(50):b.step(.033,(0,0,100,600),now=2+i*.033)
        self.assertEqual(b.ceiling_hits,hits)

    def test_edges_and_negative_monitor_origin(self):
        b=AirBody(x=-1200,y=100,vx=-900,airborne=True)
        for i in range(30):b.step(.033,(-1280,0,-200,800),now=i*.033,dash=-1000)
        self.assertEqual((b.x,b.vx),(-1280,0))

    def test_held_body_does_not_integrate(self):
        b=AirBody();b.hold(50,120)
        b.step(.1,(0,0,100,600),now=1,dash=1000)
        self.assertEqual((b.x,b.y,b.vx,b.vy),(50,120,0,0))

    def test_drift_latches_until_single_landing_and_settles(self):
        b=AirBody(y=100,airborne=True)
        modes=[]
        for i in range(500):
            b.step(.033,(0,0,500,600),now=i*.033)
            modes.append(b.mode(i*.033))
        self.assertEqual(b.landings,1)
        self.assertEqual(b.y,600)
        self.assertNotIn('fall',modes)
        self.assertEqual(modes[-1],'idle')

    def test_dash_has_acceleration_and_braking_without_changing_vertical_motion(self):
        self.assertIsNone(dash_velocity(0,1))
        self.assertLess(dash_velocity(.08,1),dash_velocity(.18,1))
        self.assertLess(dash_velocity(.45,1),dash_velocity(.18,1))
        a=AirBody(y=500,vy=-300,airborne=True);b=AirBody(y=500,vy=-300,airborne=True)
        for i in range(20):
            a.step(.02,(0,0,1000,900),now=i*.02,drift=False,dash=dash_velocity(i*.02,1))
            b.step(.02,(0,0,1000,900),now=i*.02,drift=False)
        self.assertAlmostEqual(a.y,b.y);self.assertAlmostEqual(a.vy,b.vy)
        self.assertGreater(a.x,b.x+100)


class MeshTests(unittest.TestCase):
    def test_mesh_has_real_thickness_and_normalized_surface_normals(self):
        self.assertGreater(max(v[2] for v in VERTICES)-min(v[2] for v in VERTICES),7)
        for f in FACES:self.assertAlmostEqual(sum(v*v for v in f.normal),1)
        self.assertEqual({f.material for f in FACES},{'blade','guard','grip','wrap'})

    def test_turning_changes_shape_and_lighting_and_keeps_edge_thickness(self):
        frames=[project_faces((0,0),(0,0,0),(angle,0,0)) for angle in (0,.6,math.pi/2)]
        widths=[max(p[0] for f in fs for p in f['points'])-min(p[0] for f in fs for p in f['points']) for fs in frames]
        self.assertGreater(widths[0],widths[2]+5)
        self.assertGreater(widths[2],5)
        self.assertNotEqual({f['color'] for f in frames[0]},{f['color'] for f in frames[1]})

    def test_perspective_and_global_depth_sort(self):
        faces=scene_faces(1,(300,300),192,208)
        self.assertEqual([f['depth'] for f in faces],sorted((f['depth'] for f in faces),reverse=True))
        self.assertEqual({f['knife'] for f in faces},set(range(5)))
        self.assertTrue(any(f['depth']<0 for f in faces));self.assertTrue(any(f['depth']>0 for f in faces))

    def test_release_positions_and_orientations_are_continuous(self):
        for i in range(5):
            for release in (2.25+i*.22,4.45):
                before=knife_motion(i,release-1e-6,192,208)
                after=knife_motion(i,release+1e-6,192,208)
                self.assertLess(math.dist(before[0],after[0]),.002)
                self.assertLess(math.dist(before[1],after[1]),.002)

    def test_launch_routes_around_body_instead_of_cutting_a_chord(self):
        for direction in (-1,1):
            for scale in (.6,1,1.6):
                w,h=192*scale,208*scale
                for i in range(5):
                    for release in (2.25+i*.22,4.45):
                        for step in range(25):
                            pos,_,_=knife_motion(i,release+step*.01,w,h,direction)
                            ellipse=(pos[0]/(w*.90))**2+((pos[1]+h*.12)/(h*.46))**2
                            self.assertGreaterEqual(ellipse,.999)

    def test_released_knives_keep_world_anchor_when_character_moves(self):
        centers={('seq',i):(100,100) for i in range(5)}
        a=scene_faces(2.7,(100,100),192,208,release_centers=centers)
        b=scene_faces(2.7,(300,250),192,208,release_centers=centers)
        self.assertEqual([f['points'] for f in a if f['knife']==0],[f['points'] for f in b if f['knife']==0])
        self.assertNotEqual([f['points'] for f in a if f['knife']==4],[f['points'] for f in b if f['knife']==4])


class AirQtTests(unittest.TestCase):
    setUpClass=classmethod(Fixture.setUpClass.__func__)
    tearDownClass=classmethod(Fixture.tearDownClass.__func__)
    setUp=Fixture.setUp
    tearDown=Fixture.tearDown
    advance=Fixture.advance
    mouse=Fixture.mouse
    drag=Fixture.drag
    release=Fixture.release

    def ground(self):
        p=self.pet; area=p.screen().availableGeometry()
        p.move(area.center().x()-p.width()//2,area.bottom()-p.height()+1)
        p.body.reset(p.x(),p.y())

    def test_three_Q_presses_raise_higher_with_continuous_position_and_velocity(self):
        self.ground();p=self.pet;start=p.y()
        for i in range(3):
            y=p.body.y;vy=p.body.vy
            self.assertEqual(p.request_skill('Q'),'started')
            self.assertEqual(p.body.y,y)
            self.assertLess(p.body.vy,vy)
            self.advance(.22)
        self.assertLess(p.y(),start-200)
        self.assertLessEqual(len([c for c in p._casts if c['kind']=='Q']),3)
        self.assertAlmostEqual(p.director.last_skill['Q'],self.now-.231)

    def test_Q_while_falling_relaunches_without_snap(self):
        p=self.pet;p.body.release(p.x(),p.y(),vy=250,floor=600,now=self.now)
        p.director.enter('fall',self.now)
        y=p.body.y
        self.assertEqual(p.request_skill('Q'),'started')
        self.assertEqual(p.body.y,y);self.assertLess(p.body.vy,0)
        self.advance(.2);self.assertLess(p.body.y,y)

    def test_key_hold_autorepeat_is_one_impulse_explicit_release_allows_next(self):
        p=self.pet
        p.keyPressEvent(QKeyEvent(QEvent.KeyPress,Qt.Key_Q,Qt.NoModifier))
        first=p.body.vy;serial=p.director.serial
        for _ in range(80):p.keyPressEvent(QKeyEvent(QEvent.KeyPress,Qt.Key_Q,Qt.NoModifier,'q',True))
        self.assertEqual((p.body.vy,p.director.serial),(first,serial))
        self.advance(.22)
        vy=p.body.vy
        p.keyReleaseEvent(QKeyEvent(QEvent.KeyRelease,Qt.Key_Q,Qt.NoModifier))
        p.keyPressEvent(QKeyEvent(QEvent.KeyPress,Qt.Key_Q,Qt.NoModifier))
        self.assertLess(p.body.vy,vy)

    def test_Q_short_cooldown_prevents_duplicate_impulses(self):
        p=self.pet;p.request_skill('Q');vy=p.body.vy
        self.assertEqual(p.request_skill('Q'),'cooldown');self.assertEqual(p.body.vy,vy)

    def test_drag_Q_escapes_while_button_stays_down_and_old_release_cannot_reset(self):
        position=self.drag();p=self.pet;y=p.body.y
        self.assertEqual(p.request_skill('Q'),'started')
        self.assertFalse(p.body.held);self.assertFalse(p._dragging)
        self.assertTrue(p._escaped_press);self.assertEqual(p.body.y,y)
        self.advance(.22);self.assertLess(p.body.y,y)
        before=(p.body.x,p.body.y,p.body.vx,p.body.vy)
        self.mouse(QEvent.MouseMove,(70,90),(position[0]+180,position[1]+180),Qt.LeftButton)
        self.assertEqual((p.body.x,p.body.y,p.body.vx,p.body.vy),before)
        self.release(position)
        self.assertEqual((p.body.x,p.body.y,p.body.vx,p.body.vy),before)
        self.assertFalse(p._click_timer.isActive())
        self.drag(0,0);self.assertTrue(p.body.held)

    def test_drag_C_E_X_also_release_constraint(self):
        for skill in ('C','E','X'):
            self.pet.body.reset(320,280);self.pet.move(320,280)
            self.pet.director.idle(self.now)
            self.pet._escaped_press=False
            self.drag();self.assertEqual(self.pet.request_skill(skill),'started')
            self.assertFalse(self.pet.body.held);self.assertTrue(self.pet.body.airborne)
            self.assertEqual(self.pet.director.skill,skill)
            self.release((350,200));self.now+=2

    def test_air_C_E_X_keep_vertical_velocity_and_resume_motion_on_finish(self):
        for skill in ('C','E','X'):
            p=self.pet;p.body.release(320,280,vy=-250,floor=600,now=self.now)
            p.move(320,280);p.director.enter('rise',self.now)
            p.director.last_skill[skill]=-math.inf
            self.assertEqual(p.request_skill(skill),'started')
            self.assertEqual(p.body.vy,-250)
            before=(p.body.x,p.body.y,p.body.vx,p.body.vy)
            p._finish_activity(self.now)
            self.assertEqual((p.body.x,p.body.y,p.body.vx,p.body.vy),before)
            self.assertEqual(p.director.phase,'rise')
            self.now+=2

    def test_Q_impulse_during_C_E_X_does_not_cancel_their_owner(self):
        for skill in ('C','E','X'):
            p=self.pet;p.director.idle(self.now);p.body.reset(320,280)
            p.director.last_skill[skill]=-math.inf
            self.assertEqual(p.request_skill(skill),'started')
            serial=p.director.serial
            self.assertEqual(p.request_skill('Q'),'started')
            self.assertEqual((p.director.skill,p.director.serial),(skill,serial))
            self.assertLess(p.body.vy,0)
            self.now+=2

    def test_air_combo_uses_one_short_buffer_and_cancels_at_safe_window(self):
        self.ground();p=self.pet
        p.request_skill('Q');self.advance(.20)
        self.assertEqual(p.request_skill('E'),'started')
        self.assertEqual(p.request_skill('X'),'queued')
        for _ in range(30):self.assertIn(p.request_skill('C'),('busy','cooldown'))
        self.assertEqual(p.director.pending[0],'X')
        self.advance(.43)
        self.assertEqual(p.director.skill,'X');self.assertIsNone(p.director.pending)
        self.assertTrue(p.body.airborne)
        self.assertLessEqual(len(p._casts),8)

    def test_buffer_expires_and_no_delayed_automatic_attack(self):
        p=self.pet;p.director.pending=('X',self.now-2)
        p._drain_skill_buffer(self.now)
        self.assertIsNone(p.director.pending);self.assertNotEqual(p.director.skill,'X')

    def test_new_manual_cast_clears_stale_buffer_instead_of_reordering_old_input(self):
        p=self.pet;p.request_skill('E');p.request_skill('X')
        self.now+=.41
        self.assertEqual(p.request_skill('C'),'started')
        self.assertIsNone(p.director.pending)

    def test_escape_releases_only_our_native_mouse_capture(self):
        for ours in (False,True):
            self.drag();p=self.pet
            p.director.last_skill['Q']=-math.inf
            handle=int(p.winId()) if ours else 999999
            with patch('ctypes.windll.user32.GetCapture',return_value=handle),patch('ctypes.windll.user32.ReleaseCapture') as release:
                p.request_skill('Q')
                self.assertEqual(release.call_count,int(ours))
            self.now+=1

    def test_automatic_skill_cannot_steal_air_combo_or_drag(self):
        p=self.pet;p.request_skill('Q');self.advance(.40)
        self.assertEqual(p.request_skill('X','auto'),'busy')
        self.drag();self.assertEqual(p.request_skill('C','auto'),'busy')
        self.assertTrue(p.body.held)

    def test_top_edge_repeated_jumps_remain_visible_and_can_fall_away(self):
        p=self.pet;top=p.screen().availableGeometry().top()
        p.move(320,top+1);p.body.reset(320,top+1)
        for _ in range(10):
            p.request_skill('Q');self.advance(.22)
            self.assertGreaterEqual(p.y(),top)
        self.advance(1)
        self.assertGreater(p.y(),top+20)
        self.assertTrue(math.isfinite(p.body.vy))

    def test_C_projectile_freezes_actual_airborne_hand_at_release(self):
        p=self.pet;p.request_skill('Q');self.advance(.20);p.request_skill('C')
        self.advance(.20)
        cast=next(c for c in p._casts if c['kind']=='C')
        self.assertTrue(cast['released']);origin=cast['origin']
        self.advance(.25)
        self.assertEqual(cast['origin'],origin)
        self.assertNotEqual(p.y()+p.height()*.5,origin[1])

    def test_mesh_rear_is_hidden_by_body_alpha_front_is_visible(self):
        overlay=self.pet._fx
        overlay.setGeometry(0,0,100,100)
        mask=QImage(100,100,QImage.Format_ARGB32_Premultiplied);mask.fill(Qt.transparent)
        mp=QPainter(mask);mp.fillRect(20,20,60,60,QColor('white'));mp.end()
        def face(depth,x,color):return dict(depth=depth,points=((x,25),(x+20,25),(x+10,65)),color=color,alpha=1)
        faces=[face(20,30,(0,0,255)),face(20,0,(0,0,255)),face(-20,55,(255,0,0))]
        image=QImage(100,100,QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
        c=dict(pet=QRect(0,0,100,100),scale=1,elapsed=.1,direction=1,body_mask=mask)
        overlay._mesh_cache_key=None
        with patch('engine.skill_effects.scene_faces',return_value=faces):
            painter=QPainter(image);overlay._draw_blades(painter,c);painter.end()
        self.assertEqual(image.pixelColor(40,35).alpha(),0)
        self.assertGreater(image.pixelColor(10,35).blue(),200)
        self.assertGreater(image.pixelColor(65,35).red(),200)

    def test_landing_happens_once_after_combo_and_effects_are_bounded_and_cleaned(self):
        self.ground();p=self.pet
        p.request_skill('Q');self.advance(.22);p.request_skill('Q');self.advance(.2)
        p.request_skill('E');self.advance(.43);p.request_skill('X')
        self.advance(13)
        self.assertEqual(p.director.phase,'idle');self.assertEqual(p.body.landings,1)
        self.assertFalse(p._casts);self.assertFalse(p._ghosts);self.assertFalse(p._fx.isVisible())


del Fixture  # Imported setup helpers must not make unittest rerun the old suite.
if __name__=='__main__':unittest.main(verbosity=2)
