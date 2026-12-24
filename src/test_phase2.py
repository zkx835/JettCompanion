"""Local deterministic tests; fake network responses exist only in test fixtures."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import json,sys,time,tempfile,shutil,unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
from PySide6.QtWidgets import QApplication,QDialog
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from engine.service_store import ServiceStore,CHINA
from engine.net_service import PublicClient,NetworkError
from engine.radar_service import (SOURCES,make_item,parse_rss,parse_campus,parse_cuhk,
                                 explicit_deadline,canonical_url,iso_date,RadarService,is_expired,parse_events)
from engine.weather_service import WeatherService,parse_weather,weather_key
from engine.study_service import FocusTimer,LearningService

ROOT=Path(__file__).resolve().parent
SCRATCH=ROOT.parents[1]/'work/phase2/tests'
app=QApplication.instance() or QApplication([])
from engine.companion import configure_fonts
configure_fonts()

WEATHER_FIXTURE={'current':{'time':'2026-10-15T10:00','temperature_2m':25.0,'apparent_temperature':27.0,'weather_code':61},
 'hourly':{'time':['2026-10-15T10:00','2026-10-15T11:00'],'precipitation_probability':[70,75]},
 'daily':{'time':['2026-10-15'],'weather_code':[61],'temperature_2m_max':[28.0],'temperature_2m_min':[23.0],'precipitation_probability_max':[75]},
 'timezone':'Asia/Shanghai','utc_offset_seconds':28800}

class FixtureClient:
    def __init__(self,payload=None,fail=False):self.payload=payload;self.fail=fail;self.calls=0
    def json(self,url):
        self.calls+=1
        if self.fail:raise NetworkError('TEST_ONLY simulated offline')
        return self.payload

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(dir=SCRATCH)
        self.directory=Path(self.temporary.name).resolve();assert self.directory.is_relative_to(SCRATCH.resolve())
        self.path=self.directory/'services.sqlite3';self.store=ServiceStore(self.path)
    def tearDown(self):self.temporary.cleanup()

    def test_offline_error_preserves_cache_and_timestamp(self):
        self.store.cache_success('item',{'verified':'TEST_ONLY'},100)
        self.store.cache_failure('item','offline',200)
        loaded=ServiceStore(self.path).cache('item')
        self.assertEqual(loaded['payload'],{'verified':'TEST_ONLY'});self.assertEqual(loaded['fetched'],100);self.assertEqual(loaded['attempted'],200)

    def test_task_survives_restart_and_notifies_once(self):
        item_id=self.store.save_task('TEST_ONLY task',due=100)
        reopened=ServiceStore(self.path);reopened.check_tasks(120);reopened.check_tasks(180)
        self.assertEqual(len(reopened.pending_notifications(180)),1)
        notification=reopened.pending_notifications(180)[0];reopened.delivered(notification['id'],180)
        reopened.check_tasks(200);self.assertFalse(reopened.pending_notifications(200))

    def test_recurring_task_catches_up_without_flood(self):
        self.store.save_task('TEST_ONLY weekly',due=100,repeat='weekly')
        self.store.check_tasks(100+604800*10+10)
        self.assertEqual(len(self.store.pending_notifications(100+604800*10+10)),1)
        self.assertGreater(self.store.tasks()[0]['due'],100+604800*10+10)

    def test_task_edit_and_delete_remove_pending_notices(self):
        item_id=self.store.save_task('TEST_ONLY edit',due=100);self.store.check_tasks(120)
        self.store.save_task('TEST_ONLY changed',due=300,item_id=item_id)
        self.assertFalse(self.store.pending_notifications(120))
        self.store.delete_task(item_id);self.assertFalse(self.store.tasks())

    def test_old_overdue_task_does_not_repeat_after_notice_cleanup(self):
        self.store.save_task('TEST_ONLY old task',due=100);self.store.check_tasks(200)
        key=self.store.pending_notifications(200)[0]['id'];self.store.delivered(key,200)
        self.store.enqueue('TEST_ONLY newer','test','test','radar',200+365*86400)
        self.store.delivered('TEST_ONLY newer',200+365*86400)
        self.store.check_tasks(300+365*86400)
        self.assertFalse(self.store.pending_notifications(300+365*86400))

    def test_radar_dedup_preserves_favorite_and_read(self):
        item=make_item(SOURCES[0],'TEST_ONLY title','https://openai.com/test-only/','fixture')
        self.store.ingest_radar([item],100);self.store.favorite_radar(item['id']);self.store.read_radar(item['id'],200)
        item['summary']='TEST_ONLY updated';self.store.ingest_radar([item],300)
        records=self.store.radar_items();self.assertEqual(len(records),1);self.assertTrue(records[0]['favorite']);self.assertEqual(records[0]['read_at'],200)

    def test_notes_shortcuts_and_export(self):
        self.store.save_note('TEST_ONLY note','private test text');self.assertEqual(len(self.store.notes('PRIVATE')),1)
        self.store.save_shortcut('TEST_ONLY','https://example.org/','web');self.assertEqual(len(self.store.shortcuts()),1)
        exported=self.directory/'backup.sqlite3';self.store.export(exported)
        reopened=ServiceStore(exported);self.assertEqual(reopened.notes()[0]['body'],'private test text')
        self.assertEqual(reopened.shortcuts()[0]['label'],'TEST_ONLY')

    def test_corrupt_database_is_preserved(self):
        path=self.directory/'broken.sqlite3';path.write_bytes(b'TEST_ONLY damaged database')
        recovered=ServiceStore(path);self.assertTrue(recovered.warning)
        self.assertEqual(next(self.directory.glob('broken.sqlite3.damaged-*')).read_bytes(),b'TEST_ONLY damaged database')

    def test_public_seed_never_imports_notes_or_overwrites_preferences(self):
        source=ServiceStore(self.directory/'source.sqlite3');source.save_note('TEST_ONLY private','not to import');source.set_setting('network',False)
        item=make_item(SOURCES[0],'TEST_ONLY seed','https://openai.com/test-only-seed');source.ingest_radar([item],100)
        source.cache_success('source:openai',[item],100)
        self.store.set_setting('network',True);self.store.seed_public_cache(source.path)
        self.assertFalse(self.store.notes());self.assertTrue(self.store.setting('network'));self.assertEqual(len(self.store.radar_items()),1)

    def test_learning_favorites_history_and_review(self):
        learning=LearningService(self.store);card=learning.draw('英语',now=100)
        learning.favorite(card['id']);reloaded=LearningService(ServiceStore(self.path))
        self.assertTrue(reloaded.list('英语',True));self.assertEqual(reloaded.draw('英语',review=True,now=200)['id'],card['id'])
        self.assertEqual(len(reloaded.history('英语')),2)

    def test_focus_pause_resume_and_restart_completion(self):
        timer=FocusTimer(self.store);timer.start(1,1,now=100);timer.pause_resume(120)
        self.assertEqual(timer.state['remaining'],40);timer.pause_resume(200)
        reopened=FocusTimer(ServiceStore(self.path));self.assertFalse(reopened.tick(239));self.assertTrue(reopened.tick(241));self.assertFalse(reopened.tick(300))
        self.assertEqual(reopened.state['phase'],'await_rest');self.assertEqual(self.store.focus_stats()[0]['seconds'],60)
        self.assertEqual(len(self.store.pending_notifications(300)),1)

    def test_focus_rest_completion_does_not_auto_start_next_focus(self):
        timer=FocusTimer(self.store);timer.start(1,1,100);timer.tick(161);timer.start_rest(170);timer.tick(231)
        self.assertEqual(timer.state['phase'],'stopped');self.assertEqual(len(self.store.pending_notifications(231)),1)

    def test_manual_rest_sessions_remind_independently(self):
        timer=FocusTimer(self.store);timer.start_rest(100);timer.tick(500);timer.start_rest(600);timer.tick(1000)
        self.assertEqual(len(self.store.pending_notifications(1000)),2)
        timer.stop();self.assertEqual(len(self.store.pending_notifications(1000)),1)

    def test_weather_actual_fields_and_rate_limit(self):
        client=FixtureClient(WEATHER_FIXTURE);weather=WeatherService(self.store,client)
        first=weather.refresh(now=1000);self.assertFalse(first['cached']);self.assertEqual(first['payload']['current']['temperature_2m'],25)
        second=weather.refresh(force=True,now=1100);self.assertTrue(second['cached']);self.assertEqual(client.calls,1)

    def test_weather_failure_keeps_old_values_marked_error(self):
        client=FixtureClient(WEATHER_FIXTURE);weather=WeatherService(self.store,client);weather.refresh(now=1000)
        client.fail=True;result=weather.refresh(now=2000);self.assertEqual(result['fetched'],1000);self.assertIn('offline',result['error']);self.assertEqual(result['payload']['current']['temperature_2m'],25)

    def test_offline_does_not_call_client(self):
        self.store.set_setting('network',False);client=FixtureClient(WEATHER_FIXTURE)
        result=WeatherService(self.store,client).refresh(now=1000);self.assertEqual(client.calls,0);self.assertIn('关闭',result['error'])

    def test_location_requires_separate_consent(self):
        client=FixtureClient({'city':'TEST_ONLY','latitude':20,'longitude':110,'ip':'must-not-be-kept'})
        weather=WeatherService(self.store,client)
        with self.assertRaises(PermissionError):weather.locate_once(False)
        self.assertEqual(client.calls,0);city=weather.locate_once(True);self.assertNotIn('ip',city)

    def test_deadlines_only_favorite_with_evidence_and_dedup(self):
        now=datetime(2026,10,15,10,tzinfo=CHINA).timestamp()
        source=make_item(SOURCES[6],'TEST_ONLY programme','https://www.gs.cuhk.edu.hk/test-only',deadline='2026-10-16',evidence='TEST_ONLY official deadline fixture')
        self.store.ingest_radar([source],now);radar=RadarService(self.store,FixtureClient())
        radar.check_deadlines(now);self.assertFalse(self.store.pending_notifications(now));self.store.favorite_radar(source['id'])
        radar.check_deadlines(now);radar.check_deadlines(now);self.assertEqual(len(self.store.pending_notifications(now)),1)

    def test_radar_all_failed_preserves_items(self):
        item=make_item(SOURCES[0],'TEST_ONLY old','https://openai.com/test-only-old');self.store.ingest_radar([item],100)
        with patch('engine.radar_service.SOURCES',[SOURCES[0]]),patch('engine.radar_service.fetch_source',side_effect=NetworkError('TEST_ONLY offline')):
            result=RadarService(self.store,FixtureClient()).refresh(now=2000)
        self.assertEqual(result['failed'],1);self.assertEqual(self.store.radar_items()[0]['title'],'TEST_ONLY old');self.assertEqual(self.store.cache('radar-refresh')['fetched'],0)

    def test_no_sources_is_a_configuration_state_not_fake_failure(self):
        self.store.set_setting('enabled_sources',[])
        with patch('engine.radar_service.fetch_source') as fetch:
            result=RadarService(self.store,FixtureClient()).refresh(now=2000);fetch.assert_not_called()
        self.assertEqual(result['failed'],0);self.assertIn('未启用',result['message'])

class ParserTests(unittest.TestCase):
    def test_rss_unsafe_links_are_dropped(self):
        fixture=b'<rss><channel><item><title>TEST_ONLY valid</title><link>https://openai.com/test-only</link><pubDate>Wed, 14 Oct 2026 12:00:00 GMT</pubDate></item><item><title>bad</title><link>javascript:alert(1)</link></item></channel></rss>'
        items=parse_rss(SOURCES[0],fixture);self.assertEqual(len(items),1);self.assertEqual(items[0]['published'],'2026-10-14')

    def test_external_entities_rejected(self):
        with self.assertRaises(NetworkError):parse_rss(SOURCES[0],b'<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///private">]><rss/>')

    def test_dates_and_range(self):
        self.assertEqual(iso_date('3-4 Nov 2026'),'2026-11-03');self.assertIsNone(iso_date('Oct 2026 (TBC)'))
        self.assertEqual(iso_date('2026年10月15日'),'2026-10-15');self.assertIsNone(iso_date('2026年13月15日'))

    def test_only_explicit_cutoff_creates_deadline(self):
        self.assertIsNone(explicit_deadline('活动时间：2026年10月20日')[0]);self.assertEqual(explicit_deadline('报名截止时间：2026年10月20日')[0],'2026-10-20')

    def test_same_url_dedup_but_original_link_preserved(self):
        source=SOURCES[0];a=make_item(source,'TEST_ONLY','https://openai.com/path/?utm_source=test');b=make_item(source,'TEST_ONLY 2','https://openai.com/path/')
        self.assertEqual(a['id'],b['id']);self.assertEqual(a['url'],'https://openai.com/path/?utm_source=test')

    def test_campus_card_keeps_local_publication_date(self):
        doc='<a class="news-item" href="https://swift.szu.edu.cn/info/1051/999.htm"><div class="date">2026/10/15</div><div class="title text-hidden">TEST_ONLY lecture</div></a>'
        items=parse_campus(SOURCES[3],doc);self.assertEqual(items[0]['title'],'TEST_ONLY lecture');self.assertEqual(items[0]['published'],'2026-10-15');self.assertIsNone(items[0]['deadline'])

    def test_cuhk_rounds_keep_program_scope(self):
        doc='<div class="title-bg py-2">MSc in Financial Technology</div><div class="content-bg white"><p>1st round: 2 October 2026</p><p>2nd round: 6 November 2026</p></div>'
        items=parse_cuhk(SOURCES[6],doc,datetime(2026,10,15,tzinfo=CHINA).timestamp());self.assertEqual(items[0]['deadline'],'2026-11-06');self.assertEqual(items[0]['actionability'],'提前了解');self.assertIn('2nd round',items[0]['deadline_evidence'])

    def test_missing_weather_never_synthesized(self):
        with self.assertRaises(NetworkError):parse_weather({'current':{'time':'TEST_ONLY'}},{'name':'test','latitude':20,'longitude':110})

    def test_events_share_site_but_keep_separate_years(self):
        doc='<table><tr><td>3-4 Nov 2026</td><td>Fintech</td><td>TEST_ONLY 2026</td><td><a href="https://example.org/event/">site</a></td></tr><tr><td>3-4 Nov 2025</td><td>Fintech</td><td>TEST_ONLY 2025</td><td><a href="https://example.org/event/">site</a></td></tr></table>'
        items=parse_events(SOURCES[7],doc);self.assertEqual(items[0]['event_date'],'2026-11-03');self.assertNotEqual(items[0]['id'],items[1]['id'])

    def test_network_off_switch_checked_before_io(self):
        with patch('engine.net_service.subprocess.run') as execute:
            with self.assertRaises(NetworkError):PublicClient(enabled=lambda:False).get('https://example.org/')
            execute.assert_not_called()

class UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary=tempfile.TemporaryDirectory(dir=SCRATCH);cls.directory=Path(cls.temporary.name).resolve();assert cls.directory.is_relative_to(SCRATCH.resolve())
        shutil.copytree(ROOT/'pets/jett',cls.directory/'pets/jett')
        from engine import legacy_runtime as legacy
        from engine.core import LocalStore
        from engine.service_companion import ServiceCompanion
        legacy.PETS_ROOT=cls.directory/'pets';cfg=legacy.PetConfig.load('jett');state=LocalStore(cls.directory/'phase1.json');state.set_preferences({'agent_links':False,'frequency':'关闭'})
        services=ServiceStore(cls.directory/'pets/jett/.companion/services.sqlite3');services.set_settings({'network':False,'auto_refresh':False})
        cls.pet=ServiceCompanion(cfg,{'default':legacy.SpriteSheet(cfg.sprite_path,cfg.frame_w,cfg.frame_h)},ROOT/'pets/jett',state)
        cls.pet.show();cls.pet.open_service('服务设置');app.processEvents();cls.panel=cls.pet._service_panel
    @classmethod
    def tearDownClass(cls):
        cls.pet.services.shutdown();cls.pet.close();cls.pet.deleteLater();app.processEvents();cls.temporary.cleanup()

    def test_all_pages_open_and_collapse(self):
        from engine.service_ui import PAGES
        for page in PAGES:self.panel.navigate(page);app.processEvents();self.assertFalse(self.panel.grab().isNull())
        self.panel.fold();self.assertFalse(self.panel.stack.isVisible());self.panel.fold();self.assertTrue(self.panel.stack.isVisible())

    def test_async_job_does_not_block_qt_loop(self):
        started=time.perf_counter();observed=[]
        self.pet.services.changed.connect(lambda name,result:observed.append(name))
        self.pet.services.start_job('TEST_ONLY',lambda signals:(time.sleep(.15),{'ok':True})[1])
        self.assertLess(time.perf_counter()-started,.1)
        QTest.qWait(300);self.assertIn('TEST_ONLY',observed)

    def test_note_save_and_restore_draft(self):
        self.panel.note_title.setText('TEST_ONLY UI note');self.panel.note_body.setPlainText('TEST_ONLY body');self.panel.save_note()
        self.assertTrue(self.panel.store.notes('UI note'));self.panel.note_body.setPlainText('TEST_ONLY draft');self.panel.save_draft()
        self.assertEqual(self.panel.store.setting('note_draft')['body'],'TEST_ONLY draft')

    def test_dnd_keeps_notification_pending(self):
        services=self.pet.services;services.store.enqueue('TEST_ONLY notice','TEST_ONLY','task','task',100)
        self.pet.store.set_preferences({'dnd':True});services.deliver_notifications(200)
        self.assertTrue(services.store.pending_notifications(200));self.pet.store.set_preferences({'dnd':False})
        with patch.object(self.pet,'show_message') as show:services.deliver_notifications(300);show.assert_called_once()
        self.assertFalse(services.store.pending_notifications(300))

    def test_settings_failure_not_reported_as_saved(self):
        with patch.object(self.panel.store,'set_settings',side_effect=OSError('TEST_ONLY disk full')):self.panel.save_settings()
        self.assertIn('未能保存',self.panel.settings_status.text())

    def test_services_menu_keeps_first_phase_features(self):
        from engine.legacy_runtime import PetMenu
        seen=[]
        with patch.object(PetMenu,'exec',lambda menu,pos:seen.extend(action.text() for action in menu.actions())):self.pet._show_menu(QPoint(0,0))
        self.assertIn('机会雷达',seen);self.assertIn('神秘口袋 / 收藏 / 历史',seen);self.assertIn('角色动作与原有功能',seen)

if __name__=='__main__':
    SCRATCH.mkdir(parents=True,exist_ok=True)
    unittest.main(verbosity=2)
