"""Qt background jobs and one bounded scheduler for all second-stage services."""
import time
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from .service_store import ServiceStore, local_day
from .net_service import PublicClient
from .radar_service import RadarService
from .weather_service import WeatherService, weather_key
from .study_service import FocusTimer, LearningService

class JobSignals(QObject):
    result = Signal(str, object)
    failed = Signal(str, str)
    progress = Signal(str, str, str)

class Job(QRunnable):
    def __init__(self, name, operation):
        super().__init__()
        self.name, self.operation = name, operation
        self.signals = JobSignals()
    def run(self):
        try:
            result = self.operation(self.signals)
            self.signals.result.emit(self.name, result)
        except Exception as exc:
            self.signals.failed.emit(self.name, str(exc)[:600])

class ServiceController(QObject):
    changed = Signal(str, object)
    progress = Signal(str, str)
    def __init__(self, pet, store):
        super().__init__(pet)
        self.pet, self.store = pet, store
        self.prefs = store.settings()
        self._closing = False
        self.client = PublicClient(lambda: not self._closing and store.setting('network'))
        self.radar = RadarService(store, self.client)
        self.weather = WeatherService(store, self.client)
        self.focus = FocusTimer(store)
        self.learning = LearningService(store)
        self.jobs = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.last_notification = 0
        self.counter = 0
        self.focus_active = self.focus.state['phase']=='focus'
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        QTimer.singleShot(12000, self.scheduled_refresh)

    def reload_preferences(self):
        self.prefs = self.store.settings()
        self.changed.emit('settings', self.prefs)

    def start_job(self, name, operation):
        if name in self.jobs:
            self.progress.emit(name, '正在处理中，请稍候')
            return False
        job = Job(name, operation)
        job.signals.result.connect(self.finished)
        job.signals.failed.connect(self.failed)
        job.signals.progress.connect(self.job_progress)
        self.jobs[name] = job
        self.progress.emit(name, '正在后台获取，不影响角色互动…')
        self.pool.start(job)
        return True

    @Slot(str, object)
    def finished(self, name, result):
        self.jobs.pop(name, None)
        if self._closing:return
        self.changed.emit(name, result)
        if name=='weather' and result.get('key')!=weather_key(self.prefs['city']):
            QTimer.singleShot(0,lambda:self.refresh_weather(False))
        elif name=='weather' and result.get('payload') and not result.get('error'):
            self.pet.weather_feedback(result['payload'])
        if name=='radar' and not self.focus_active and not self.pet._dragging and not self.pet._motion and not self.pet._action:
            self.pet.play('phone', 2)

    @Slot(str, str)
    def failed(self, name, error):
        self.jobs.pop(name, None)
        if self._closing:return
        self.progress.emit(name, '失败：'+error)
        self.changed.emit(name, {'error':error})

    @Slot(str, str, str)
    def job_progress(self, name, source, message):
        self.progress.emit(name, source+' · '+message)

    def refresh_radar(self, force=True):
        return self.start_job('radar', lambda signals:self.radar.refresh(force, lambda source,message:signals.progress.emit('radar',source,message)))

    def refresh_weather(self, force=True):
        return self.start_job('weather', lambda signals:self.weather.refresh(force))

    def scheduled_refresh(self):
        if self._closing or not self.prefs['network'] or not self.prefs['auto_refresh']:
            return
        now = time.time()
        radar_cache = self.store.cache('radar-refresh')
        if (not radar_cache['fetched'] or local_day(radar_cache['fetched'])!=local_day(now)) and now-radar_cache['attempted']>=900:
            self.refresh_radar(False)
        weather_cache = self.store.cache(weather_key(self.prefs['city']))
        if now-weather_cache['attempted']>=1800:
            self.refresh_weather(False)

    def tick(self):
        try:
            self.counter += 1
            changed = self.focus.tick()
            state = self.focus.state
            self.focus_active = state['phase']=='focus'
            if changed:
                self.changed.emit('focus', state)
                if self.pet._action=='book':
                    self.pet._action = None
            if self.focus_active and self.counter % 3 == 0 and not self.pet._action and not self.pet._dragging and not self.pet._motion:
                self.pet.play('book', 30)
            if self.counter % 5 == 0:
                self.store.check_tasks()
            if self.counter % 30 == 0:
                self.radar.check_deadlines()
            if self.counter % 60 == 0:
                self.scheduled_refresh()
            if self.counter % 5 == 0:
                self.deliver_notifications()
        except Exception as exc:
            self.progress.emit('scheduler', '本地提醒检查失败：'+str(exc)[:160])

    def deliver_notifications(self, now=None):
        now = time.time() if now is None else now
        if not self.prefs['notifications'] or self.pet.store.prefs['dnd']:
            return
        if now-self.last_notification < 60:
            return
        switches = {'radar':'radar_alerts','weather':'weather_alerts','deadline':'deadline_alerts','task':'reminder_alerts','focus':'reminder_alerts'}
        notices = [notice for notice in self.store.pending_notifications(now) if self.prefs.get(switches.get(notice['kind'],''),True)]
        if self.focus_active or self.pet.store.prefs['study']:
            notices = [notice for notice in notices if notice['kind'] in ('task','focus')]
        if not notices:
            return
        first = notices[0]
        batch = [notice for notice in notices if notice['kind']=='task'][:3] if first['kind']=='task' else [first]
        body = '\n'.join(notice['body'] for notice in batch)
        if self.pet.isVisible():
            self.pet.show_message(first['title'], body)
        elif self.pet._tray is not None and self.pet._tray.isVisible():
            self.pet._tray.showMessage(first['title'], body, QSystemTrayIcon.Information, 6000)
        else:
            return
        if self.prefs['sound']:
            QApplication.beep()
        for notice in batch:
            self.store.delivered(notice['id'], now)
        self.last_notification = now

    def shutdown(self):
        self._closing = True
        self.timer.stop()
        # Requests already in flight have a hard timeout. Do not destroy Qt signal objects early.
        self.pool.waitForDone(14000)
