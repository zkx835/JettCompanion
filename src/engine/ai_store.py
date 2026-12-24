"""Local AI-only SQLite. Conversation history is not long-term user memory."""
import json
from pathlib import Path
import sqlite3
import time
import uuid
from .ai_config import ModelProfile
from .ai_persona import persona_prompt

def uid():return uuid.uuid4().hex

class ChatStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.path,timeout=3);self.db.row_factory=sqlite3.Row
        self.db.executescript('''PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA secure_delete=ON;
          CREATE TABLE IF NOT EXISTS ai_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,created REAL,updated REAL);
          CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,cid TEXT REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT,content TEXT NOT NULL,status TEXT,profile TEXT,model TEXT,created REAL,usage TEXT DEFAULT '{}',error TEXT DEFAULT '');
          CREATE INDEX IF NOT EXISTS messages_conversation ON messages(cid,created);
        ''')
        with self.db:self.db.execute("UPDATE messages SET status='interrupted',error='程序上次退出时生成未完成；可手动重新生成' WHERE status='generating'")
    def close(self):self.db.close()
    def setting(self,key,default=None):
        row=self.db.execute('SELECT value FROM ai_settings WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def set_setting(self,key,value):
        with self.db:self.db.execute('INSERT OR REPLACE INTO ai_settings VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))
    def profiles(self):return [ModelProfile.load(json.loads(r[0])) for r in self.db.execute('SELECT payload FROM profiles ORDER BY rowid')]
    def profile(self,profile_id):return next((p for p in self.profiles() if p.id==profile_id),None)
    def save_profile(self,profile):
        profile.validate()
        with self.db:self.db.execute('INSERT OR REPLACE INTO profiles VALUES(?,?)',(profile.id,json.dumps(profile.public(),ensure_ascii=False)))
        if not self.setting('default_profile'):self.set_setting('default_profile',profile.id)
    def remove_profile(self,profile_id):
        with self.db:self.db.execute('DELETE FROM profiles WHERE id=?',(profile_id,))
        if self.setting('default_profile')==profile_id:self.set_setting('default_profile',self.profiles()[0].id if self.profiles() else None)
    def create(self):
        ident=uid();now=time.time()
        with self.db:self.db.execute('INSERT INTO conversations VALUES(?,?,?,?)',(ident,'新对话',now,now))
        return ident
    def exists(self,cid):return bool(self.db.execute('SELECT 1 FROM conversations WHERE id=?',(cid,)).fetchone())
    def conversations(self):return [dict(r) for r in self.db.execute('SELECT * FROM conversations ORDER BY updated DESC')]
    def delete(self,cid):
        with self.db:self.db.execute('DELETE FROM conversations WHERE id=?',(cid,))
        self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    def messages(self,cid,limit=200):
        rows=self.db.execute('SELECT * FROM messages WHERE cid=? ORDER BY rowid DESC LIMIT ?',(cid,limit)).fetchall()
        return [dict(r) for r in reversed(rows)]
    def add(self,cid,role,content,status,profile):
        ident=uid();now=time.time()
        with self.db:
            self.db.execute('INSERT INTO messages(id,cid,role,content,status,profile,model,created) VALUES(?,?,?,?,?,?,?,?)',
                            (ident,cid,role,content,status,profile.id,profile.model,now))
            self.db.execute('UPDATE conversations SET updated=? WHERE id=?',(now,cid))
            if role=='user':self.db.execute("UPDATE conversations SET title=? WHERE id=? AND title='新对话'",(' '.join(content.split())[:28],cid))
        return ident
    def update(self,mid,content,status,usage=None,error=''):
        with self.db:self.db.execute('UPDATE messages SET content=?,status=?,usage=?,error=? WHERE id=?',
                                    (content,status,json.dumps(usage or {}),error,mid))
    def supersede(self,cid):
        rows=self.messages(cid)
        user=next((r for r in reversed(rows) if r['role']=='user'),None)
        if not user:raise ValueError('还没有可重新生成的提问')
        passed=False
        with self.db:
            for row in rows:
                if row['id']==user['id']:passed=True
                elif passed and row['role']=='assistant':self.db.execute("UPDATE messages SET status='superseded' WHERE id=?",(row['id'],))
        return user['content']
    def context(self,cid,profile):
        system=persona_prompt(self.setting('persona','jett'),self.setting('persona_strength',2))
        rows=self.messages(cid,400)
        latest=next((r for r in reversed(rows) if r['role']=='user'),None)
        if not latest:raise ValueError('缺少用户提问')
        if len(system)+len(latest['content'])>profile.context_chars:raise ValueError('本次提问超过上下文字符上限；请缩短内容或调高上限')
        pairs=[];user=None
        for row in rows:
            if row['id']==latest['id']:break
            if row['role']=='user':user=row
            elif row['role']=='assistant' and row['status']=='complete' and user:
                pairs.append([{'role':'user','content':user['content']},{'role':'assistant','content':row['content']}]);user=None
        used=len(system)+len(latest['content']);history=[]
        for pair in reversed(pairs):
            cost=sum(len(x['content']) for x in pair)
            if used+cost>profile.context_chars:break
            history=pair+history;used+=cost
        return [{'role':'system','content':system}]+history+[{'role':'user','content':latest['content']}],used
    def export(self,path):
        # Explicit local export, not part of application packaging. No secrets.
        data={'schema':1,'conversations':[dict(c,messages=self.messages(c['id'],1000000)) for c in self.conversations()]}
        Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
