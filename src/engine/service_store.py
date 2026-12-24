"""Second-stage local persistence. Phase-one JSON and artwork are never migrated."""
from __future__ import annotations
import contextlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

CHINA = timezone(timedelta(hours=8))
DEFAULTS = {
    'network': True, 'auto_refresh': True, 'notifications': True, 'radar_alerts': True,
    'weather_alerts': True, 'deadline_alerts': True, 'reminder_alerts': True,
    'sound': False, 'language': 'zh', 'city': {'name': '深圳', 'latitude': 22.5431, 'longitude': 114.0579},
    'panel_position': None, 'location_consent': False, 'enabled_sources': None,
    'weather_motion': True, 'daily_english': True, 'daily_knowledge': False,
}

def local_day(timestamp=None):
    return datetime.fromtimestamp(time.time() if timestamp is None else timestamp, CHINA).date().isoformat()

def stamp(timestamp):
    return datetime.fromtimestamp(timestamp, CHINA).strftime('%Y-%m-%d %H:%M') if timestamp else '尚未更新'

class ServiceStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.warning = None
        try:
            self._initialize()
        except sqlite3.DatabaseError:
            backup = self.path.with_name(self.path.name + '.damaged-' + str(time.time_ns()))
            backup.write_bytes(self.path.read_bytes())
            self.path.replace(self.path.with_name(self.path.name + '.recovery-original-' + str(time.time_ns())))
            for suffix in ('-wal', '-shm'):
                extra = Path(str(self.path) + suffix)
                if extra.exists():
                    extra.replace(extra.with_name(extra.name + '.recovery-' + str(time.time_ns())))
            self.warning = '信息服务数据库异常，原文件已保全，已启用新的数据库。'
            self._initialize()

    @contextlib.contextmanager
    def connect(self):
        with self.lock:
            connection = sqlite3.connect(str(self.path), timeout=8)
            connection.row_factory = sqlite3.Row
            try:
                yield connection
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.close()

    def _initialize(self):
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA foreign_keys=ON')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > 1:
                raise RuntimeError('数据库来自较新版本，拒绝覆盖；请升级程序。')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY,payload TEXT,fetched REAL DEFAULT 0,attempted REAL DEFAULT 0,error TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS radar(id TEXT PRIMARY KEY,payload TEXT NOT NULL,first_seen REAL,last_seen REAL,favorite INTEGER DEFAULT 0,read_at REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS radar_history(sequence INTEGER PRIMARY KEY,item_id TEXT,payload TEXT,viewed REAL);
                CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,title TEXT NOT NULL,note TEXT DEFAULT '',due REAL,repeat TEXT DEFAULT 'none',completed INTEGER DEFAULT 0,created REAL,updated REAL);
                CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY,title TEXT NOT NULL,body TEXT NOT NULL,created REAL,updated REAL);
                CREATE TABLE IF NOT EXISTS shortcuts(id INTEGER PRIMARY KEY,label TEXT NOT NULL,target TEXT NOT NULL,kind TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY,title TEXT,body TEXT,kind TEXT,created REAL,delivered REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS learning(id TEXT PRIMARY KEY,payload TEXT NOT NULL,favorite INTEGER DEFAULT 0,last_seen REAL DEFAULT 0,reviewed REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS learning_history(sequence INTEGER PRIMARY KEY,item_id TEXT,seen REAL);
                CREATE TABLE IF NOT EXISTS focus_stats(id INTEGER PRIMARY KEY,day TEXT,seconds INTEGER,finished REAL);
            ''')
            db.execute('PRAGMA user_version=1')

    def setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        if not row:
            return DEFAULTS.get(key, default)
        try:
            return json.loads(row['value'])
        except ValueError:
            return DEFAULTS.get(key, default)

    def settings(self):
        return {key: self.setting(key) for key in DEFAULTS}

    def set_setting(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                       (key, json.dumps(value, ensure_ascii=False, allow_nan=False)))

    def set_settings(self, changes):
        with self.connect() as db:
            for key, value in changes.items():
                db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                           (key, json.dumps(value, ensure_ascii=False, allow_nan=False)))

    def cache(self, key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM cache WHERE key=?', (key,)).fetchone()
        if not row:
            return {'payload': None, 'fetched': 0, 'attempted': 0, 'error': ''}
        result = dict(row)
        result['payload'] = json.loads(result['payload']) if result['payload'] else None
        return result

    def cache_success(self, key, payload, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            db.execute('INSERT INTO cache VALUES(?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload,fetched=excluded.fetched,attempted=excluded.attempted,error=excluded.error',
                       (key, json.dumps(payload, ensure_ascii=False, allow_nan=False), now, now, ''))

    def cache_failure(self, key, error, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            db.execute('INSERT INTO cache(key,attempted,error) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET attempted=excluded.attempted,error=excluded.error',
                       (key, now, str(error)[:500]))

    def ingest_radar(self, items, now=None):
        now = time.time() if now is None else now
        new = []
        with self.connect() as db:
            for item in items:
                previous = db.execute('SELECT id FROM radar WHERE id=?', (item['id'],)).fetchone()
                if not previous:
                    new.append(item)
                db.execute('INSERT INTO radar(id,payload,first_seen,last_seen) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,last_seen=excluded.last_seen',
                           (item['id'], json.dumps(item, ensure_ascii=False), now, now))
            # Favorites are retained independently of the bounded ordinary archive.
            db.execute('DELETE FROM radar WHERE favorite=0 AND id NOT IN (SELECT id FROM radar ORDER BY last_seen DESC LIMIT 1200)')
        return new

    def radar_items(self):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM radar ORDER BY last_seen DESC').fetchall()
        return [{**json.loads(row['payload']), 'favorite': bool(row['favorite']), 'read_at': row['read_at'],
                 'first_seen': row['first_seen'], 'last_seen': row['last_seen']} for row in rows]

    def read_radar(self, item_id, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            row = db.execute('SELECT * FROM radar WHERE id=?', (item_id,)).fetchone()
            if not row:
                return
            db.execute('UPDATE radar SET read_at=? WHERE id=?', (now, item_id))
            if now - row['read_at'] > 600:
                db.execute('INSERT INTO radar_history(item_id,payload,viewed) VALUES(?,?,?)', (item_id, row['payload'], now))
                db.execute('DELETE FROM radar_history WHERE sequence NOT IN (SELECT sequence FROM radar_history ORDER BY sequence DESC LIMIT 500)')

    def radar_history(self):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM radar_history ORDER BY sequence DESC LIMIT 500').fetchall()
        return [{**json.loads(row['payload']), 'viewed': row['viewed']} for row in rows]

    def favorite_radar(self, item_id):
        with self.connect() as db:
            db.execute('UPDATE radar SET favorite=1-favorite WHERE id=?', (item_id,))

    def enqueue(self, key, title, body, kind, now=None):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO notifications(id,title,body,kind,created) VALUES(?,?,?,?,?)',
                       (key, title, body, kind, time.time() if now is None else now))

    def pending_notifications(self, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            # Old opportunity/weather notices expire; local task reminders remain valid.
            db.execute("DELETE FROM notifications WHERE delivered=0 AND kind IN ('radar','weather','deadline') AND created<?", (now-86400,))
            rows = db.execute('SELECT * FROM notifications WHERE delivered=0 ORDER BY CASE kind WHEN \'task\' THEN 0 WHEN \'focus\' THEN 1 ELSE 2 END,created LIMIT 10').fetchall()
        return [dict(row) for row in rows]

    def delivered(self, key, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            db.execute('UPDATE notifications SET delivered=? WHERE id=?', (now, key))
            # Task tombstones must outlive an overdue task, otherwise cleanup can re-notify it.
            db.execute("DELETE FROM notifications WHERE delivered>0 AND kind!='task' AND created<?", (now-120*86400,))

    def save_task(self, title, note='', due=None, repeat='none', item_id=None, now=None):
        if not title.strip():
            raise ValueError('请输入任务名称')
        if repeat not in ('none', 'daily', 'weekly'):
            raise ValueError('无效的重复规则')
        now = time.time() if now is None else now
        with self.connect() as db:
            if item_id:
                old = db.execute('SELECT * FROM tasks WHERE id=?', (item_id,)).fetchone()
                if not old:
                    raise ValueError('任务已被删除')
                db.execute('UPDATE tasks SET title=?,note=?,due=?,repeat=?,updated=? WHERE id=?',
                           (title.strip(), note, due, repeat, now, item_id))
                db.execute("DELETE FROM notifications WHERE delivered=0 AND id LIKE ?", (f'task:{item_id}:%',))
            else:
                cursor = db.execute('INSERT INTO tasks(title,note,due,repeat,created,updated) VALUES(?,?,?,?,?,?)',
                                    (title.strip(), note, due, repeat, now, now))
                item_id = cursor.lastrowid
        return item_id

    def tasks(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM tasks ORDER BY completed,due IS NULL,due,id DESC')]

    def complete_task(self, item_id, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (item_id,)).fetchone()
            if not row:
                return
            if row['repeat'] != 'none' and row['due']:
                interval = 86400 if row['repeat'] == 'daily' else 604800
                due = row['due'] + max(1, int((now-row['due'])//interval)+1) * interval
                db.execute('UPDATE tasks SET due=?,completed=0,updated=? WHERE id=?', (due, now, item_id))
            else:
                db.execute('UPDATE tasks SET completed=1-completed,updated=? WHERE id=?', (now, item_id))
            db.execute('DELETE FROM notifications WHERE delivered=0 AND id LIKE ?', (f'task:{item_id}:%',))

    def delete_task(self, item_id):
        with self.connect() as db:
            db.execute('DELETE FROM tasks WHERE id=?', (item_id,))
            db.execute('DELETE FROM notifications WHERE id LIKE ?', (f'task:{item_id}:%',))

    def check_tasks(self, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            for task in db.execute('SELECT * FROM tasks WHERE completed=0 AND due IS NOT NULL AND due<=?', (now,)).fetchall():
                key = f'task:{task["id"]}:{int(task["due"])}'
                db.execute('INSERT OR IGNORE INTO notifications(id,title,body,kind,created) VALUES(?,?,?,?,?)',
                           (key, '待办提醒', task['title'] + ' · ' + stamp(task['due']), 'task', now))
                if task['repeat'] != 'none':
                    interval = 86400 if task['repeat'] == 'daily' else 604800
                    due = task['due'] + (int((now-task['due'])//interval)+1) * interval
                    db.execute('UPDATE tasks SET due=?,updated=? WHERE id=?', (due, now, task['id']))

    def save_note(self, title, body, item_id=None):
        if not body.strip():
            raise ValueError('请输入记录内容')
        now = time.time()
        with self.connect() as db:
            if item_id:
                db.execute('UPDATE notes SET title=?,body=?,updated=? WHERE id=?', (title or body[:24], body, now, item_id))
            else:
                db.execute('INSERT INTO notes(title,body,created,updated) VALUES(?,?,?,?)', (title or body[:24], body, now, now))

    def notes(self, query=''):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM notes ORDER BY updated DESC').fetchall()
        return [dict(row) for row in rows if query.casefold() in (row['title']+' '+row['body']).casefold()]

    def delete_note(self, item_id):
        with self.connect() as db:
            db.execute('DELETE FROM notes WHERE id=?', (item_id,))

    def save_shortcut(self, label, target, kind):
        if not label.strip() or not target.strip() or kind not in ('web', 'file'):
            raise ValueError('请输入名称和有效入口')
        with self.connect() as db:
            db.execute('INSERT INTO shortcuts(label,target,kind) VALUES(?,?,?)', (label.strip(), target.strip(), kind))

    def shortcuts(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM shortcuts ORDER BY id')]

    def delete_shortcut(self, item_id):
        with self.connect() as db:
            db.execute('DELETE FROM shortcuts WHERE id=?', (item_id,))

    def export(self, destination):
        destination = Path(destination)
        with self.connect() as source:
            target = sqlite3.connect(str(destination))
            try:
                source.backup(target)
            finally:
                target.close()

    def focus_stats(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT day,SUM(seconds) AS seconds FROM focus_stats GROUP BY day ORDER BY day DESC LIMIT 30')]

    def seed_public_cache(self, source_path):
        """Only public radar/weather cache is imported. No notes, tasks or preferences."""
        source_path=Path(source_path)
        if not source_path.exists() or self.setting('public_seed_loaded',False):return
        source=sqlite3.connect('file:'+source_path.as_posix()+'?mode=ro',uri=True)
        source.row_factory=sqlite3.Row
        try:
            with self.connect() as target:
                for row in source.execute('SELECT * FROM cache'):
                    if not row['key'].startswith(('source:','weather:','radar-refresh')):continue
                    existing=target.execute('SELECT fetched FROM cache WHERE key=?',(row['key'],)).fetchone()
                    if not existing or existing['fetched']<row['fetched']:
                        target.execute('INSERT INTO cache VALUES(?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload,fetched=excluded.fetched,attempted=excluded.attempted,error=excluded.error',tuple(row))
                for row in source.execute('SELECT * FROM radar'):
                    if not target.execute('SELECT id FROM radar WHERE id=?',(row['id'],)).fetchone():
                        target.execute('INSERT INTO radar(id,payload,first_seen,last_seen) VALUES(?,?,?,?)',(row['id'],row['payload'],row['first_seen'],row['last_seen']))
                target.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('public_seed_loaded','true'))
        finally:source.close()
