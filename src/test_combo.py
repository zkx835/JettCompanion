"""Direction selection, orthogonal motors and detached effect/fog integration."""
import math
import unittest
from PySide6.QtCore import Qt,QEvent
from PySide6.QtGui import QKeyEvent,QImage,QPainter
from PySide6.QtWidgets import QApplication
from engine.air_motion import DashControl
from engine.world_effects import WorldEffect,intersects_smoke
from test_skills import QtSkillTests as Fixture


class WorldTests(unittest.TestCase):
    def test_ball_has_velocity_then_stationary_smoke_until_expiry(self):
        effect=WorldEffect('C',0,(100,100),(300,110));effect.detach((100,100),(300,110))
        self.assertNotEqual(effect.sample(.4)['velocity'],(0,0))
        self.assertNotEqual(effect.sample(.3)['center'],effect.sample(.4)['center'])
        for now in (1.2,2,3):
            self.assertEqual(effect.sample(now)['center'],(300,110))
            self.assertEqual(effect.sample(now)['velocity'],(0,0))
        self.assertFalse(effect.sample(4)['alive'])

    def test_detach_is_one_time_and_smoke_intersection_is_spatial(self):
        effect=WorldEffect('C',0,(100,100),(300,110))
        effect.detach((100,100),(300,110));effect.detach((800,800),(900,900))
        sample=effect.sample(1.3)
        self.assertEqual(sample['center'],(300,110))
        self.assertTrue(intersects_smoke(sample,(250,50,100,100)))
        self.assertFalse(intersects_smoke(sample,(600,600,100,100)))

    def test_steering_crosses_zero_gradually(self):
        motor=DashControl();motor.start(1,1)
        targets=[]
        for i in range(15):targets.append(motor.sample(1+.01*(i+1),.01,direction=-1))
        self.assertGreater(motor.heading,0)
        for i in range(15,30):motor.sample(1+.01*(i+1),.01,direction=-1)
        self.assertLess(motor.heading,0)
        self.assertLessEqual(max(abs(b-a) for a,b in zip(targets,targets[1:])),180)


