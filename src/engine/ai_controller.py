"""Conversation ownership, snapshots and bounded generation. No executable tools."""
from dataclasses import dataclass,field
from PySide6.QtCore import QObject,Signal,QTimer
from .ai_network import AINetwork

@dataclass
class Generation:
    cid:str
    mid:str
    request:object
    profile:object
    text:str=''
    dirty:bool=False

class ConversationManager(QObject):
    changed=Signal(str)
    profiles_changed=Signal()
    event=Signal(object) # typed lifecycle hooks only; never model-generated commands
    def __init__(self,store,secrets,parent=None,network=None):
        super().__init__(parent);self.store=store;self.secrets=secrets;self.network=network or AINetwork(self)
        self.active={};self.closing=False
        self.flush_timer=QTimer(self);self.flush_timer.setInterval(100);self.flush_timer.timeout.connect(self.flush)
    def selected_profile(self):return self.store.profile(self.store.setting('default_profile'))
    def select_profile(self,profile_id):
        if not self.store.profile(profile_id):raise ValueError('配置不存在')
        self.store.set_setting('default_profile',profile_id);self.profiles_changed.emit()
    def save_profile(self,profile,key=None,delete_key=False):
        profile.validate();old=self.store.profile(profile.id)
        endpoint_changed=old and old.endpoint_identity!=profile.endpoint_identity
        if delete_key or endpoint_changed:self.secrets.delete(profile.id)
        if key is not None:self.secrets.put(profile.id,key)
        self.store.save_profile(profile);self.profiles_changed.emit()
    def delete_profile(self,profile_id):
        self.secrets.delete(profile_id);self.store.remove_profile(profile_id);self.profiles_changed.emit()
    def send(self,cid,text=None,regenerate=False):
        if self.closing:raise ValueError('AI 系统正在关闭')
        if cid in self.active:raise ValueError('此会话正在生成，请先停止；不会自动排队重复扣费')
        if len(self.active)>=2:raise ValueError('已有两个会话生成中，请先停止其中一个')
        if not self.store.exists(cid):raise ValueError('会话不存在')
        profile=self.selected_profile()
        if not profile:raise ValueError('请先在“模型设置”添加云端或本地模型')
        key=self.secrets.get(profile.id)
        if not profile.model or (profile.requires_key and not key):raise ValueError('请配置模型 ID 和此服务所需的密钥')
        from .ai_persona import persona_prompt
        system=persona_prompt(self.store.setting('persona','jett'),self.store.setting('persona_strength',2))
        if regenerate:text=next((r['content'] for r in reversed(self.store.messages(cid)) if r['role']=='user'),None)
        if not isinstance(text,str) or not text.strip():raise ValueError('请输入消息')
        if len(system)+len(text)>profile.context_chars:raise ValueError('提问超过上下文字符上限，请缩短或调高上限')
        if regenerate:self.store.supersede(cid)
        else:self.store.add(cid,'user',text,'complete',profile)
        messages,used=self.store.context(cid,profile)
        mid=self.store.add(cid,'assistant','','generating',profile)
        try:request=self.network.request(profile,key,messages)
        except Exception:
            self.store.update(mid,'','failed',error='无法创建请求，请检查模型配置');raise ValueError('无法创建请求，请检查模型配置') from None
        generation=Generation(cid,mid,request,profile);self.active[cid]=generation
        request.delta.connect(lambda delta,g=generation:self.on_delta(g,delta))
        request.done.connect(lambda status,usage,error,g=generation:self.on_done(g,status,usage,error))
        self.flush_timer.start();self.changed.emit(cid)
        self.event.emit({'type':'generation.started','conversation':cid,'model':profile.model,'context_chars':used})
    def on_delta(self,generation,delta):
        if self.active.get(generation.cid) is not generation:return
        remaining=200000-len(generation.text)
        generation.text+=delta[:remaining];generation.dirty=True
        if len(delta)>remaining:generation.request.finish('failed','回答超过本地200000字符上限，已停止')
    def flush(self):
        for g in tuple(self.active.values()):
            if g.dirty and self.store.exists(g.cid):
                self.store.update(g.mid,g.text,'generating');g.dirty=False;self.changed.emit(g.cid)
        if not self.active:self.flush_timer.stop()
    def on_done(self,g,status,usage,error):
        if self.active.get(g.cid) is not g:return
        self.active.pop(g.cid,None)
        if status=='complete' and not g.text.strip():
            status='failed';error='模型没有返回可见文本；可能输出预算用于思考，请增大上限或使用普通对话模型'
        if self.store.exists(g.cid):self.store.update(g.mid,g.text,status,usage,error)
        self.changed.emit(g.cid)
        self.event.emit({'type':'generation.'+status,'conversation':g.cid,'model':g.profile.model,'usage':usage})
        if not self.active:self.flush_timer.stop()
    def stop(self,cid):
        if cid in self.active:self.active[cid].request.cancel()
    def delete(self,cid):
        self.stop(cid);self.store.delete(cid);self.changed.emit(cid)
    def probe(self,profile,key,models=True):
        return self.network.request(profile,key,[{'role':'user','content':'Reply only OK.'}],
                                    operation='models' if models else 'chat',probe=not models)
    def close(self):
        self.closing=True;self.network.close();self.flush_timer.stop();self.store.close()
