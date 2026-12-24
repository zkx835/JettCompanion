"""Protocol HTTP fixture, persistence, cancellation, safe UI and pet regression.

No real API keys/models/chat data. A loopback-only HTTP server simulates providers.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import json,threading,time,tempfile,unittest,uuid,shutil
from dataclasses import replace
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from PySide6.QtCore import Qt,QEvent,QUrl,QTimer
from PySide6.QtGui import QInputMethodEvent,QKeyEvent,QFocusEvent
from PySide6.QtWidgets import QApplication,QLineEdit
from PySide6.QtTest import QTest
from engine.ai_config import ModelProfile
from engine.ai_providers import adapter,StreamDecoder,ProtocolError
from engine.ai_store import ChatStore
from engine.ai_persona import persona_prompt
from engine.ai_controller import ConversationManager
from engine.ai_ui import ChatInput,SafeBrowser,ChatPanel,ProfileDialog,MessageBubble
from engine.companion import configure_fonts

ROOT=Path(__file__).resolve().parent;SCRATCH=ROOT.parents[1]/'work/ai-tests';SCRATCH.mkdir(parents=True,exist_ok=True)
app=QApplication.instance() or QApplication([]);configure_fonts()

class MemorySecrets:
    def __init__(self):self.data={}
    def get(self,key):return self.data.get(key,'')
    def put(self,key,value):self.data[key]=value
    def delete(self,key):self.data.pop(key,None)

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    records=[]
    def log_message(self,*args):pass
    def answer(self,value,status=200,extra=None):
        body=json.dumps(value,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        for key,val in (extra or {}).items():self.send_header(key,val)
        self.end_headers();self.wfile.write(body)
    def do_GET(self):
        type(self).records.append(('GET',self.path,None,self.headers.get('Authorization')))
        self.answer({'models':[{'name':'fixture-local'}]} if self.path.endswith('/api/tags') else {'data':[{'id':'fixture-chat'},{'id':'slow'}]})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
        type(self).records.append(('POST',self.path,body,self.headers.get('Authorization')))
        model=body['model']
        if model.startswith('error'):
            self.answer({'error':{'message':'DO_NOT_LEAK_SERVER_SECRET'}},int(model[5:]));return
        if model=='redirect':self.answer({},307,{'Location':'/collector'});return
        if model=='json':self.answer({'choices':[{'message':{'content':'JSON回答'},'finish_reason':'stop'}]});return
        if model=='hang':time.sleep(.5)
        ollama=self.path.endswith('/api/chat')
        content=['你好，','风来了。'] if model!='slow' else ['一','二','三','四','五','六']
        if model=='empty':content=['']
        self.send_response(200);self.send_header('Content-Type','application/x-ndjson' if ollama else 'text/event-stream');self.send_header('Connection','close');self.end_headers()
        try:
            for text in content:
                if model=='tools':value={'choices':[{'delta':{'tool_calls':[{'name':'exec'}]}}]}
                elif ollama:value={'message':{'content':text},'done':False}
                else:value={'choices':[{'delta':{'content':text},'finish_reason':None}]}
                line=(json.dumps(value,ensure_ascii=False)+'\n') if ollama else ('data: '+json.dumps(value,ensure_ascii=False)+'\r\n\r\n')
                data=line.encode()
                for chunk in (data[:12],data[12:17],data[17:]):self.wfile.write(chunk);self.wfile.flush()
                time.sleep(.10 if model=='slow' else .006)
                if model=='broken':return
            if ollama:last=json.dumps({'done':True,'message':{'content':''},'prompt_eval_count':7,'eval_count':2})+'\n'
            else:last='data: '+json.dumps({'choices':[{'delta':{},'finish_reason':'stop'}],'usage':{'prompt_tokens':7,'completion_tokens':2,'total_tokens':9}})+'\n\ndata: [DONE]\n\n'
            self.wfile.write(last.encode());self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
        self.close_connection=True

SERVER=ThreadingHTTPServer(('127.0.0.1',0),Handler);SERVER.daemon_threads=True
THREAD=threading.Thread(target=SERVER.serve_forever,daemon=True);THREAD.start()
URL='http://127.0.0.1:'+str(SERVER.server_port)

def wait_for(predicate,timeout=3500):
    deadline=time.monotonic()+timeout/1000
    while not predicate() and time.monotonic()<deadline:QTest.qWait(10)
    if not predicate():raise AssertionError('async operation did not finish')

class ProfileProtocolTests(unittest.TestCase):
    def p(self,kind='compatible'):return replace(ModelProfile.create(kind),base_url=URL+'/'+kind,model='fixture-chat')
    def test_all_five_provider_request_contracts_are_distinct(self):
        messages=[{'role':'user','content':'你好'}]
        for kind in ('openai','deepseek','compatible','lmstudio','ollama'):
            a=adapter(self.p(kind));data=a.payload(messages)
            self.assertEqual(data['messages'],messages)
            if kind=='openai':self.assertIn('max_completion_tokens',data);self.assertFalse(data['store']);self.assertIn('stream_options',data)
            elif kind=='ollama':self.assertIn('options',data);self.assertNotIn('max_tokens',data);self.assertEqual(a.wire,'ndjson')
            else:self.assertIn('max_tokens',data);self.assertNotIn('store',data);self.assertNotIn('stream_options',data)
    def test_endpoint_validation_and_local_trust(self):
        for url in ('file:///x','http://example.com/v1','https://user:secret@example.com','https://example.com?key=secret','https://example.com/#x','https://example.com/../v1','https://example.com/a b'):
            with self.assertRaises(ValueError):replace(self.p(),base_url=url).validate()
        for host in ('192.168.1.2','localhost.evil','example.com'):
            with self.assertRaises(ValueError):replace(self.p('ollama'),base_url='http://'+host+':11434').validate()
        replace(self.p('ollama'),base_url='http://192.168.1.2:11434',trusted_remote=True).validate()
        replace(self.p('lmstudio'),base_url='http://[::1]:1234/v1').validate()
    def test_parameter_selection_and_stream_off(self):
        p=replace(self.p(),stream=False,include_usage=True,limit_field='max_completion_tokens')
        data=adapter(p).payload([]);self.assertFalse(data['stream']);self.assertIn('max_completion_tokens',data);self.assertNotIn('stream_options',data)
    def test_sse_split_every_byte_and_unicode_crlf_keepalive(self):
        decoder=StreamDecoder('sse');events=[]
        value=': ping\r\ndata: '+json.dumps({'choices':[{'delta':{'content':'中文🌬'}}]},ensure_ascii=False)+'\r\n\r\ndata: [DONE]\r\n\r\n'
        for byte in value.encode():events+=decoder.feed(bytes([byte]))
        self.assertEqual(events[0]['choices'][0]['delta']['content'],'中文🌬');self.assertTrue(decoder.done)
    def test_ndjson_final_line_and_malformed_limit(self):
        decoder=StreamDecoder('ndjson');self.assertEqual(decoder.feed(b'{"done":true}',final=True),[{'done':True}])
        with self.assertRaises(ProtocolError):StreamDecoder('sse').feed(b'x'*262145)
        with self.assertRaises(ProtocolError):StreamDecoder('ndjson').feed(b'bad\n')
    def test_persona_modes_and_boundaries(self):
        self.assertIn('没有接入屏幕',persona_prompt());self.assertIn('普通AI助手',persona_prompt('assistant'))
        self.assertIn('人格强度鲜明',persona_prompt(strength=3));self.assertNotIn('人格参考捷风',persona_prompt(strength=0))
    def test_malformed_structures_fail_cleanly(self):
        for data in ({'usage':[]},{'choices':['bad']},{'choices':[{'delta':'bad'}]}):
            with self.assertRaises(ProtocolError):adapter(self.p()).event(data)
        with self.assertRaises(ProtocolError):adapter(self.p('ollama')).event({'message':'bad'})

class ChatTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=SCRATCH);self.path=Path(self.temp.name)/'chat.sqlite3'
        self.store=ChatStore(self.path);self.secrets=MemorySecrets();self.manager=ConversationManager(self.store,self.secrets)
        self.profile=replace(ModelProfile.create('compatible'),base_url=URL+'/compatible',model='fixture-chat')
        self.manager.save_profile(self.profile);self.cid=self.store.create();self.windows=[]
    def tearDown(self):
        for window in self.windows:window.hide();window.deleteLater()
        self.manager.close();self.manager.deleteLater();app.processEvents();self.temp.cleanup()
    def end(self,cid=None):wait_for(lambda:(cid or self.cid) not in self.manager.active)
    def assistant(self,cid=None):return [r for r in self.store.messages(cid or self.cid) if r['role']=='assistant'][-1]
    def choose(self,model,kind='compatible'):
        p=replace(self.profile,model=model,kind=kind,base_url=URL+'/'+kind)
        self.manager.save_profile(p);return p
    def test_all_provider_types_really_stream_over_loopback_http(self):
        for kind in ('deepseek','openai','compatible','ollama','lmstudio'):
            p=self.choose('fixture-chat',kind);self.secrets.put(p.id,'test-only-key')
            self.manager.send(self.cid,'测试'+kind);self.end()
            answer=self.assistant();self.assertEqual(answer['status'],'complete');self.assertEqual(answer['content'],'你好，风来了。')
            self.assertEqual(json.loads(answer['usage'])['total_tokens'],9)
    def test_models_discovery_all_kinds_and_probe(self):
        for kind in ('deepseek','openai','compatible','ollama','lmstudio'):
            p=self.choose('fixture-chat',kind);result=[];status=[]
            req=self.manager.probe(p,'test-only-key',True);req.models_ready.connect(result.append);req.done.connect(lambda *args:status.append(args))
            wait_for(lambda:bool(status));self.assertEqual(status[0][0],'complete');self.assertTrue(result[0])
        req=self.manager.probe(self.profile,'',False);done=[];req.done.connect(lambda *a:done.append(a));wait_for(lambda:bool(done))
        self.assertEqual(done[0][0],'complete')
    def test_streaming_partial_then_stop_and_no_auto_resend(self):
        self.choose('slow');before=len(Handler.records);self.manager.send(self.cid,'慢一点')
        wait_for(lambda:bool(self.assistant()['content']));self.manager.stop(self.cid)
        partial=self.assistant();self.assertEqual(partial['status'],'stopped');self.assertTrue(partial['content']);self.assertNotEqual(partial['content'],'一二三四五六')
        QTest.qWait(200);self.assertEqual(len(Handler.records),before+1)
    def test_same_conversation_busy_but_other_conversation_independent(self):
        self.choose('slow');self.manager.send(self.cid,'第一个')
        with self.assertRaises(ValueError):self.manager.send(self.cid,'重复')
        other=self.store.create();self.manager.send(other,'第二个')
        with self.assertRaises(ValueError):self.manager.send(self.store.create(),'第三个')
        self.end();self.end(other);self.assertEqual(self.assistant()['content'],'一二三四五六');self.assertEqual(self.assistant(other)['content'],'一二三四五六')
    def test_model_switch_keeps_inflight_snapshot_and_new_model_for_next(self):
        old=self.choose('slow');self.manager.send(self.cid,'第一轮')
        self.choose('json');self.end();self.assertEqual(self.assistant()['model'],'slow')
        self.manager.send(self.cid,'第二轮');self.end();self.assertEqual(self.assistant()['model'],'json');self.assertEqual(self.assistant()['content'],'JSON回答')
    def test_multiturn_context_and_regenerate_do_not_duplicate_user(self):
        self.manager.send(self.cid,'第一问');self.end();self.manager.send(self.cid,'第二问');self.end()
        messages,_=self.store.context(self.cid,self.profile)
        self.assertEqual([m['role'] for m in messages],['system','user','assistant','user'])
        self.manager.send(self.cid,regenerate=True);self.end()
        rows=self.store.messages(self.cid);self.assertEqual(sum(r['role']=='user' for r in rows),2)
        self.assertEqual(sum(r['status']=='superseded' for r in rows),1)
    def test_failed_and_partial_turns_are_excluded_and_context_is_bounded(self):
        self.store.add(self.cid,'user','failed prompt','complete',self.profile);self.store.add(self.cid,'assistant','partial','stopped',self.profile)
        for n in range(8):
            self.store.add(self.cid,'user',str(n)*700,'complete',self.profile);self.store.add(self.cid,'assistant','A'*700,'complete',self.profile)
        self.store.add(self.cid,'user','最新问题','complete',self.profile)
        context,used=self.store.context(self.cid,replace(self.profile,context_chars=4000))
        self.assertLessEqual(used,4000);self.assertEqual(context[0]['role'],'system');self.assertEqual(context[-1]['content'],'最新问题')
        self.assertFalse(any(m['content']=='partial' for m in context));self.assertEqual((len(context)-2)%2,0)
    def test_oversized_user_is_rejected_before_db_or_request(self):
        with self.assertRaises(ValueError):self.manager.send(self.cid,'x'*16001)
        self.assertFalse(self.store.messages(self.cid));self.assertFalse(self.manager.active)
    def test_delete_during_stream_cannot_resurrect_or_write_into_another_chat(self):
        self.choose('slow');self.manager.send(self.cid,'删除');other=self.store.create();self.manager.delete(self.cid)
        QTest.qWait(150);self.assertFalse(self.store.exists(self.cid));self.assertFalse(self.store.messages(other));self.assertFalse(self.manager.active)
    def test_auth_quota_notfound_and_unavailable_errors_do_not_echo_server_secrets(self):
        for status in (400,401,402,403,404,429,500,503):
            self.choose('error'+str(status));self.manager.send(self.cid,'测试');self.end()
            answer=self.assistant();self.assertEqual(answer['status'],'failed');self.assertIn(str(status),answer['error']);self.assertNotIn('DO_NOT_LEAK',answer['error'])
    def test_redirect_refused_and_credentials_not_forwarded(self):
        self.choose('redirect');self.secrets.put(self.profile.id,'test-only-key');count=len(Handler.records)
        self.manager.send(self.cid,'跳转');self.end();self.assertIn('重定向',self.assistant()['error'])
        self.assertEqual(len(Handler.records),count+1);self.assertFalse(any(r[1]=='/collector' for r in Handler.records))
    def test_timeout_cancel_and_truncated_stream_preserve_partial(self):
        self.choose('hang');self.manager.send(self.cid,'超时');QTimer.singleShot(50,self.manager.active[self.cid].request.timeout)
        self.end();self.assertEqual(self.assistant()['status'],'failed');self.assertIn('超时',self.assistant()['error'])
        self.choose('broken');self.manager.send(self.cid,'断开');self.end();self.assertTrue(self.assistant()['content']);self.assertEqual(self.assistant()['status'],'failed')
    def test_tool_calls_are_not_executable_and_are_rejected(self):
        self.choose('tools');self.manager.send(self.cid,'工具');self.end();self.assertEqual(self.assistant()['status'],'failed')
    def test_cancel_before_dispatch_makes_no_post(self):
        count=len(Handler.records);self.manager.send(self.cid,'取消');self.manager.stop(self.cid);QTest.qWait(80)
        self.assertEqual(len(Handler.records),count);self.assertEqual(self.assistant()['status'],'stopped')
    def test_connection_refused_safe_and_discovery_has_one_bounded_retry(self):
        import socket
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
        p=replace(self.profile,base_url='http://127.0.0.1:'+str(port),timeout=5)
        req=self.manager.probe(p,'',True);done=[];req.done.connect(lambda *a:done.append(a));wait_for(lambda:bool(done),12000)
        self.assertEqual(req.attempt,1);self.assertEqual(done[0][0],'failed');self.assertTrue('连接失败' in done[0][2] or '超时' in done[0][2])
    def test_plain_profile_database_never_contains_test_secret_and_endpoint_change_clears_key(self):
        secret='test-key-'+uuid.uuid4().hex;self.manager.save_profile(self.profile,secret)
        self.store.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertNotIn(secret.encode(),self.path.read_bytes())
        self.assertNotIn('api_key',self.profile.public())
        p=replace(self.profile,base_url=URL+'/changed');self.manager.save_profile(p)
        self.assertFalse(self.secrets.get(p.id))
    def test_restart_recovers_interrupted_text_and_delete_persists(self):
        mid=self.store.add(self.cid,'assistant','半截','generating',self.profile)
        self.store.db.commit();other=ChatStore(self.path)
        self.assertEqual(other.messages(self.cid)[0]['status'],'interrupted');self.assertEqual(other.messages(self.cid)[0]['content'],'半截')
        other.delete(self.cid);other.close();self.assertFalse(self.store.exists(self.cid))
    def test_usage_unknown_is_not_invented(self):
        self.choose('json');self.manager.send(self.cid,'用量');self.end();self.assertEqual(json.loads(self.assistant()['usage']),{})
    def test_empty_visible_answer_is_not_marked_as_successful_chat(self):
        self.choose('empty');self.manager.send(self.cid,'空白');self.end();self.assertEqual(self.assistant()['status'],'failed');self.assertIn('可见文本',self.assistant()['error'])
    def test_fifty_completed_requests_clean_network_and_manager(self):
        for i in range(50):self.manager.send(self.cid,'测试'+str(i));self.end()
        app.processEvents();self.assertFalse(self.manager.active);self.assertFalse(self.manager.network.requests);self.assertFalse(self.manager.flush_timer.isActive())
    def test_chat_switch_during_stream_routes_reply_to_original(self):
        class Pet:
            def x(self):return 20
            def y(self):return 20
            def width(self):return 192
            def height(self):return 208
            def screen(self):return app.primaryScreen()
        # Actual dialog needs QWidget parent; use independent QWidget with screen geometry.
        from PySide6.QtWidgets import QWidget
        pet=QWidget();pet.open_ai_settings=lambda:None;pet.resize(192,208)
        panel=ChatPanel(pet,self.manager);self.windows+=[pet,panel];panel.show();panel.cid=self.cid
        self.choose('slow');self.manager.send(self.cid,'A');other=self.store.create();panel.cid=other;panel.reload_sessions()
        self.end();panel.refresh();self.assertEqual(panel.cid,other);self.assertFalse(panel.bubbles)
        self.assertEqual(self.assistant()['content'],'一二三四五六')
    def test_chat_hide_continues_generation_and_closed_window_does_not_quit(self):
        from PySide6.QtWidgets import QWidget
        pet=QWidget();pet.open_ai_settings=lambda:None;pet.resize(192,208)
        panel=ChatPanel(pet,self.manager);self.windows+=[pet,panel];panel.cid=self.cid;panel.show()
        self.choose('slow');self.manager.send(self.cid,'后台');panel.close();self.assertFalse(panel.isVisible());self.end()
        self.assertEqual(self.assistant()['status'],'complete')

class InputTests(unittest.TestCase):
    def test_enter_shift_enter_and_ime_preedit(self):
        field=ChatInput();events=[];field.send_requested.connect(lambda:events.append(1))
        field.setPlainText('中文 English');QTest.keyClick(field,Qt.Key_Return,Qt.ShiftModifier);self.assertFalse(events)
        field.inputMethodEvent(QInputMethodEvent('拼音',[]));field.keyPressEvent(QKeyEvent(QEvent.KeyPress,Qt.Key_Return,Qt.NoModifier));self.assertFalse(events)
        field.inputMethodEvent(QInputMethodEvent('',[]));QTest.keyClick(field,Qt.Key_Return);self.assertEqual(events,[1]);field.deleteLater()
    def test_markdown_html_and_image_resources_cannot_execute_or_load(self):
        browser=SafeBrowser();browser.display('**中文**\n<script>alert(1)</script>\n![x](file:///private.png)')
        self.assertIn('<script>',browser.toPlainText());self.assertIsNone(browser.loadResource(QTextDocument.ImageResource,QUrl('https://example.com/image')))
        with patch('engine.ai_ui.QDesktopServices.openUrl') as opened:
            for url in ('javascript:alert(1)','file:///x','https://name:secret@example.com'):browser.open_link(QUrl(url))
            opened.assert_not_called()
        browser.deleteLater()
    def test_message_and_code_copy_preserve_plain_text(self):
        from PySide6.QtGui import QTextDocument
        row=dict(role='assistant',model='mock',content='```c\nint x=1;\n```',status='complete',usage='{}',error='')
        bubble=MessageBubble(row);self.assertEqual(len(bubble.buttons),1);bubble.buttons[0].click()
        self.assertEqual(app.clipboard().text(),'int x=1;');self.assertIn('用量未提供',bubble.foot.text());bubble.deleteLater()
    def test_server_model_labels_cannot_become_rich_html(self):
        row=dict(role='assistant',model='<img src="file:///private.png">',content='text',status='complete',usage='{}',error='')
        bubble=MessageBubble(row);self.assertEqual(bubble.label.textFormat(),Qt.PlainText);self.assertIn('<img',bubble.label.text());bubble.deleteLater()

class PetAIIntegrationTests(unittest.TestCase):
    def setUp(self):
        from engine import legacy_runtime as legacy
        from engine.core import LocalStore
        from engine.service_store import ServiceStore
        from engine.ai_companion import AICompanion
        self.temp=tempfile.TemporaryDirectory(dir=SCRATCH);folder=Path(self.temp.name).resolve();dst=folder/'jett';dst.mkdir()
        for name in ('pet.json','spritesheet.webp'):shutil.copy2(ROOT/'pets/jett'/name,dst/name)
        legacy.PETS_ROOT=folder;cfg=legacy.PetConfig.load('jett');store=LocalStore(dst/'.companion/state.json')
        store.set_preferences({'agent_links':False,'frequency':'关闭','active_surprises':False})
        ServiceStore(dst/'.companion/services.sqlite3').set_settings({'network':False,'auto_refresh':False})
        self.pet=AICompanion(cfg,{'default':legacy.SpriteSheet(cfg.sprite_path,cfg.frame_w,cfg.frame_h)},ROOT/'pets/jett',store)
        self.pet.skill_prefs.value.update(auto='关闭',combos=False,global_keys=False);self.pet.apply_skill_preferences()
        ai=ConversationManager(ChatStore(dst/'.companion/ai/chat.sqlite3'),MemorySecrets(),self.pet)
        self.pet.ai=ai;self.pet.show();self.pet.open_chat();app.processEvents()
    def tearDown(self):
        p=self.pet
        p._hide_panels();p.shutdown_ai();p.shutdown_skills();p.services.shutdown();p.close()
        p.deleteLater();app.processEvents();self.temp.cleanup()
    def test_chat_text_QECXAD_cannot_trigger_skills_or_direction(self):
        p=self.pet;field=p._chat_panel.input;before=dict(p.director.last_skill)
        QTest.keyClicks(field,'QECXAD qecxad')
        self.assertIn('qecxad',field.toPlainText());self.assertEqual(p.director.last_skill,before);self.assertFalse(p._direction_order)
    def test_global_hotkeys_suspended_in_chat_and_restored_on_pet_focus(self):
        p=self.pet
        with patch.object(p._hotkeys,'unregister') as unregister,patch.object(p._hotkeys,'configure') as configure:
            p._ai_focus_changed(None,p._chat_panel.input);unregister.assert_called()
            self.assertTrue(p._ai_focus_guard)
            p._ai_focus_changed(p._chat_panel.input,p);configure.assert_called_once()
    def test_dialog_unhandled_custom_skill_key_cannot_bubble_to_pet(self):
        p=self.pet;p.skill_prefs.value['keys']['Q']='F8';before=dict(p.director.last_skill)
        QTest.keyClick(p._chat_panel,Qt.Key_F8);self.assertEqual(p.director.last_skill,before)
    def test_chat_open_and_hidden_does_not_stop_Q_E_physics(self):
        p=self.pet;area=p.screen().availableGeometry();floor=area.bottom()-p.height()+1
        p.move(300,floor);p.body.reset(300,floor)
        self.assertEqual(p.request_skill('Q'),'started');self.assertEqual(p.request_skill('E'),'started')
        QTest.qWait(200);self.assertLess(p.y(),floor);self.assertNotEqual(p.x(),300)
        p._chat_panel.hide();self.assertTrue(p._visual_timer.isActive());self.assertTrue(p.isVisible())
    def test_profile_window_save_reload_test_generation_and_no_key_plaintext(self):
        p=self.pet;p.open_ai_settings();dialog=p._ai_settings
        dialog.kind.setCurrentIndex(dialog.kind.findData('compatible'));dialog.name.setText('Fixture');dialog.base.setText(URL+'/compatible');dialog.model.setEditText('fixture-chat');dialog.key.setText('test-only-profile-key')
        dialog.save();profile=p.ai.selected_profile();self.assertEqual(profile.model,'fixture-chat');self.assertEqual(p.ai.secrets.get(profile.id),'test-only-profile-key')
        self.assertEqual(dialog.key.text(),'');dialog.probe();wait_for(lambda:not dialog.jobs)
        self.assertIn('成功',dialog.status.text());self.assertFalse(p.ai.store.messages(p._chat_panel.cid))

from PySide6.QtGui import QTextDocument
if __name__=='__main__':
    try:unittest.main(verbosity=2)
    finally:SERVER.shutdown();SERVER.server_close()
