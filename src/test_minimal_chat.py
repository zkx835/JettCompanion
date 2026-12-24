"""Single-surface UI regression; isolated data and loopback-only model fixtures."""
import unittest
from unittest.mock import patch
from dataclasses import replace
from PySide6.QtCore import Qt, QMimeData
from PySide6.QtGui import QInputMethodEvent, QKeyEvent
from PySide6.QtWidgets import QWidget, QPlainTextEdit, QPushButton, QLabel, QMenuBar
from PySide6.QtTest import QTest
import test_ai as fixture
from engine.ai_minimal_ui import MinimalChat


class MinimalChatTests(unittest.TestCase):
    setUp = fixture.ChatTests.setUp
    tearDown = fixture.ChatTests.tearDown

    def panel(self):
        pet = QWidget();pet.resize(192,208);pet.move(40,100)
        panel = MinimalChat(pet,self.manager)
        self.windows.extend([pet,panel]);panel.show();panel.setFocus()
        fixture.app.processEvents()
        return panel

    def send(self,panel,text='你好'):
        panel._begin_input();panel.setPlainText(text)
        QTest.keyClick(panel,Qt.Key_Return)
        fixture.wait_for(lambda:panel.cid not in self.manager.active)

    def test_only_blank_frameless_editor_and_no_extra_controls(self):
        p=self.panel()
        self.assertIsInstance(p,QPlainTextEdit);self.assertIs(p.input,p)
        self.assertEqual(p.toPlainText(),'');self.assertEqual(p.placeholderText(),'')
        self.assertEqual(p.windowTitle(),'');self.assertTrue(p.windowFlags() & Qt.FramelessWindowHint)
        self.assertFalse(p.findChildren(QPushButton));self.assertFalse(p.findChildren(QLabel));self.assertFalse(p.findChildren(QMenuBar))
        self.assertEqual(p.contextMenuPolicy(),Qt.NoContextMenu)
        self.assertEqual(p.width(),200);self.assertLessEqual(p.height(),115)

    def test_enter_streams_reply_in_same_editor_without_transcript(self):
        self.manager.save_profile(replace(self.profile,model='slow'))
        p=self.panel();p.setPlainText('第一问');QTest.keyClick(p,Qt.Key_Return)
        self.assertEqual(p.toPlainText(),'');self.assertTrue(p.isReadOnly())
        fixture.wait_for(lambda:p.toPlainText()!='')
        self.assertNotIn('第一问',p.toPlainText());self.assertEqual(p.mode,'generating')
        fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(p.toPlainText(),'一二三四五六');self.assertFalse(p.isReadOnly())
        self.assertFalse(p.findChildren(QPlainTextEdit))

    def test_typing_after_reply_starts_clean_next_question_and_keeps_context(self):
        p=self.panel();self.send(p,'第一问')
        QTest.keyClicks(p,'second');self.assertEqual(p.toPlainText(),'second')
        QTest.keyClick(p,Qt.Key_Return);fixture.wait_for(lambda:not self.manager.active)
        payload=fixture.Handler.records[-1][2]
        self.assertEqual([m['role'] for m in payload['messages']],['system','user','assistant','user'])
        self.assertEqual(payload['messages'][-1]['content'],'second')
        self.assertEqual(len(self.store.messages(p.cid)),4)

    def test_shift_enter_multiline_and_blank_enter_does_not_send(self):
        p=self.panel();before=len(fixture.Handler.records);QTest.keyClick(p,Qt.Key_Return)
        QTest.keyClicks(p,'one');QTest.keyClick(p,Qt.Key_Return,Qt.ShiftModifier);QTest.keyClicks(p,'two')
        self.assertEqual(p.toPlainText(),'one\ntwo');self.assertEqual(len(fixture.Handler.records),before)

    def test_ime_composition_enter_never_dispatches_and_committed_text_can_send(self):
        p=self.panel()
        fixture.app.sendEvent(p,QInputMethodEvent('ni',[]));QTest.keyClick(p,Qt.Key_Return)
        self.assertFalse(self.manager.active);self.assertFalse(self.store.messages(p.cid))
        commit=QInputMethodEvent();commit.setCommitString('你好')
        fixture.app.sendEvent(p,commit);self.assertEqual(p.toPlainText(),'你好')
        QTest.keyClick(p,Qt.Key_Return);fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(self.store.messages(p.cid)[0]['content'],'你好')

    def test_ime_after_reply_replaces_answer(self):
        p=self.panel();self.send(p)
        fixture.app.sendEvent(p,QInputMethodEvent('xin',[]))
        commit=QInputMethodEvent();commit.setCommitString('新的问题')
        fixture.app.sendEvent(p,commit);self.assertEqual(p.toPlainText(),'新的问题')

    def test_copy_reply_then_paste_replaces_it_with_plain_text(self):
        p=self.panel();self.send(p);p.selectAll();QTest.keyClick(p,Qt.Key_C,Qt.ControlModifier)
        self.assertEqual(fixture.app.clipboard().text(),'你好，风来了。')
        mime=QMimeData();mime.setText('<script>alert(1)</script>');mime.setHtml('<b>ignored</b>')
        p.insertFromMimeData(mime)
        self.assertEqual(p.toPlainText(),'<script>alert(1)</script>');self.assertEqual(p.mode,'input')
        QTest.keyClick(p,Qt.Key_Z,Qt.ControlModifier)
        self.assertNotIn('你好，风来了。',p.toPlainText())

    def test_completed_reply_enter_does_not_resend_answer_and_undo_cannot_restore_it(self):
        p=self.panel();self.send(p);count=len(fixture.Handler.records)
        QTest.keyClick(p,Qt.Key_Return);QTest.keyClick(p,Qt.Key_Z,Qt.ControlModifier)
        self.assertEqual(p.toPlainText(),'你好，风来了。');self.assertEqual(len(fixture.Handler.records),count)
        QTest.keyClicks(p,'new');QTest.keyClick(p,Qt.Key_Z,Qt.ControlModifier)
        self.assertNotIn('你好，风来了。',p.toPlainText())

    def test_size_grows_but_has_strict_limits_and_screen_bounds(self):
        p=self.panel();initial=p.height();p.setPlainText('很长的回复 with words\n'*3000)
        self.assertGreater(p.height(),initial);self.assertLessEqual(p.width(),360);self.assertLessEqual(p.height(),220)
        area=p.screen().availableGeometry();self.assertTrue(area.contains(p.geometry()))
        self.assertGreater(p.verticalScrollBar().maximum(),0)
        p.clear();self.assertEqual(p.width(),200);self.assertLessEqual(p.height(),115)

    def test_escape_closes_and_cancels_preserving_partial_in_history(self):
        self.manager.save_profile(replace(self.profile,model='slow'))
        p=self.panel();p.setPlainText('慢回复');QTest.keyClick(p,Qt.Key_Return)
        fixture.wait_for(lambda:bool(p.toPlainText()));partial=p.toPlainText()
        QTest.keyClick(p,Qt.Key_Escape);self.assertFalse(p.isVisible());self.assertFalse(self.manager.active)
        row=self.store.messages(p.cid)[-1];self.assertEqual(row['status'],'stopped');self.assertTrue(row['content'].startswith(partial))
        p.show();self.assertEqual(p.toPlainText(),'');self.assertEqual(p.mode,'input')

    def test_reopen_empty_after_answer_history_and_unsent_draft_survive(self):
        p=self.panel();self.send(p);cid=p.cid;p.close();p.show()
        self.assertEqual(p.toPlainText(),'');self.assertEqual(p.cid,cid);self.assertEqual(len(self.store.messages(cid)),2)
        p.setPlainText('未发草稿');p.close();p.show();self.assertEqual(p.toPlainText(),'未发草稿')
        other=MinimalChat(p.pet,self.manager);self.windows.append(other)
        self.assertEqual(other.cid,cid);self.assertEqual(other.toPlainText(),'')

    def test_generation_keys_and_autorepeat_do_not_create_duplicate_requests(self):
        self.manager.save_profile(replace(self.profile,model='slow'))
        p=self.panel();p.setPlainText('一个请求')
        repeat=QKeyEvent(QKeyEvent.KeyPress,Qt.Key_Return,Qt.NoModifier,'\r',True,2)
        fixture.app.sendEvent(p,repeat);self.assertFalse(self.manager.active)
        before=len(fixture.Handler.records);QTest.keyClick(p,Qt.Key_Return)
        QTest.keyClicks(p,'qecxad');QTest.keyClick(p,Qt.Key_Return)
        fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(len(fixture.Handler.records),before+1);self.assertEqual(len(self.store.messages(p.cid)),2)

    def test_failure_is_inline_and_new_typing_clears_error(self):
        self.manager.save_profile(replace(self.profile,model='error401'))
        p=self.panel();self.send(p);self.assertIn('401',p.toPlainText());self.assertEqual(p.mode,'reply')
        QTest.keyClicks(p,'retry');self.assertEqual(p.toPlainText(),'retry')
        self.assertNotIn('DO_NOT_LEAK',p.toPlainText())

    def test_no_profile_uses_same_box_no_settings_popup_or_fake_messages(self):
        self.manager.delete_profile(self.profile.id);p=self.panel();p.setPlainText('未发送')
        p.submit();self.assertIn('AI 模型配置',p.toPlainText());self.assertFalse(self.store.messages(p.cid))
        p.close();p.show();self.assertEqual(p.toPlainText(),'未发送')

    def test_credential_failure_is_sanitized_inline_and_preserves_unsent_question(self):
        p=self.panel();p.setPlainText('原问题')
        with patch.object(self.secrets,'get',side_effect=OSError('private-path-do-not-show')):
            p.submit()
        self.assertIn('安全凭据',p.toPlainText());self.assertNotIn('private-path',p.toPlainText())
        self.assertFalse(self.store.messages(p.cid));p.close();p.show()
        self.assertEqual(p.toPlainText(),'原问题')

    def test_switch_model_preserves_inflight_owner_and_next_request_uses_new_profile(self):
        self.manager.save_profile(replace(self.profile,model='slow'));p=self.panel()
        p.setPlainText('第一轮');QTest.keyClick(p,Qt.Key_Return)
        local=replace(fixture.ModelProfile.create('ollama'),base_url=fixture.URL+'/local',model='fixture-local')
        self.manager.save_profile(local);self.manager.select_profile(local.id)
        fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(p.toPlainText(),'一二三四五六');self.send(p,'第二轮')
        rows=self.store.messages(p.cid);self.assertEqual(rows[-3]['model'],'slow');self.assertEqual(rows[-1]['model'],'fixture-local')

    def test_other_conversation_events_do_not_replace_draft(self):
        p=self.panel();p.setPlainText('不受干扰');other=self.store.create()
        self.manager.send(other,'别的会话');fixture.wait_for(lambda:not self.manager.active)
        self.assertEqual(p.toPlainText(),'不受干扰');self.assertFalse(self.store.messages(p.cid))

    def test_caption_above_right_follows_pet_and_grows_upwards(self):
        p=self.panel();pet=p.pet;pet.show();pet.move(200,350);fixture.app.processEvents()
        self.assertEqual(p.x(),pet.x()+round(pet.width()*.68))
        self.assertEqual(p.y()+p.height(),pet.y()+round(pet.height()*.14))
        pet.move(230,380);fixture.app.processEvents()
        self.assertEqual(p.x(),pet.x()+round(pet.width()*.68))
        self.assertEqual(p.y()+p.height(),pet.y()+round(pet.height()*.14))
        p.setPlainText('多行旁白\n'*10)
        self.assertEqual(p.y()+p.height(),pet.y()+round(pet.height()*.14))

    def test_caption_screen_edges_flip_and_clamp(self):
        p=self.panel();pet=p.pet;pet.show();area=pet.screen().availableGeometry()
        pet.move(area.right()-pet.width()+1,area.top());fixture.app.processEvents()
        self.assertTrue(area.contains(p.geometry()));self.assertGreater(p.x()+p.width(),pet.x())
        pet.move(area.left(),area.bottom()-pet.height()+1);fixture.app.processEvents()
        p.setPlainText('large caption\n'*100)
        self.assertTrue(area.contains(p.geometry()))

    def test_toggle_retains_completed_reply_and_rounded_minimal_style(self):
        p=self.panel();self.send(p);cid=p.cid;reply=p.toPlainText()
        p.hide_for_toggle();self.assertFalse(p.isVisible());p.show()
        self.assertEqual(p.toPlainText(),reply);self.assertEqual(p.cid,cid)
        self.assertIs(p.input,p);self.assertFalse(p._skin.focusPolicy())
        self.assertFalse(p.mask().contains(p.rect().topLeft()))
        self.assertTrue(p.mask().contains(p.rect().center()))

    def test_close_accepts_event_without_deleting_reusable_editor(self):
        p=self.panel();p.setPlainText('保留草稿')
        self.assertTrue(p.close());self.assertFalse(p.isVisible())
        p.show();self.assertTrue(p.isVisible());self.assertEqual(p.toPlainText(),'保留草稿')

    def test_bubble_transparent_exterior_opaque_body_and_text_above_tail(self):
        from PySide6.QtCore import QPoint
        from engine.chat_bubble import TAIL
        p=self.panel();image=p.grab().toImage();ratio=image.devicePixelRatio()
        self.assertEqual(image.pixelColor(0,0).alpha(),0)
        self.assertGreater(image.pixelColor(int(p.width()*.5*ratio),int(p.height()*.35*ratio)).alpha(),240)
        self.assertLess(p.viewport().geometry().bottom(),p.height()-TAIL)
        self.assertGreaterEqual(p.viewport().height(),p.fontMetrics().lineSpacing())
        self.assertFalse(p.mask().contains(QPoint(0,p.height()-1)))

    def test_tail_moves_towards_head_when_bubble_is_clamped_at_screen_edge(self):
        from PySide6.QtCore import QPoint
        p=self.panel();pet=p.pet;pet.show();area=pet.screen().availableGeometry()
        def tip():
            xs=[x for x in range(p.width()) if p.mask().contains(QPoint(x,p.height()-6))]
            self.assertTrue(xs);return sum(xs)/len(xs)
        pet.move(area.left()+100,area.top()+300);fixture.app.processEvents();left_tip=tip()
        pet.move(area.right()-pet.width()+1,area.top()+300);fixture.app.processEvents();right_tip=tip()
        self.assertGreater(right_tip,left_tip+p.width()*.2)
        self.assertTrue(area.contains(p.geometry()))

    def test_wrapped_reply_stays_inside_curved_body_instead_of_clipping_corners(self):
        from PySide6.QtCore import QPointF
        p=self.panel();p.setPlainText('长回复不能被对话泡边缘裁切。\n'*300)
        rect=p.viewport().geometry()
        for point in (rect.topLeft(),rect.topRight(),rect.bottomLeft(),rect.bottomRight()):
            self.assertTrue(p._bubble_path.contains(QPointF(point)))
        self.assertGreater(p.verticalScrollBar().maximum(),0)
        self.assertFalse(p.verticalScrollBar().isVisible())
        QTest.keyClick(p,Qt.Key_PageDown)
        self.assertGreater(p.verticalScrollBar().value(),0)

    def test_toggle_during_stream_resumes_same_reply_without_cancel_or_extra_request(self):
        self.manager.save_profile(replace(self.profile,model='slow'))
        p=self.panel();p.setPlainText('暂时隐藏');QTest.keyClick(p,Qt.Key_Return)
        fixture.wait_for(lambda:bool(p.toPlainText()));before=len(fixture.Handler.records)
        p.hide_for_toggle();self.assertTrue(self.manager.active)
        fixture.wait_for(lambda:not self.manager.active);p.show()
        self.assertEqual(p.toPlainText(),'一二三四五六');self.assertEqual(len(fixture.Handler.records),before)
        self.assertEqual(self.store.messages(p.cid)[-1]['status'],'complete')


if __name__=='__main__':
    try:unittest.main(verbosity=2)
    finally:fixture.SERVER.shutdown();fixture.SERVER.server_close()
