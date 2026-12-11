"""Cliente mínimo da API REST do Discord (só biblioteca padrão)."""
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"


class DiscordError(Exception):
    def __init__(self, status, body, method, path):
        super().__init__(f"{method} {path} -> HTTP {status}")
        self.status = status
        self.body = body


class DiscordAPI:
    def __init__(self, token, sleep=time.sleep):
        self.token = token
        self.sleep = sleep

    def request(self, method, path, body=None, params=None, reason=None, retries=4, raw=None):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        if raw is not None:  # (bytes, content-type), usado no envio de arquivo
            data, ctype = raw
        elif body is not None:
            data, ctype = json.dumps(body).encode("utf-8"), "application/json"
        else:
            data, ctype = None, None
        if data is None and method in ("POST", "PUT", "PATCH"):
            data = b""  # evita erro 411 (Content-Length) em PUT/POST sem corpo
        headers = {
            "Authorization": f"Bot {self.token}",
            "User-Agent": "DiscordBot (taberna-bot, 1.0)",
        }
        if ctype:
            headers["Content-Type"] = ctype
        if reason:
            headers["X-Audit-Log-Reason"] = urllib.parse.quote(reason)

        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw_resp = resp.read()
                    return json.loads(raw_resp) if raw_resp else None
            except urllib.error.HTTPError as e:
                raw_err = e.read()
                try:
                    payload = json.loads(raw_err) if raw_err else None
                except ValueError:
                    payload = None
                if e.code == 429 and attempt < retries:
                    wait = (payload or {}).get("retry_after") or e.headers.get("Retry-After") or 1
                    self.sleep(min(float(wait), 30) + 0.2)
                    continue
                if e.code >= 500 and attempt < retries:
                    self.sleep(2 ** attempt)
                    continue
                raise DiscordError(e.code, payload, method, path)
            except urllib.error.URLError:
                if attempt < retries:
                    self.sleep(2 ** attempt)
                    continue
                raise

    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def post(self, path, body=None, reason=None):
        return self.request("POST", path, body=body, reason=reason)

    def put(self, path, body=None, reason=None):
        return self.request("PUT", path, body=body, reason=reason)

    def patch(self, path, body=None, reason=None):
        return self.request("PATCH", path, body=body, reason=reason)

    def delete(self, path, reason=None):
        return self.request("DELETE", path, reason=reason)

    def post_file(self, path, body, filename, content, content_type="image/gif"):
        """Envia uma mensagem com um arquivo anexado (multipart/form-data)."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", filename):
            raise ValueError("nome de arquivo inválido")
        boundary = "txb" + secrets.token_hex(12)
        payload = dict(body, attachments=[{"id": 0, "filename": filename}])
        parts = [
            (f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
             f"Content-Type: application/json\r\n\r\n").encode("utf-8"),
            json.dumps(payload).encode("utf-8"),
            (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; '
             f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n').encode("utf-8"),
            content,
            f"\r\n--{boundary}--\r\n".encode("utf-8"),
        ]
        return self.request("POST", path, raw=(b"".join(parts), f"multipart/form-data; boundary={boundary}"))
