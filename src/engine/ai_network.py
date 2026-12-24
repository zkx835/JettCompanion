"""Qt's event-driven asynchronous HTTP; bounded streams, abort and no redirects."""
import json
from PySide6.QtCore import QObject,Signal,QTimer,QUrl
from PySide6.QtNetwork import QNetworkAccessManager,QNetworkRequest,QNetworkReply,QNetworkProxy
from .ai_providers import adapter,StreamDecoder,ProtocolError

HTTP_ERRORS={400:'请求参数不兼容，请检查模型ID及输出长度参数；未自动重试',
             401:'API Key 无效或未获授权，请在模型设置修改',403:'当前凭据或地区没有访问权限',
             402:'账户余额或额度不足',404:'模型或接口不存在，请检查模型 ID / Base URL',
             408:'服务端请求超时，请稍后手动重试',429:'请求限流或额度不足，请检查账户并稍后重试',
             500:'服务内部错误，请稍后手动重试',502:'模型服务暂时不可用',503:'模型服务繁忙或尚未启动',504:'模型网关超时'}

class AIRequest(QObject):
    delta=Signal(str)
    done=Signal(str,object,str) # status,usage,safe error
    models_ready=Signal(object)
    def __init__(self,network,profile,key,messages=None,operation='chat',probe=False):
        super().__init__(network)
        self.network=network;self.profile=profile;self.adapter=adapter(profile);self.key=key
        self.messages=messages or [];self.operation=operation;self.probe=probe
        self.reply=None;self.finished=False;self.usage={};self.bytes_seen=0;self.raw=b'';self.saw_finish=False;self.visible_chars=0
        self.decoder=StreamDecoder(self.adapter.wire);self.attempt=0
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.timeout)

    def start(self):
        if self.finished:return
        path=self.adapter.models_path() if self.operation=='models' else self.adapter.chat_path()
        request=QNetworkRequest(QUrl(self.profile.base_url.rstrip('/')+path))
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute,QNetworkRequest.ManualRedirectPolicy)
        request.setTransferTimeout(self.profile.timeout*1000)
        request.setRawHeader(b'Accept',b'application/json' if self.operation=='models' else b'text/event-stream, application/x-ndjson, application/json')
        request.setHeader(QNetworkRequest.ContentTypeHeader,'application/json')
        if self.key:request.setRawHeader(b'Authorization',b'Bearer '+self.key.encode('utf-8'))
        if self.operation=='models':self.reply=self.network.manager.get(request)
        else:
            payload=json.dumps(self.adapter.payload(self.messages,self.probe),ensure_ascii=False).encode('utf-8')
            self.reply=self.network.manager.post(request,payload)
        self.reply.readyRead.connect(self.read)
        self.reply.finished.connect(self.complete)
        self.timer.start(self.profile.timeout*1000)

    def _json_response(self):
        content=str(self.reply.header(QNetworkRequest.ContentTypeHeader) or '').lower()
        return self.operation=='models' or not self.profile.stream or ('application/json' in content and 'ndjson' not in content)

    def read(self):
        if self.finished or self.reply is None:return
        chunk=bytes(self.reply.readAll());self.bytes_seen+=len(chunk)
        if self.bytes_seen>4*1024*1024:
            self.finish('failed','响应超过本地安全大小上限，已停止');return
        status=self.reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        if status is not None and int(status)>=300:return
        if self._json_response():self.raw+=chunk;return
        try:
            for event in self.decoder.feed(chunk):self.consume(event)
        except (ProtocolError,ValueError,TypeError,KeyError):self.finish('failed','流式响应格式不兼容或请求了工具；请检查服务类型，必要时关闭流式后重试')

    def consume(self,event):
        text,usage,finish=self.adapter.event(event)
        if text:self.visible_chars+=len(text);self.delta.emit(text)
        self.usage.update(usage)
        if finish:self.saw_finish=True

    def complete(self):
        if self.finished or self.reply is None:return
        self.read()
        if self.finished:return
        status=int(self.reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) or 0)
        if 300<=status<400:
            self.finish('failed','接口返回重定向，已拒绝转发密钥；请直接填写最终可信 API 地址');return
        if status>=400:
            self.finish('failed',HTTP_ERRORS.get(status,'服务请求失败，请检查服务状态')+'（HTTP '+str(status)+'）');return
        if self.reply.error()!=QNetworkReply.NoError:
            # One retry for non-billable discovery only. Chat/probe POST never retry.
            if self.operation=='models' and self.attempt==0:
                self.attempt+=1;old=self.reply;self.reply=None;old.deleteLater();self.timer.stop()
                self.raw=b'';self.bytes_seen=0;QTimer.singleShot(200,self.start);return
            self.finish('failed','连接失败或网络中断：请确认地址、本地模型服务、TLS证书及网络连接');return
        try:
            if self.operation=='models':
                value=json.loads(self.raw)
                if not isinstance(value,dict):raise ValueError()
                self.models_ready.emit(self.adapter.models(value))
                self.finish('complete');return
            if self._json_response():
                value=json.loads(self.raw)
                if not isinstance(value,dict):raise ValueError()
                self.consume(value);self.saw_finish=True
            else:
                for event in self.decoder.feed(b'',final=True):self.consume(event)
            if not (self.saw_finish or self.decoder.done):
                self.finish('failed','响应连接提前结束，已保留部分文本；请手动重新生成');return
            self.finish('complete')
        except (ValueError,TypeError,KeyError,ProtocolError):
            self.finish('failed','模型响应无效或包含不支持的工具调用；未执行任何操作')

    def timeout(self):
        if self.operation=='models' and self.attempt==0 and not self.finished:
            self.attempt=1;self.timer.stop();old,self.reply=self.reply,None
            if old is not None:old.abort();old.deleteLater()
            self.raw=b'';self.bytes_seen=0;QTimer.singleShot(200,self.start)
        else:self.finish('failed','请求超时；部分内容已保存，可调高超时或手动重试')
    def cancel(self):self.finish('stopped','已停止生成；部分文本不会自动进入后续上下文')
    def finish(self,status,error=''):
        if self.finished:return
        self.finished=True;self.timer.stop();self.key='';self.messages=[];self.raw=b''
        reply,self.reply=self.reply,None
        if reply is not None:
            if reply.isRunning():reply.abort()
            reply.deleteLater()
        self.done.emit(status,dict(self.usage),error)
        self.network.requests.discard(self)
        self.deleteLater()

class AINetwork(QObject):
    def __init__(self,parent=None):
        super().__init__(parent);self.manager=QNetworkAccessManager(self)
        self.manager.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.requests=set()
    def request(self,profile,key,messages=None,operation='chat',probe=False):
        profile.validate()
        if operation!='models' and not profile.model:raise ValueError('请先填写或选择模型 ID')
        if profile.requires_key and not key:raise ValueError('此服务需要 API Key，请在模型设置中保存')
        request=AIRequest(self,profile,key,messages,operation,probe);self.requests.add(request)
        # Connections can be attached by caller before dispatch, including cancellation.
        QTimer.singleShot(0,request.start)
        return request
    def close(self):
        for request in tuple(self.requests):request.cancel()
