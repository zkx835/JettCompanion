"""Opt-in isolated packaged diagnostic; never uses real chats or provider keys."""
import argparse
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import uuid

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--self-test',action='store_true')
    parser.add_argument('--diagnostics-dir',type=Path,required=True)
    args=parser.parse_args()
    out=args.diagnostics_dir.resolve();out.mkdir(parents=True,exist_ok=True)
    from PySide6.QtCore import Qt,QPoint,QTimer,QRect
    from PySide6.QtGui import QImage
    from PySide6.QtNetwork import QSslSocket
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from engine import legacy_runtime as legacy
    from engine.core import LocalStore
    from engine.service_store import ServiceStore
    from engine.ai_companion import AICompanion
    from engine.ai_store import ChatStore
    from engine.ai_controller import ConversationManager
    from engine.ai_config import ModelProfile,WindowsSecrets
    from engine.release_paths import seed_pet,APP_VERSION
    from engine.companion import configure_fonts
    root=Path(__file__).resolve().parent
    app=QApplication([]);app.setQuitOnLastWindowClosed(False);configure_fonts()
    checks={};errors=[];positions=[];reports={}
    def check(name,value):
        checks[name]=bool(value)
        if not value:errors.append(name)
    sys.excepthook=lambda kind,value,tb:errors.append('callback:'+kind.__name__)
    class Secrets:
        def __init__(self):self.values={}
        def get(self,k):return self.values.get(k,'')
        def put(self,k,v):self.values[k]=v
        def delete(self,k):self.values.pop(k,None)
    class Handler(BaseHTTPRequestHandler):
        records=[]
        def log_message(self,*args):pass
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            type(self).records.append(payload)
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            try:
                for word in ('好耶，','打包测试通过 ','(≧▽≦)'):
                    self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{'content':word}}]},ensure_ascii=False)+'\n\n').encode())
                    self.wfile.flush();time.sleep(.05)
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    threading.Thread(target=server.serve_forever,daemon=True).start()
    with tempfile.TemporaryDirectory(prefix='isolated-',dir=out) as temporary:
        folder=Path(temporary)/'pets/jett';seed_pet(root/'pets/jett',folder)
        legacy.PETS_ROOT=folder.parent;legacy.DB_PATH=folder/'no-external-integration.db'
        state=LocalStore(folder/'.companion/state.json')
        state.set_preferences(dict(agent_links=False,frequency='关闭',active_surprises=False))
        ServiceStore(folder/'.companion/services.sqlite3').set_settings(dict(network=False,auto_refresh=False))
        cfg=legacy.PetConfig.load('jett')
        pet=AICompanion(cfg,{'default':legacy.SpriteSheet(cfg.sprite_path,cfg.frame_w,cfg.frame_h)},root/'pets/jett',state)
        pet.skill_prefs.value.update(auto='关闭',combos=False,global_keys=False);pet.apply_skill_preferences()
        pet.ai=ConversationManager(ChatStore(folder/'.companion/ai/chat.sqlite3'),Secrets(),pet)
        area=pet.screen().availableGeometry();pet.move(area.left()+round(area.width()*.35),area.bottom()-pet.height()+1);pet.body.reset(pet.x(),pet.y());pet.show()
        check('all_character_atlases_loaded',not pet.asset_warning and not pet.skill_art_warning)
        check('native_windows',app.platformName()=='windows')
        check('qt_tls_backend_available',QSslSocket.supportsSsl())
        reports['tls_backends']=QSslSocket.availableBackends()
        check('transparent_frameless_pet',pet.testAttribute(Qt.WA_TranslucentBackground) and bool(pet.windowFlags()&Qt.FramelessWindowHint))
        initial={};single=[];play=pet.play
        def track(*a,**kw):single.append(a);return play(*a,**kw)
        pet.play=track
        def double():
            pet.activateWindow();pet.setFocus();app.processEvents()
            QTest.mouseClick(pet,Qt.LeftButton,pos=QPoint(90,125));QTest.mouseDClick(pet,Qt.LeftButton,pos=QPoint(90,125));QTest.mouseRelease(pet,Qt.LeftButton,pos=QPoint(90,125))
        def opened():
            panel=pet._chat_panel
            check('double_click_chat_focus',bool(panel and panel.isVisible() and panel.hasFocus()))
            check('no_single_click_on_double',not single)
            check('organic_bubble_transparent_corners',not panel.mask().contains(QPoint(0,0)))
            panel.grab().save(str(out/'bubble.png'));pet.grab().save(str(out/'character.png'))
            p=replace(ModelProfile.create('compatible'),base_url='http://127.0.0.1:'+str(server.server_port)+'/v1',model='release-mock')
            pet.ai.save_profile(p);pet.ai.select_profile(p.id)
            panel.setPlainText('本机打包测试第一问');QTest.keyClick(panel,Qt.Key_Return)
        def next_turn():
            panel=pet._chat_panel
            check('frozen_stream_reply','打包测试通过' in panel.toPlainText() and not pet.ai.active)
            QTest.keyClicks(panel,'Second turn');QTest.keyClick(panel,Qt.Key_Return)
        def context():
            panel=pet._chat_panel
            check('multiturn_context',[x['role'] for x in Handler.records[-1]['messages']]==['system','user','assistant','user'])
            check('sunny_persona_bundled','阳光' in Handler.records[-1]['messages'][0]['content'] and '颜文字' in Handler.records[-1]['messages'][0]['content'])
            before=dict(pet.director.last_skill);QTest.keyClicks(panel,'QECXAD qecxad')
            check('chat_keys_not_skills',before==pet.director.last_skill and not pet._direction_order)
            draft=panel.toPlainText();double();check('double_click_hides',not panel.isVisible());double();app.processEvents()
            check('toggle_retains_text',panel.isVisible() and panel.toPlainText()==draft)
            pet.open_ai_settings();dialog=pet._ai_settings;dialog.probe()
        def settings():
            dialog=pet._ai_settings
            check('model_configuration_connection_test',not dialog.jobs and '成功' in dialog.status.text())
            dialog.close();pet._chat_panel.hide()
            check('C_cast',pet.request_skill('C')=='started')
        def dash():
            cast=next((c for c in pet._casts if c['kind']=='C'),None)
            sample=cast['world'].sample(time.monotonic()) if cast else {}
            check('C_smoke_visible',sample.get('stage')=='smoke' and sample.get('density',0)>0)
            initial['cloud']=sample.get('center')
            check('E_dash',pet.request_skill('E')=='started')
        def after_dash():
            samples=pet._smoke_samples(time.monotonic())
            check('smoke_world_independent',bool(samples) and samples[0]['center']==initial.get('cloud'))
            check('effects_mouse_passthrough',bool(pet._fx.windowFlags()&Qt.WindowTransparentForInput))
            if samples:
                cx,cy=samples[0]['center'];r=140
                pet._fx.grab(QRect(int(cx-pet._fx.x()-r),int(cy-pet._fx.y()-r),r*2,r*2)).save(str(out/'smoke-effects.png'))
            pet.enter_skill_control();QTest.keyClick(pet,Qt.Key_Q)
            check('Q_upward_impulse',pet.body.vy<0)
            initial['height']=pet.body.y
            QTimer.singleShot(300,pet,multi_jump)
        def multi_jump():
            y=pet.body.y;QTest.keyClick(pet,Qt.Key_Q)
            check('Q_multijump',pet.body.vy<0 and y<initial.get('height',y))
            QTest.keyPress(pet,Qt.Key_A);QTest.keyClick(pet,Qt.Key_E);QTest.keyRelease(pet,Qt.Key_A)
            check('air_QE_with_direction',pet.body.airborne and pet.body.vy<0 and pet._dash.heading<0)
            QTimer.singleShot(500,pet,blades)
        def blades():
            check('X_cast',pet.request_skill('X') in ('started','queued'))
            QTimer.singleShot(850,pet,knives)
        def knives():
            check('X_3D_knife_mesh',bool(pet._fx._mesh_cache_faces))
            pet._fx.grab(QRect(pet.x()-pet._fx.x()-150,pet.y()-pet._fx.y()-80,500,420)).save(str(out/'knife-effects.png'))
            check('animation_timer_active',pet._visual_timer.isActive())
            pet.open_pocket();check('pocket_opens',pet._panel.isVisible());pet._panel.hide()
            pet.open_service('番茄钟');check('tools_panel_opens',pet._service_panel.isVisible());pet._service_panel.hide()
        def credentials():
            namespace='JettReleaseDiagnostic-'+uuid.uuid4().hex;secrets=WindowsSecrets(namespace)
            ident=uuid.uuid4().hex;value='diagnostic-'+uuid.uuid4().hex
            try:
                secrets.put(ident,value);check('windows_secure_credential_roundtrip',secrets.get(ident)==value)
            finally:secrets.delete(ident)
        def finish():
            check('no_pending_ai_requests',not pet.ai.active and not pet.ai.network.requests)
            path=pet.ai.store.path;cid=pet._chat_panel.cid;pet.shutdown_ai()
            recovered=ChatStore(path);check('chat_history_recovers',len(recovered.messages(cid))==4)
            recovered.delete(cid);check('chat_history_deletes',not recovered.exists(cid));recovered.close()
            pet._hide_panels();pet.shutdown_skills();pet.services.shutdown();pet.hide();app.quit()
        schedules=((200,double),(900,opened),(1500,next_turn),(2100,context),(2750,settings),
                   (4100,dash),(4600,after_dash),(7100,credentials),(12000,finish))
        pulse=QTimer(pet);pulse.timeout.connect(lambda:positions.append((time.monotonic(),pet.body.x,pet.body.y)));pulse.start(33)
        for delay,operation in schedules:QTimer.singleShot(delay,pet,operation)
        QTimer.singleShot(18000,lambda:app.exit(42))
        result=app.exec();check('normal_completion',result==0)
        pet._hide_panels();pet.shutdown_skills();pet.shutdown_ai();pet.services.shutdown();pet.close()
        report=dict(passed=not errors,checks=checks,errors=errors,version=APP_VERSION,frozen=bool(getattr(sys,'frozen',False)),
                    external_inference=False,private_user_data_used=False,requests=len(Handler.records),
                    tls=reports,max_event_gap_seconds=round(max((b[0]-a[0] for a,b in zip(positions,positions[1:])),default=0),3))
        (out/'self-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        pet.deleteLater();app.processEvents()
    server.shutdown();server.server_close()
    return 0 if report['passed'] else 1
