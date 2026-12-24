"""Final 3.1 additions: actual Qt clicks, simple setup and official Hy3 wire mock."""
import json,unittest
from dataclasses import replace
from unittest.mock import patch
import test_ai as fixture
from PySide6.QtCore import Qt,QPoint,QEvent
from PySide6.QtWidgets import QApplication,QPushButton
from PySide6.QtTest import QTest
from engine.ai_config import ModelProfile,BASES
from engine.ai_providers import adapter

class Hy3Tests(unittest.TestCase):
    setUp=fixture.ChatTests.setUp;tearDown=fixture.ChatTests.tearDown
    def test_official_preset_key_requirement_and_conservative_parameters(self):
        p=ModelProfile.create('hunyuan');self.assertEqual(p.base_url,'https://tokenhub.tencentmaas.com/v1')
        self.assertEqual(p.model,'hy3');self.assertTrue(p.requires_key)
        payload=adapter(p).payload([{'role':'user','content':'你好'}])
        self.assertEqual(payload['reasoning_effort'],'none');self.assertTrue(payload['stream'])
        self.assertIn('max_tokens',payload);self.assertNotIn('store',payload);self.assertNotIn('stream_options',payload)
    def test_hy3_sse_multiturn_and_model_switch_to_local(self):
        p=replace(ModelProfile.create('hunyuan'),base_url=fixture.URL+'/hunyuan/v1')
        self.manager.save_profile(p,'synthetic-hy3-key');self.manager.select_profile(p.id)
        for question in ('你好','继续解释'):
            self.manager.send(self.cid,question);fixture.wait_for(lambda:not self.manager.active)
            self.assertEqual(self.store.messages(self.cid)[-1]['status'],'complete')
        last=fixture.Handler.records[-1];self.assertEqual(last[1],'/hunyuan/v1/chat/completions')
        self.assertEqual([m['role'] for m in last[2]['messages']],['system','user','assistant','user'])
        self.assertEqual(last[2]['model'],'hy3');self.assertEqual(last[2]['reasoning_effort'],'none')
        local=replace(ModelProfile.create('ollama'),base_url=fixture.URL+'/local',model='fixture-local')
        self.manager.save_profile(local);self.manager.select_profile(local.id);self.manager.send(self.cid,'本地继续')
        fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(fixture.Handler.records[-1][1],'/local/api/chat');self.assertEqual(self.store.messages(self.cid)[-1]['model'],'fixture-local')
    def test_hy3_models_and_probe_use_selected_profile_only(self):
        p=replace(ModelProfile.create('hunyuan'),base_url=fixture.URL+'/hunyuan/v1')
        done=[];models=[];request=self.manager.probe(p,'synthetic-key',True)
        request.models_ready.connect(models.append);request.done.connect(lambda *a:done.append(a));fixture.wait_for(lambda:bool(done))
        self.assertEqual(done[0][0],'complete');self.assertIn('fixture-chat',models[0])
        done=[];request=self.manager.probe(p,'synthetic-key',False);request.done.connect(lambda *a:done.append(a));fixture.wait_for(lambda:bool(done))
        self.assertEqual(done[0][0],'complete');self.assertFalse(self.store.messages(self.cid))
        self.assertEqual(fixture.Handler.records[-1][2]['max_tokens'],16)
    def test_missing_hy3_key_does_not_dispatch_or_add_messages(self):
        p=replace(ModelProfile.create('hunyuan'),base_url=fixture.URL+'/hunyuan/v1');self.manager.save_profile(p);self.manager.select_profile(p.id)
        before=len(fixture.Handler.records)
        with self.assertRaises(ValueError):self.manager.send(self.cid,'不要发送')
        self.assertEqual(len(fixture.Handler.records),before);self.assertFalse(self.store.messages(self.cid))

