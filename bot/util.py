import datetime
import json
import os
import re

DISCORD_EPOCH_MS = 1420070400000


def snowflake_ts(snowflake):
    """Timestamp (segundos) embutido num ID do Discord."""
    return ((int(snowflake) >> 22) + DISCORD_EPOCH_MS) / 1000.0


def snowflake_iso(snowflake):
    dt = datetime.datetime.fromtimestamp(snowflake_ts(snowflake), datetime.timezone.utc)
    return dt.replace(microsecond=0).isoformat()


VERBOSE = os.environ.get("VERBOSE") == "1"


def log(msg):
    """Sempre aparece. Nunca coloque IDs de pessoas aqui (o log de repositório público é público)."""
    print(msg, flush=True)


def vlog(msg):
    """Só aparece com VERBOSE=1 (execução manual com 'log detalhado')."""
    if VERBOSE:
        print(msg, flush=True)


def scrub(text):
    """Troca IDs do Discord (números longos) por <id> antes de ir para o log."""
    return re.sub(r"\d{15,}", "<id>", str(text))


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {} if default is None else default


def save_json(path, obj):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
