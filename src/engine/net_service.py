"""Bounded public HTTPS requests; Windows curl uses the OS certificate store."""
import json
import os
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

MAX_BYTES = 2_000_000

class NetworkError(RuntimeError):
    pass

class PublicClient:
    def __init__(self, enabled=lambda: True, timeout=10):
        self.enabled = enabled
        self.timeout = timeout

    def get(self, url):
        if not self.enabled():
            raise NetworkError('联网已关闭')
        parts = urlsplit(url)
        if parts.scheme != 'https' or not parts.hostname or parts.username:
            raise NetworkError('只允许无凭据的公开 HTTPS 地址')
        prefer_standard = parts.hostname in ('api.open-meteo.com','geocoding-api.open-meteo.com','api.hkma.gov.hk','openai.com','huggingface.co','ipapi.co')
        standard_error = None
        if prefer_standard:
            try:
                return self._standard(url)
            except NetworkError as exc:
                standard_error = exc
                if not self.enabled():
                    raise NetworkError('联网已关闭或程序正在退出') from exc
        curl = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32' / 'curl.exe'
        if os.name == 'nt' and curl.exists():
            args = [str(curl), '--silent', '--show-error', '--location', '--max-redirs', '3',
                    '--proto', '=https', '--proto-redir', '=https', '--max-time', str(self.timeout),
                    '--connect-timeout', '5', '--max-filesize', str(MAX_BYTES), '--compressed',
                    '--user-agent', 'JettCompanion/0.2 (personal desktop companion)',
                    '--write-out', '\nJETT_STATUS:%{http_code}', '--url', url]
            try:
                response = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          timeout=self.timeout+2, creationflags=subprocess.CREATE_NO_WINDOW,
                                          check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise NetworkError('请求超时或系统 HTTPS 客户端不可用') from exc
            payload, _, status = response.stdout.rpartition(b'\nJETT_STATUS:')
            if response.returncode or not status.startswith(b'2'):
                message = response.stderr.decode('utf-8', errors='replace').strip()[:180]
                raise NetworkError(f'HTTPS {status.decode(errors="replace") or "失败"}: {message}')
        else:
            if standard_error:
                raise standard_error
            return self._standard(url)
        if len(payload) > MAX_BYTES:
            raise NetworkError('响应超过大小限制')
        if not payload:
            raise NetworkError('来源返回空内容')
        return payload

    def _standard(self, url):
        request = urllib.request.Request(url, headers={'User-Agent': 'JettCompanion/0.2 (personal desktop companion)'})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read(MAX_BYTES+1)
            if not payload or len(payload)>MAX_BYTES:
                raise NetworkError('响应为空或超过大小限制')
            return payload
        except Exception as exc:
            raise NetworkError(str(exc)[:200]) from exc

    def json(self, url):
        try:
            return json.loads(self.get(url).decode('utf-8-sig'))
        except (ValueError, UnicodeError) as exc:
            raise NetworkError('接口未返回有效 JSON') from exc

    def text(self, url):
        data = self.get(url)
        try:
            return data.decode('utf-8-sig')
        except UnicodeError:
            try:
                return data.decode('gb18030')
            except UnicodeError as exc:
                raise NetworkError('无法识别来源文字编码') from exc