class ComboQtTests(unittest.TestCase):
    setUpClass=classmethod(Fixture.setUpClass.__func__)
    tearDownClass=classmethod(Fixture.tearDownClass.__func__)
    setUp=Fixture.setUp
    tearDown=Fixture.tearDown
    advance=Fixture.advance
    mouse=Fixture.mouse
    drag=Fixture.drag
    release=Fixture.release

    def key(self,key,down=True,repeat=False):
        event=QKeyEvent(QEvent.KeyPress if down else QEvent.KeyRelease,key,Qt.NoModifier,'',repeat)
        QApplication.sendEvent(self.pet,event)

    def test_A_E_and_D_E_and_default_face(self):
        p=self.pet
        for direction,key in ((-1,Qt.Key_A),(1,Qt.Key_D)):
            p._direction_order.clear();p._dash.started=-math.inf;p.body.reset(320,280);p.move(320,280)
            p.director.last_skill['E']=-math.inf
            self.key(key);self.key(Qt.Key_E);self.key(Qt.Key_E,False)
            self.advance(.15)
            self.assertEqual(1 if p.body.vx>0 else -1,direction)
            self.key(key,False);self.now+=1
        p._direction_order.clear();p._dash.started=-math.inf;p._facing=-1;p.body.reset(320,280);p.move(320,280)
        p.director.last_skill['E']=-math.inf;p.request_skill('E')
        self.assertLess(p.body.vx,0)

    def test_near_simultaneous_E_then_A_selects_left(self):
        p=self.pet;p._facing=1
        self.key(Qt.Key_E);self.now+=.01;self.key(Qt.Key_A)
        self.advance(.15)
        self.assertLess(p.body.vx,0);self.assertLess(p.x(),320)

    def test_both_direction_keys_first_held_wins_and_release_selects_other(self):
        self.key(Qt.Key_A);self.key(Qt.Key_D)
        self.assertEqual(self.pet._selected_direction(),-1)
        for _ in range(20):self.key(Qt.Key_D,repeat=True)
        self.assertEqual(self.pet._selected_direction(),-1)
        self.key(Qt.Key_A,False)
        self.assertEqual(self.pet._selected_direction(),1)

    def test_A_D_alone_do_not_move_pet_and_focus_loss_clears_direction(self):
        p=self.pet;position=p.pos()
        self.key(Qt.Key_A);self.key(Qt.Key_D);self.advance(.5)
        self.assertEqual(p.pos(),position)
        from PySide6.QtGui import QFocusEvent
        p.focusOutEvent(QFocusEvent(QEvent.FocusOut));self.assertFalse(p._direction_order)

    def test_Q_E_and_E_Q_immediate_same_tick_keep_both_components(self):
        for order in (('Q','E'),('E','Q')):
            p=self.pet;p.director.idle(self.now);p.body.reset(320,400);p.move(320,400)
            p._dash.started=-math.inf
            for k in ('Q','E'):p.director.last_skill[k]=-math.inf
            position=(p.body.x,p.body.y)
            for k in order:self.assertEqual(p.request_skill(k),'started')
            self.assertEqual((p.body.x,p.body.y),position)
            self.assertGreater(abs(p.body.vx),100);self.assertLess(p.body.vy,-300)
            self.advance(.1)
            self.assertNotEqual(p.x(),320);self.assertLess(p.y(),400)
            self.now+=1

    def test_Q_E_Q_and_E_Q_E_refresh_without_velocity_reset(self):
        p=self.pet;p.request_skill('Q');self.advance(.05)
        vy=p.body.vy;self.assertEqual(p.request_skill('E'),'started');self.assertEqual(p.body.vy,vy)
        self.advance(.20);vx=p.body.vx
        self.assertEqual(p.request_skill('Q'),'started');self.assertEqual(p.body.vx,vx)
        self.advance(.10);vy=p.body.vy
        self.assertEqual(p.request_skill('E'),'started');self.assertEqual(p.body.vy,vy)
        self.assertIsNone(p.director.pending)

    def test_E_hold_does_not_refresh_motor_and_explicit_release_does(self):
        p=self.pet;self.key(Qt.Key_E);started=p._dash.started
        for _ in range(30):self.key(Qt.Key_E,repeat=True)
        self.assertEqual(p._dash.started,started)
        self.advance(.32);self.key(Qt.Key_E,False);self.key(Qt.Key_E)
        self.assertGreater(p._dash.started,started)

    def test_grounded_moving_body_keeps_subpixel_position_when_Q_E_are_pressed(self):
        p=self.pet;p.body.reset(320.38,280);p.move(320,280)
        p.body.vx=120
        self.assertEqual(p.request_skill('Q'),'started')
        self.assertEqual(p.body.x,320.38)
        self.assertEqual(p.request_skill('E'),'started')
        self.assertEqual(p.body.x,320.38)

    def test_steering_retains_velocity_before_reversing(self):
        p=self.pet;self.key(Qt.Key_D);p.request_skill('E');self.advance(.16)
        before=p.body.vx
        self.key(Qt.Key_D,False);self.key(Qt.Key_A)
        self.assertEqual(p.body.vx,before)
        self.advance(.06);self.assertGreater(p.body.vx,0)
        self.advance(.22);self.assertLess(p.body.vx,before)

    def test_C_then_E_into_smoke_Q_out_keeps_world_center(self):
        p=self.pet
        # A ground throw lands on the desktop floor; the shared fixture otherwise
        # starts suspended at y=280 with its physics flag deliberately grounded.
        p.move(p.x(),p.screen().availableGeometry().bottom()-p.height()+1);p.body.reset(p.x(),p.y())
        p.request_skill('C');self.advance(1.20)
        cast=next(c for c in p._casts if c['kind']=='C');center=cast['world'].sample(self.now)['center']
        p.request_skill('E');self.advance(.35)
        self.assertEqual(cast['world'].sample(self.now)['center'],center)
        self.assertTrue(p._smoke_samples(self.now))
        p.request_skill('Q');self.advance(.5)
        self.assertEqual(cast['world'].sample(self.now)['center'],center)
        self.assertIn(cast,p._casts)

    def test_X_orbit_and_projectiles_do_not_follow_Q_E_or_new_C(self):
        p=self.pet;p.request_skill('X');cast=next(c for c in p._casts if c['kind']=='X')
        anchor=cast['world'].anchor
        p.request_skill('Q');p.request_skill('E');self.advance(.55)
        self.assertEqual(p.request_skill('C'),'started');self.advance(.20)
        self.assertIn(cast,p._casts);self.assertNotIn('retired',cast)
        self.assertEqual(cast['world'].anchor,anchor)
        item=next(c for c in p._fx.context['effects'] if c['kind']=='X')
        self.assertEqual(item['scene_center'],anchor)

    def test_drag_does_not_destroy_detached_smoke_or_knives(self):
        p=self.pet;p.request_skill('C');self.advance(.75);p.request_skill('X');self.advance(.1)
        casts=[c for c in p._casts if c['kind'] in ('C','X')]
        self.drag()
        for cast in casts:self.assertIn(cast,p._casts)
        self.assertEqual(p.request_skill('Q'),'started')

    def test_fog_is_local_gradient_not_whole_sprite_opacity_and_restores(self):
        p=self.pet
        p._phase_visual_token=p._phase_previous_pix=p._phase_last_pix=None
        def render(raw=False):
            img=QImage(p.size(),QImage.Format_ARGB32_Premultiplied);img.fill(Qt.transparent)
            painter=QPainter(img)
            (p._paint_body_raw if raw else p._paint_body)(painter,self.now)
            painter.end();return img
        clear=render(True)
        from engine.smoke_geometry import smoke_dimensions
        radius,height=smoke_dimensions(p.width(),p.height())
        # Put the restored natural cloud boundary across the sprite.
        center=(p.x()+p.width()*.55+radius*.96,p.y()+p.height()*.56)
        p._cast_origin=p._cast_target=center;p._new_cast('C',self.now-1.4)
        cast=p._casts[-1];cast['world'].detach(center,center);cast['released']=True
        fog=render();ratios=[];unchanged=0
        for y in range(clear.height()):
            for x in range(clear.width()):
                a=clear.pixelColor(x,y).alpha();b=fog.pixelColor(x,y).alpha()
                if a>240:
                    ratios.append(round(b/a,2))
                    if x<60 and a==b:unchanged+=1
        self.assertGreater(unchanged,50);self.assertLess(min(ratios),.70);self.assertGreater(len(set(ratios)),20)
        p._casts.clear();restored=render()
        self.assertEqual(bytes(clear.constBits()),bytes(restored.constBits()))

    def test_rear_compositing_cannot_erase_an_existing_foreground_effect(self):
        from PySide6.QtCore import QRect,QRectF
        from PySide6.QtGui import QColor
        p=self.pet;overlay=p._fx;overlay.setGeometry(0,0,100,100)
        image=QImage(100,100,QImage.Format_ARGB32_Premultiplied);image.fill(QColor('red'))
        mask=QImage(100,100,QImage.Format_ARGB32_Premultiplied);mask.fill(Qt.white)
        painter=QPainter(image)
        overlay._rear_layer(painter,dict(pet=QRect(0,0,100,100),body_mask=mask),QRectF(0,0,100,100),
                            lambda layer:layer.fillRect(0,0,100,100,QColor('blue')))
        painter.end();self.assertEqual(image.pixelColor(50,50),QColor('red'))

    def test_two_minutes_mixed_inputs_have_bounded_effects_and_settle(self):
        p=self.pet
        # Simulated time soak uses real event handlers/integration, without slow
        # wall-clock sleep or a test-only replacement motion implementation.
        for step in range(3600):
            if step%23==0:p.request_skill('Q')
            if step%29==0:p.request_skill('E')
            if step%101==0:p.request_skill('C')
            if step%247==0:p.request_skill('X')
            self.advance(.033)
            self.assertLessEqual(len(p._casts),12)
            self.assertLessEqual(len(p._ghosts),5)
            self.assertGreaterEqual(p.y(),p.screen().availableGeometry().top())
        self.advance(18)
        self.assertFalse(p._casts);self.assertEqual(p.director.phase,'idle')


del Fixture
if __name__=='__main__':unittest.main(verbosity=2)
