"""Cliente mínimo da API REST do Discord (só biblioteca padrão)."""
import json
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

    def request(self, method, path, body=None, params=None, reason=None, retries=4):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        if data is None and method in ("POST", "PUT", "PATCH"):
            data = b""  # evita erro 411 (Content-Length) em PUT/POST sem corpo
        headers = {
            "Authorization": f"Bot {self.token}",
            "User-Agent": "DiscordBot (taberna-bot, 1.0)",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if reason:
            headers["X-Audit-Log-Reason"] = urllib.parse.quote(reason)

        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                raw = e.read()
                try:
                    payload = json.loads(raw) if raw else None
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

    def delete(self, path, reason=None):
        return self.request("DELETE", path, reason=reason)
