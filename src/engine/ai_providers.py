"""Provider-specific protocol adapters. No network, UI, secrets or executable tools."""
import codecs
import json

class ProtocolError(ValueError):pass

class Adapter:
    wire='sse'
    def __init__(self,profile):self.profile=profile.validate()
    def models_path(self):return '/models'
    def chat_path(self):return '/chat/completions'
    def payload(self,messages,probe=False):
        p=self.profile
        data={'model':p.model,'messages':messages,'stream':p.stream}
        field=p.limit_field if p.limit_field!='auto' else 'max_tokens'
        data[field]=16 if probe else p.max_output
        if p.include_usage and p.stream:data['stream_options']={'include_usage':True}
        return data
    def models(self,data):
        return [str(row['id'])[:200] for row in data.get('data',[]) if isinstance(row,dict) and isinstance(row.get('id'),str)][:2000]
    def event(self,data):
        if 'error' in data:raise ProtocolError('服务返回错误；请检查模型、密钥或额度（未记录服务原文）')
        usage=data.get('usage')
        if usage is not None and not isinstance(usage,dict):raise ProtocolError('用量格式无效')
        usage={k:v for k,v in (usage or {}).items() if k in ('prompt_tokens','completion_tokens','total_tokens') and type(v)==int and v>=0}
        choices=data.get('choices') or []
        if not isinstance(choices,list) or (choices and not isinstance(choices[0],dict)):raise ProtocolError('消息列表格式无效')
        choice=choices[0] if choices else {}
        delta=choice.get('delta') or choice.get('message') or {}
        if not isinstance(delta,dict):raise ProtocolError('消息增量格式无效')
        if delta.get('tool_calls'):raise ProtocolError('此阶段不执行模型工具调用；请使用普通文本对话模型')
        text=delta.get('content') or ''
        if not isinstance(text,str):raise ProtocolError('接口返回了不支持的消息格式')
        finish=choice.get('finish_reason')
        if finish in ('tool_calls','function_call'):raise ProtocolError('本阶段不执行工具调用')
        return text,usage,finish

class OpenAIAdapter(Adapter):
    def payload(self,messages,probe=False):
        data=super().payload(messages,probe)
        if self.profile.limit_field=='auto':data['max_completion_tokens']=data.pop('max_tokens')
        data['store']=False
        if self.profile.stream:data['stream_options']={'include_usage':True}
        return data

class DeepSeekAdapter(Adapter):
    """No OpenAI store, reasoning or temperature assumptions; usage supported natively."""
    pass

class CompatibleAdapter(Adapter):
    """Conservative parameter surface; optional usage and selectable limit field."""
    pass

class HunyuanAdapter(CompatibleAdapter):
    """Official TokenHub Chat Completions; avoid thought-only short probes."""
    def payload(self,messages,probe=False):
        data=super().payload(messages,probe)
        if self.profile.model=='hy3' or self.profile.model.startswith('hy3-'):
            data['reasoning_effort']='none'
        return data

class LMStudioAdapter(CompatibleAdapter):pass

class OllamaAdapter(Adapter):
    wire='ndjson'
    def models_path(self):return '/api/tags'
    def chat_path(self):return '/api/chat'
    def payload(self,messages,probe=False):
        return {'model':self.profile.model,'messages':messages,'stream':self.profile.stream,
                'options':{'num_predict':16 if probe else self.profile.max_output}}
    def models(self,data):return [str(x['name'])[:200] for x in data.get('models',[]) if isinstance(x,dict) and isinstance(x.get('name'),str)][:2000]
    def event(self,data):
        if 'error' in data:raise ProtocolError('本地服务返回错误；请确认模型已下载、服务日志及可用内存')
        message=data.get('message') or {}
        if not isinstance(message,dict):raise ProtocolError('本地消息格式无效')
        if message.get('tool_calls'):raise ProtocolError('本阶段不支持工具执行')
        text=message.get('content') or ''
        if not isinstance(text,str):raise ProtocolError('本地模型返回的内容格式无效')
        usage={}
        for src,dst in (('prompt_eval_count','prompt_tokens'),('eval_count','completion_tokens')):
            if type(data.get(src))==int and data[src]>=0:usage[dst]=data[src]
        if len(usage)==2:usage['total_tokens']=sum(usage.values())
        return text,usage,('stop' if data.get('done') else None)

ADAPTERS={'hunyuan':HunyuanAdapter,'openai':OpenAIAdapter,'deepseek':DeepSeekAdapter,'compatible':CompatibleAdapter,'lmstudio':LMStudioAdapter,'ollama':OllamaAdapter}
def adapter(profile):return ADAPTERS[profile.kind](profile)

class StreamDecoder:
    """Incremental UTF-8 SSE/NDJSON; chunk boundaries are never message boundaries."""
    def __init__(self,wire):
        self.wire=wire;self.decoder=codecs.getincrementaldecoder('utf-8')('strict');self.buffer='';self.data=[];self.done=False
    def feed(self,chunk,final=False):
        try:self.buffer+=self.decoder.decode(chunk,final)
        except UnicodeDecodeError:raise ProtocolError('响应不是有效 UTF-8') from None
        if len(self.buffer)>262144:raise ProtocolError('流式响应单帧过大，已停止')
        lines=self.buffer.split('\n');self.buffer=lines.pop()
        if final:
            if self.buffer:lines.append(self.buffer);self.buffer=''
            if self.wire=='sse':lines.append('')
        out=[]
        for line in lines:
            line=line.rstrip('\r')
            if self.wire=='sse':
                if line.startswith('data:'):
                    self.data.append(line[5:].lstrip(' '))
                    if sum(map(len,self.data))>262144:raise ProtocolError('SSE帧过大')
                    continue
                if line or not self.data:continue
                raw='\n'.join(self.data);self.data=[]
            else:
                raw=line.strip()
                if not raw:continue
            if raw=='[DONE]':self.done=True;continue
            if self.done:continue
            try:value=json.loads(raw)
            except ValueError:raise ProtocolError('流式响应格式错误；请检查服务类型与接口地址') from None
            if not isinstance(value,dict):raise ProtocolError('响应事件必须为JSON对象')
            out.append(value)
        return out
