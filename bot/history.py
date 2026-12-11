"""Histórico de ban/mute: guarda só ID, nomes vistos e os eventos de moderação."""


class History:
    def __init__(self, data):
        self.data = data  # {user_id: {"names": [...], "events": [...]}}

    def has(self, uid):
        return uid in self.data

    def _rec(self, uid):
        return self.data.setdefault(uid, {"names": [], "events": []})

    def add_names(self, uid, username, global_name, nick, when=None):
        """Registra uma combinação de nomes nova para o ID. Retorna True se era nova."""
        rec = self._rec(uid)
        key = (username or "", global_name or "", nick or "")
        for n in rec["names"]:
            if (n.get("username") or "", n.get("global_name") or "", n.get("nick") or "") == key:
                return False
        if not any(key):
            return False
        rec["names"].append({"username": username, "global_name": global_name,
                             "nick": nick, "seen_at": when})
        return True

    def aliases(self, uid):
        seen, out = set(), []
        for n in self.data.get(uid, {}).get("names", []):
            for v in (n.get("username"), n.get("global_name"), n.get("nick")):
                if v and v not in seen:
                    seen.add(v)
                    out.append(v)
        return out

    def get_event(self, uid, audit_id):
        for e in self.data.get(uid, {}).get("events", []):
            if e.get("audit_id") == audit_id:
                return e
        return None

    def add_event(self, uid, event):
        rec = self._rec(uid)
        rec["events"].append(event)
        return event

    def event_count(self, uid):
        return len(self.data.get(uid, {}).get("events", []))
