"""Recovered original smoke, soft spatial haze, physical C/E alignment and exits."""
import math
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt,QRect
from PySide6.QtGui import QImage,QPainter
from engine.smoke_geometry import cloud_bounds,density_at,fill_density,smoke_dimensions,dash_rest_distance
from engine.animation_state import Director
from test_skills import QtSkillTests as Fixture

class SmokeQtTests(unittest.TestCase):
    setUpClass=classmethod(Fixture.setUpClass.__func__)
    tearDownClass=classmethod(Fixture.tearDownClass.__func__)
    setUp=Fixture.setUp;tearDown=Fixture.tearDown;advance=Fixture.advance
    def scene(self,scale=1,direction=1):
        p=self.pet;area=QRect(-1200,0,3600,1400)
        class Screen:
            def availableGeometry(self):return area
        self.screen_patch=patch.object(p,'screen',lambda:Screen());self.screen_patch.start();self.addCleanup(self.screen_patch.stop)
        p.store.prefs['scale']=scale;p.resize(round(192*scale),round(208*scale));p._facing=direction
        p.move(300,area.bottom()-p.height()+1);p.body.reset(p.x(),p.y());p.director=Director(self.now)
        p.director.reset_auto(self.now,'关闭');p._casts.clear();p._dash.started=-math.inf;p._last_tick=self.now
        return p,area
    def image(self,raw=False):
        p=self.pet;image=QImage(p.size(),QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
        painter=QPainter(image);(p._paint_body_raw if raw else p._paint_body)(painter,self.now);painter.end();return image
    @staticmethod
    def alphas(image):
        image=image.convertToFormat(QImage.Format_RGBA8888)
        data=bytes(image.constBits());stride=image.bytesPerLine()
        return [a for y in range(image.height()) for a in data[y*stride+3:y*stride+image.width()*4:4]]
    def enter(self):
        p=self.pet;before=(p.body.x,p.body.y)
        self.assertEqual(p.request_skill('C'),'started');self.advance(1.20)
        cast=next(c for c in p._casts if c['kind']=='C');sample=cast['world'].sample(self.now)
        center=sample['center'];self.assertEqual((p.body.x,p.body.y),before)
        self.assertEqual(p.request_skill('E'),'started');self.assertEqual((p.body.x,p.body.y),before)
        self.advance(.85)
        self.assertEqual(cast['world'].sample(self.now)['center'],center)
        return cast,before
    def test_original_puffs_and_wind_are_restored_exactly(self):
        import ast,hashlib,inspect,json
        from pathlib import Path
        from engine.skill_effects import WindOverlay
        prov=json.loads((Path(__file__).parent/'NATURAL_PROVENANCE.json').read_text(encoding='utf8'))
        text=inspect.getsource(WindOverlay)
        for name,key in (('_cloud_raw','original_cloud_AST_sha256'),('_ribbons','original_ribbons_AST_sha256')):
            node=next(x for x in ast.walk(ast.parse(text)) if isinstance(x,ast.FunctionDef) and x.name==name)
            body=ast.dump(ast.Module(body=node.body,type_ignores=[]),include_attributes=False)
            self.assertEqual(hashlib.sha256(body.encode()).hexdigest(),prov[key])
        self.assertFalse(hasattr(WindOverlay,'_dome'))

    def test_C_E_centered_and_hazy_never_invisible_all_scales_and_directions(self):
        for scale in (.55,1,1.8):
            for direction in (-1,1):
                with self.subTest(scale=scale,direction=direction):
                    p,_=self.scene(scale,direction);cast,before=self.enter()
                    raw=self.alphas(self.image(True));fog=self.alphas(self.image())
                    ratio=sum(fog)/sum(raw)
                    self.assertGreater(ratio,.08);self.assertLess(ratio,.85)
                    self.assertGreater(sum(a>16 for a in fog),100)
                    cx,cy=cast['world'].sample(self.now)['center']
                    self.assertAlmostEqual(p.body.x+p.width()/2,cx,delta=12*scale)
                    self.assertAlmostEqual(p.body.y+p.height()/2,cy,delta=scale)
                    self.assertAlmostEqual(direction*(p.body.x-before[0]),dash_rest_distance()*scale,delta=12*scale)
                    self.screen_patch.stop();self.now+=5

    def test_haze_is_local_and_center_denser_but_retains_shape(self):
        p,_=self.scene();cast,_=self.enter();sample=cast['world'].sample(self.now)
        cx,cy=sample['center'];r=sample['radius']
        self.assertGreater(density_at(sample,cx,cy),density_at(sample,cx+r*.8,cy))
        self.assertLess(density_at(sample,cx,cy),1)
        raw,out=self.image(True),self.image();ratios=[];untouched=0
        for y in range(raw.height()):
            for x in range(raw.width()):
                a,b=raw.pixelColor(x,y).alpha(),out.pixelColor(x,y).alpha()
                if a>128:ratios.append(round(b/a,2))
                if a>32 and density_at(sample,p.x()+x+.5,p.y()+y+.5)==0:
                    self.assertEqual(a,b);untouched+=1
        self.assertGreater(untouched,50);self.assertGreater(len(set(ratios)),20)
        self.assertGreater(min(ratios),0);self.assertLess(min(ratios),.6)

    def test_E_enters_gradually_and_Q_restores_outside_parts(self):
        p,_=self.scene();p.request_skill('C');self.advance(1.2);p.request_skill('E');self.advance(.28)
        edge_raw,edge_out=self.image(True),self.image()
        self.assertGreater(sum(self.alphas(edge_out)),0)
        self.assertLess(sum(self.alphas(edge_out)),sum(self.alphas(edge_raw)))
        self.advance(.55);p.request_skill('Q');self.advance(.3)
        raw,out=self.image(True),self.image()
        self.assertGreater(sum(self.alphas(out)),0)
        sample=next(c for c in p._casts if c['kind']=='C')['world'].sample(self.now)
        clear=0
        for y in range(raw.height()):
            for x in range(raw.width()):
                a,b=raw.pixelColor(x,y).alpha(),out.pixelColor(x,y).alpha()
                if a>32 and density_at(sample,p.x()+x+.5,p.y()+y+.5)==0:
                    self.assertEqual(a,b);clear+=1
        self.assertGreater(clear,100)

    def test_three_Q_leave_cloud_without_anchor_motion_or_teleport(self):
        p,_=self.scene();cast,_=self.enter();anchor=cast['world'].sample(self.now)['center']
        for _ in range(3):
            before=(p.body.x,p.body.y);p.request_skill('Q');self.assertEqual(before,(p.body.x,p.body.y));self.advance(.22)
            self.assertEqual(cast['world'].sample(self.now)['center'],anchor)
        raw,out=self.image(True),self.image()
        self.assertEqual(bytes(raw.constBits()),bytes(out.constBits()));self.assertIn(cast,p._casts)

    def test_original_visual_is_single_pass_outside_actor_overlap(self):
        from PySide6.QtCore import QRectF
        p,_=self.scene();p._fx.setGeometry(0,0,400,400)
        sample=dict(center=(200,200),radius=104,height=91.52,density=1,elapsed=1.5,stage='smoke')
        mask=QImage(192,208,QImage.Format_ARGB32_Premultiplied);mask.fill(Qt.transparent)
        c=dict(pet=QRect(-500,-500,192,208),origin=(200,200),target=(200,200),scale=1,elapsed=1.5,kind='C',world_sample=sample,body_mask=mask)
        images=[]
        for layered in (False,True):
            image=QImage(400,400,QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
            painter=QPainter(image);painter.setRenderHint(QPainter.Antialiasing)
            if layered:
                p._fx._draw_effect(painter,dict(c,layer='rear'));p._fx._draw_effect(painter,dict(c,layer='front'))
            else:p._fx._cloud(painter,200,200,104,1.5,1)
            painter.end();images.append(image)
        self.assertEqual(bytes(images[0].constBits()),bytes(images[1].constBits()))

    def test_original_radius_retained_without_stretching_or_enlarging(self):
        for scale in (.55,1,1.8):
            width,height=round(192*scale),round(208*scale)
            radius,extent=smoke_dimensions(width,height)
            self.assertAlmostEqual(radius/width,104/192);self.assertAlmostEqual(extent/radius,.88)

    def test_expiry_recovers_original_render_and_cleans_effects(self):
        p,_=self.scene();self.enter();self.advance(3)
        self.assertFalse(p._casts);self.assertFalse(p._fx.isVisible())
        raw,out=self.image(True),self.image();self.assertEqual(bytes(raw.constBits()),bytes(out.constBits()))

    def test_effects_toggle_restores_body_without_changing_motion(self):
        p,_=self.scene();self.enter();before=(p.body.x,p.body.y);p.skill_prefs.value['effects']=False
        raw,out=self.image(True),self.image();self.assertEqual(bytes(raw.constBits()),bytes(out.constBits()))
        self.assertEqual(before,(p.body.x,p.body.y))

    def test_restored_support_height_keeps_cloud_at_body_center(self):
        for offset in (42,120):
            p,_=self.scene();p.move(p.x(),p.y()-offset);p.body.reset(p.x(),p.y());cast,_=self.enter()
            self.assertAlmostEqual(cast['world'].sample(self.now)['center'][1],p.y()+p.height()/2)
            raw,out=self.image(True),self.image();ratio=sum(self.alphas(out))/sum(self.alphas(raw))
            self.assertGreater(ratio,.08);self.assertLess(ratio,.85)
            self.screen_patch.stop();self.now+=5

    def test_multiple_smokes_still_retain_blurred_silhouette(self):
        p,_=self.scene();cast,_=self.enter()
        for offset in (0,.01):
            c=dict(cast);c['started']+=offset;p._casts.append(c)
        raw,out=self.image(True),self.image();ratio=sum(self.alphas(out))/sum(self.alphas(raw))
        self.assertGreater(ratio,.06);self.assertLess(ratio,.8)

    def test_boundary_throw_is_bounded_without_moving_actor(self):
        p,area=self.scene();p.move(area.right()-p.width()-5,p.y());p.body.reset(p.x(),p.y())
        before=p.pos();p.request_skill('C');self.advance(1.2);self.assertEqual(before,p.pos())
        sample=p._casts[-1]['world'].sample(self.now);cx,_=sample['center'];r=sample['radius']
        self.assertGreaterEqual(cx-r,area.left());self.assertLessEqual(cx+r,area.right())

del Fixture
if __name__=='__main__':unittest.main(verbosity=2)
