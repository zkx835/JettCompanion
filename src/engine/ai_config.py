"""Validated public model profiles and Windows Credential Manager secrets."""
from dataclasses import dataclass,asdict
import ctypes
from ctypes import wintypes
import ipaddress
import uuid
from urllib.parse import urlsplit,urlunsplit

KINDS={'hunyuan':'腾讯混元 Hy3（TokenHub）','deepseek':'DeepSeek','openai':'OpenAI','compatible':'自定义兼容 API','ollama':'Ollama','lmstudio':'LM Studio'}
BASES={'hunyuan':'https://tokenhub.tencentmaas.com/v1','deepseek':'https://api.deepseek.com','openai':'https://api.openai.com/v1',
       'compatible':'','ollama':'http://127.0.0.1:11434','lmstudio':'http://127.0.0.1:1234/v1'}
MODEL_PRESETS={'hunyuan':('hy3',)}

def loopback(host):
    if host=='localhost':return True
    try:return ipaddress.ip_address(host).is_loopback
    except ValueError:return False

@dataclass(frozen=True)
class ModelProfile:
    id:str
    name:str
    kind:str
    base_url:str
    model:str=''
    timeout:int=120
    max_output:int=2048
    context_chars:int=16000
    trusted_remote:bool=False
    stream:bool=True
    limit_field:str='auto'
    include_usage:bool=False

    @classmethod
    def create(cls,kind='deepseek'):
        return cls(uuid.uuid4().hex,KINDS[kind],kind,BASES[kind],model=next(iter(MODEL_PRESETS.get(kind,())),''))

    @classmethod
    def load(cls,raw):
        p=cls(**{k:v for k,v in raw.items() if k in cls.__dataclass_fields__})
        return p.validate()

    def validate(self):
        if not self.id or not all(c in '0123456789abcdef-' for c in self.id) or len(self.id)>64:raise ValueError('无效配置标识')
        if self.kind not in KINDS:raise ValueError('不支持的服务类型')
        if not isinstance(self.name,str) or not 1<=len(self.name.strip())<=80:raise ValueError('请填写服务名称（最多80字）')
        if not isinstance(self.model,str) or len(self.model)>200 or any(ord(c)<32 for c in self.model):raise ValueError('模型 ID 无效')
        if not isinstance(self.base_url,str) or any(ord(c)<33 for c in self.base_url):raise ValueError('地址不能包含空格或控制字符')
        try:
            u=urlsplit(self.base_url)
            if not u.hostname or u.username or u.password or u.query or u.fragment or u.scheme not in ('https','http'):raise ValueError()
            _=u.port
            if '%' in u.netloc or '\\' in self.base_url or '..' in u.path.split('/'):raise ValueError()
        except ValueError:raise ValueError('使用完整 http(s) API Base URL，不含凭据、查询、片段或跳转路径') from None
        local=loopback(u.hostname)
        if self.kind in ('ollama','lmstudio') and not local and not self.trusted_remote:
            raise ValueError('本地模型默认仅允许 localhost；远程地址需要明确勾选“信任此地址”')
        if u.scheme!='https' and not local and self.kind not in ('ollama','lmstudio'):
            raise ValueError('云端和自定义接口必须使用 HTTPS（本机回环地址除外）')
        for value,lo,hi,label in ((self.timeout,5,600,'超时'),(self.max_output,16,16384,'输出上限'),(self.context_chars,4000,128000,'上下文字符上限')):
            if type(value)!=int or not lo<=value<=hi:raise ValueError(label+'超出范围')
        if self.limit_field not in ('auto','max_tokens','max_completion_tokens'):raise ValueError('无效长度参数')
        if any(type(v)!=bool for v in (self.trusted_remote,self.stream,self.include_usage)):raise ValueError('开关无效')
        return self

    def public(self):return asdict(self)
    @property
    def local(self):return self.kind in ('ollama','lmstudio') and loopback(urlsplit(self.base_url).hostname)
    @property
    def requires_key(self):return self.kind in ('hunyuan','deepseek','openai')
    @property
    def endpoint_identity(self):
        u=urlsplit(self.base_url);return (u.scheme,u.netloc.lower(),u.path.rstrip('/'))


class WindowsSecrets:
    """Generic Windows credentials, per current Windows user; no plaintext fallback."""
    def __init__(self,namespace='JettDesktopAI'):
        self.namespace=namespace

    def _api(self):
        class Credential(ctypes.Structure):
            _fields_=[('Flags',wintypes.DWORD),('Type',wintypes.DWORD),('TargetName',wintypes.LPWSTR),
                      ('Comment',wintypes.LPWSTR),('LastWritten',wintypes.FILETIME),('CredentialBlobSize',wintypes.DWORD),
                      ('CredentialBlob',ctypes.POINTER(ctypes.c_ubyte)),('Persist',wintypes.DWORD),('AttributeCount',wintypes.DWORD),
                      ('Attributes',ctypes.c_void_p),('TargetAlias',wintypes.LPWSTR),('UserName',wintypes.LPWSTR)]
        api=ctypes.WinDLL('Advapi32',use_last_error=True)
        api.CredWriteW.argtypes=[ctypes.POINTER(Credential),wintypes.DWORD];api.CredWriteW.restype=wintypes.BOOL
        api.CredReadW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.POINTER(ctypes.POINTER(Credential))];api.CredReadW.restype=wintypes.BOOL
        api.CredDeleteW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD];api.CredDeleteW.restype=wintypes.BOOL
        api.CredFree.argtypes=[ctypes.c_void_p]
        return api,Credential

    def put(self,profile_id,key):
        if not isinstance(key,str) or not key or len(key.encode('utf-8'))>2500 or any(ord(c)<33 for c in key):
            raise ValueError('密钥为空、过长或包含空白字符')
        api,C=self._api();blob=key.encode('utf-8');buf=(ctypes.c_ubyte*len(blob)).from_buffer_copy(blob)
        value=C();value.Type=1;value.TargetName=self.namespace+'/'+profile_id;value.CredentialBlobSize=len(blob)
        value.CredentialBlob=buf;value.Persist=2;value.UserName='Jett'
        if not api.CredWriteW(ctypes.byref(value),0):raise OSError('Windows 凭据管理器保存失败；密钥未写入普通配置')

    def get(self,profile_id):
        api,C=self._api();ptr=ctypes.POINTER(C)()
        if not api.CredReadW(self.namespace+'/'+profile_id,1,0,ctypes.byref(ptr)):
            if ctypes.get_last_error()==1168:return ''
            raise OSError('Windows 凭据管理器不可用')
        try:return ctypes.string_at(ptr.contents.CredentialBlob,ptr.contents.CredentialBlobSize).decode('utf-8')
        finally:api.CredFree(ptr)

    def delete(self,profile_id):
        api,_=self._api()
        if not api.CredDeleteW(self.namespace+'/'+profile_id,1,0) and ctypes.get_last_error()!=1168:
            raise OSError('Windows 凭据管理器删除失败')