class FinalPetTests(unittest.TestCase):
    setUp=fixture.PetAIIntegrationTests.setUp;tearDown=fixture.PetAIIntegrationTests.tearDown
    def test_double_click_toggles_caption_and_retains_draft(self):
        p=self.pet;panel=p._chat_panel;cid=panel.cid;panel.setPlainText('保留的旁白草稿')
        with patch.object(p,'play') as play:
            for expected in (False,True,False,True):
                p.activateWindow();p.setFocus();QApplication.processEvents()
                QTest.mouseDClick(p,Qt.LeftButton,pos=QPoint(90,125))
                QTest.mouseRelease(p,Qt.LeftButton,pos=QPoint(90,125));QTest.qWait(20)
                self.assertEqual(panel.isVisible(),expected)
            play.assert_not_called()
        self.assertEqual(panel.cid,cid);self.assertEqual(panel.toPlainText(),'保留的旁白草稿')
        self.assertTrue(panel.hasFocus());self.assertFalse(p._click_timer.isActive())
    def test_double_click_cancels_pending_single_and_focuses_chat(self):
        p=self.pet;p._chat_panel.hide();p.activateWindow();p.setFocus();QApplication.processEvents()
        with patch.object(p,'play') as play:
            QTest.mouseClick(p,Qt.LeftButton,pos=QPoint(90,125))
            self.assertTrue(p._click_timer.isActive())
            QTest.mouseDClick(p,Qt.LeftButton,pos=QPoint(90,125));QTest.mouseRelease(p,Qt.LeftButton,pos=QPoint(90,125))
            QTest.qWait(QApplication.doubleClickInterval()+40)
            self.assertFalse(p._click_timer.isActive());self.assertIsNone(p._click_pending);play.assert_not_called()
        self.assertTrue(p._chat_panel.isVisible());self.assertTrue(p._chat_panel.input.hasFocus())
    def test_single_click_preserves_one_original_interaction(self):
        p=self.pet;p._chat_panel.hide()
        with patch.object(p,'play',return_value=True) as play:
            QTest.mouseClick(p,Qt.LeftButton,pos=QPoint(90,125));QTest.qWait(QApplication.doubleClickInterval()+40)
            self.assertEqual(play.call_count,1)
        self.assertFalse(p._chat_panel.isVisible())
    def test_reopen_keeps_conversation_and_draft(self):
        p=self.pet;panel=p._chat_panel;cid=panel.cid;panel.input.setPlainText('保留的中文 draft')
        panel.close();p.activateWindow();p.setFocus();QApplication.processEvents()
        QTest.mouseClick(p,Qt.LeftButton,pos=QPoint(90,125));QTest.mouseDClick(p,Qt.LeftButton,pos=QPoint(90,125));QTest.mouseRelease(p,Qt.LeftButton,pos=QPoint(90,125));QTest.qWait(30)
        self.assertIs(panel,p._chat_panel);self.assertEqual(panel.cid,cid);self.assertEqual(panel.input.toPlainText(),'保留的中文 draft')
        self.assertTrue(panel.input.hasFocus())
    def test_drag_does_not_open_chat_or_get_cancelled(self):
        p=self.pet;p._chat_panel.hide();p._start_drag(100)
        before=(p.body.x,p.body.y,p.body.held)
        QTest.mouseDClick(p,Qt.LeftButton,pos=QPoint(90,125));self.assertFalse(p._chat_panel.isVisible())
        self.assertEqual((p.body.x,p.body.y,p.body.held),before)
    def test_settings_entry_and_fixed_double_click_label(self):
        p=self.pet;p.open_settings();panel=p._settings
        self.assertNotIn('double_click',panel.controls)
        button=next(b for b in panel.findChildren(QPushButton) if b.text()=='AI 模型配置')
        button.click();self.assertTrue(p._ai_settings.isVisible())
    def test_hy3_setup_is_three_fields_with_advanced_collapsed(self):
        p=self.pet;p.open_ai_settings();d=p._ai_settings
        self.assertEqual(d.kind.currentData(),'hunyuan');self.assertEqual(d.model.currentText(),'hy3')
        self.assertEqual(d.base.text(),BASES['hunyuan']);self.assertFalse(d.advanced.isVisible())
        d.save();self.assertIsNone(p.ai.selected_profile());self.assertIn('API Key',d.status.text())
        d.key.setText('synthetic-only-key');d.save();profile=p.ai.selected_profile()
        self.assertEqual(profile.model,'hy3');self.assertEqual(p.ai.secrets.get(profile.id),'synthetic-only-key');self.assertEqual(d.key.text(),'')
        self.assertNotIn('synthetic-only-key',p.ai.store.path.read_bytes().decode('latin1'))
    def test_custom_address_is_explicit_and_local_has_preset(self):
        p=self.pet;p.open_ai_settings();d=p._ai_settings
        d.kind.setCurrentIndex(d.kind.findData('compatible'));self.assertTrue(d.advanced.isVisible());self.assertEqual(d.base.text(),'')
        d.kind.setCurrentIndex(d.kind.findData('ollama'));self.assertEqual(d.base.text(),'http://127.0.0.1:11434');self.assertFalse(d.advanced.isVisible())
    def test_existing_key_can_be_deleted_while_profile_and_chat_remain(self):
        p=self.pet;p.open_ai_settings();d=p._ai_settings;d.key.setText('synthetic-delete-test');d.save();ident=p.ai.selected_profile().id
        d.delete_key.setChecked(True);d.save()
        self.assertIsNotNone(p.ai.store.profile(ident));self.assertEqual(p.ai.secrets.get(ident),'');self.assertIn('已删除',d.status.text())
        self.assertTrue(p.ai.store.exists(p._chat_panel.cid))
    def test_missing_configuration_stays_in_single_surface_and_retains_draft(self):
        p=self.pet;panel=p._chat_panel;panel.input.setPlainText('尚未发送的问题')
        panel.submit()
        self.assertIsNone(p._ai_settings);self.assertIn('AI 模型配置',panel.toPlainText())
        self.assertFalse(p.ai.store.messages(panel.cid));panel.close();p.open_chat()
        self.assertEqual(panel.toPlainText(),'尚未发送的问题')
    def test_hy3_save_switch_and_mock_test_in_ui(self):
        p=self.pet;p.open_ai_settings();d=p._ai_settings
        d.base.setText(fixture.URL+'/hunyuan/v1');d.key.setText('synthetic-key');d.save();hy=p.ai.selected_profile()
        d.probe();fixture.wait_for(lambda:not d.jobs);self.assertIn('成功',d.status.text())
        d.kind.setCurrentIndex(d.kind.findData('ollama'));d.new();d.base.setText(fixture.URL+'/local');d.model.setEditText('fixture-local');d.save()
        local=p.ai.selected_profile();self.assertNotEqual(local.id,hy.id)
        p.ai.select_profile(hy.id);self.assertEqual(p.ai.selected_profile().id,hy.id)
        p.ai.select_profile(local.id);self.assertEqual(p.ai.selected_profile().id,local.id)

if __name__=='__main__':
    try:unittest.main(verbosity=2)
    finally:fixture.SERVER.shutdown();fixture.SERVER.server_close()
