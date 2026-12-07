"""Estado local, composição de marca e textos para publicação."""

from collections import Counter
from contextlib import contextmanager
import base64
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from qualidade import AUTOMATION, QUALITY_SPECS

DEFAULTS = {"output_dir":"", "language":"pt", "quality":"balanced", "theme":"dark", "encoder":"auto",
            "focus_mode":"auto", "normalize":True, "light_mode":False, "automation":AUTOMATION}
PRESETS = {
    "shorts": {"name": "YouTube Shorts", "bitrate": 8000},
    "reels": {"name": "Instagram Reels", "bitrate": 9000},
    "tiktok": {"name": "TikTok", "bitrate": 8500},
}
QUALITY = QUALITY_SPECS
MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}


class Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(payload, protect):
    """Protege a chave com o perfil do Windows que abriu o Hookcut."""
    buffer = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    source = Blob(len(payload), buffer)
    target = Blob()
    function = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise RuntimeError("O Windows não conseguiu acessar a chave de API deste perfil.")
    try:
        return ctypes.string_at(target.data, target.length)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(ctypes.cast(target.data, ctypes.c_void_p))


class StudioStore:
    def __init__(self, database):
        self.database = database
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS media (
                id TEXT PRIMARY KEY, path TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, modified TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS libraries (
                name TEXT PRIMARY KEY, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preferences (
                id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL, secret TEXT
            );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def libraries(self):
        with self.connect() as db:
            return {name:json.loads(data) for name,data in db.execute("SELECT name,data FROM libraries")}

    def save_library(self, name, data):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO libraries VALUES (?,?)",(name,json.dumps(data,ensure_ascii=False)))

    def put_media(self, token, path, kind, data):
        with self.connect() as db:
            db.execute("INSERT INTO media VALUES (?, ?, ?, ?)",
                       (token, str(path.resolve()), kind, json.dumps(data, ensure_ascii=False)))

    def update_media(self,token,data):
        with self.connect() as db:
            db.execute("UPDATE media SET data=? WHERE id=?",(json.dumps(data,ensure_ascii=False),token))

    def media(self, token, kind):
        with self.connect() as db:
            row = db.execute("SELECT path, data FROM media WHERE id=? AND kind=?", (token, kind)).fetchone()
        if row and Path(row[0]).is_file():
            return Path(row[0]), json.loads(row[1])
        return None

    def put_project(self, token, name, state):
        modified = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(state, ensure_ascii=False)
        if len(payload) > 1_500_000:
            raise ValueError("O estado deste projeto é grande demais.")
        with self.connect() as db:
            db.execute("""INSERT INTO projects VALUES (?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name, modified=excluded.modified, data=excluded.data""",
                       (token, name, modified, payload))

    def recent_projects(self):
        with self.connect() as db:
            rows = db.execute("SELECT id, name, modified, data FROM projects ORDER BY modified DESC LIMIT 100").fetchall()
        return [{"id": token, "name": name, "modified": modified, "platform":json.loads(state).get("platform")} for token,name,modified,state in rows]

    def project(self, token):
        with self.connect() as db:
            row = db.execute("SELECT data FROM projects WHERE id=?", (token,)).fetchone()
        return json.loads(row[0]) if row else None

    def preferences(self):
        with self.connect() as db:
            row = db.execute("SELECT data, secret FROM preferences WHERE id=1").fetchone()
        data = json.loads(row[0]) if row else {}
        return {**DEFAULTS,**data,"automation":{**AUTOMATION,**data.get("automation",{})},"has_key":bool(row and row[1])}

    def update_preferences(self, data, new_key=None, clear=False):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT secret FROM preferences WHERE id=1").fetchone()
            secret = row[0] if row else None
            if clear:
                secret = None
            elif new_key:
                secret = base64.b64encode(dpapi(new_key.encode("utf-8"), True)).decode("ascii")
            db.execute("INSERT OR REPLACE INTO preferences VALUES (1, ?, ?)",
                       (json.dumps(data, ensure_ascii=False), secret))
        return {**data, "has_key": bool(secret)}

    def api_key(self):
        with self.connect() as db:
            row = db.execute("SELECT secret FROM preferences WHERE id=1").fetchone()
        return dpapi(base64.b64decode(row[0]), False).decode("utf-8") if row and row[0] else None


def slug(text):
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:48].strip("-") or "corte"


def add_brand(graph, video, audio, size, fps, duration, brand, assets):
    """Monta a abertura, o corte e o encerramento em uma única codificação."""
    width, height = size
    from fractions import Fraction
    rate = str(Fraction(fps))
    parts = [name for name in ("intro", "content", "outro") if name == "content" or name in assets]
    music = assets.get("music")
    needs_audio = bool(audio or music or any(assets[name]["audio"] for name in ("intro", "outro") if name in assets))
    normalize = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    total = duration
    if len(parts) > 1:
        for name in parts:
            if name == "content":
                v, a, length = video, audio, duration
                fit = "setsar=1"
            else:
                asset = assets[name]
                v, a, length = f"{asset['input']}:v", f"{asset['input']}:a" if asset["audio"] else None, asset["duration"]
                total += length
                fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1:flags=lanczos,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")
            graph.append(f"[{v}]{fit},fps={rate},format=yuv420p,setpts=PTS-STARTPTS[brandv{name}]")
            if needs_audio:
                chain = f"[{a}]{normalize},apad" if a else "anullsrc=r=48000:cl=stereo"
                graph.append(f"{chain},atrim=duration={length:.6f},asetpts=PTS-STARTPTS[branda{name}]")
        combined = "".join(f"[brandv{name}]" + (f"[branda{name}]" if needs_audio else "") for name in parts)
        graph.append(f"{combined}concat=n={len(parts)}:v=1:a={int(needs_audio)}[brandbase]"
                     + ("[brandaudio]" if needs_audio else ""))
        video, audio = "brandbase", "brandaudio" if needs_audio else None

    if music:
        gain = f"{brand.music_db}dB" if brand.music_db is not None else f"{brand.music_volume/100:.3f}"
        fade = min(brand.music_fade, total/2)
        fades = (f",afade=t=in:d={fade:.6f},afade=t=out:st={total-fade:.6f}:d={fade:.6f}"
                 if brand.music_db is not None and fade else "")
        graph.append(f"[{music['input']}:a]{normalize},volume={gain},apad=whole_dur={total:.6f},"
                     f"atrim=duration={total:.6f},asetpts=PTS-STARTPTS{fades}[brandmusic]")
        if audio:
            if brand.music_db is not None and brand.music_duck:
                graph.extend([
                    f"[{audio}]{normalize},asplit[brandmixsource][duckvoice]",
                    "[brandmusic][duckvoice]sidechaincompress=threshold=.025:ratio=8:attack=30:release=370[ducked]",
                ])
                backing = "ducked"
            else:
                graph.append(f"[{audio}]{normalize}[brandmixsource]")
                backing = "brandmusic"
            graph.append(f"[brandmixsource][{backing}]amix=inputs=2:duration=first:dropout_transition=0:"
                         "normalize=0,alimiter=limit=0.95:latency=1[brandmix]")
            audio = "brandmix"
        else:
            audio = "brandmusic"

    if "logo" in assets:
        logo = assets["logo"]["input"]
        pad = round(width * .038)
        max_width = round(width * brand.logo_size / 100)
        max_height = round(height * .19)
        side, row = brand.logo_position.split("-")
        x = pad if side == "left" else f"W-w-{pad}"
        y = pad if row == "top" else f"H-h-{pad}"
        graph.extend([
            f"[{logo}:v]scale={max_width}:{max_height}:force_original_aspect_ratio=decrease,"
            f"format=rgba,colorchannelmixer=aa={brand.opacity/100:.3f}[brandlogo]",
            f"[{video}][brandlogo]overlay=x={x}:y={y}:eof_action=repeat:repeatlast=1[logov]",
        ])
        video = "logov"
    if brand.progress:
        line = max(6, round(height * .006))
        graph.extend([
            f"color=c=0xD1FB65:s={width}x{line}:r={rate}[brandline]",
            f"[{video}][brandline]overlay=x='-w+w*clip(t/{total:.6f},0,1)':y=H-h:shortest=1[progressv]",
        ])
        video = "progressv"
    return ["-map", f"[{video}]", *(["-map", f"[{audio}]"] if audio else [])]


STOP = set("agora ainda assim aqui aquilo como coisa com cada demais desde isso isto mais muita muito nessa nesse naquele nosso onde para pela pelo porque pode pode quando quem sobre tem todo toda tudo uma umas vamos video voce você então tambem também mesmo melhor nesse dessa esse essa aqui aquele".split())
TAGS = {"shorts":"#Shorts", "reels":"#Reels", "tiktok":"#TikTok"}


def publication_local(title, text, platform):
    material = re.sub(r"\s+", " ", text).strip()
    first = re.split(r"(?<=[.!?])\s+", material, maxsplit=1)[0]
    headline = (title.strip() or first.rstrip(".") or "Melhores momentos do vídeo")[:95].strip()
    excerpt = material or "Um trecho preparado no Hookcut."
    summary = (excerpt[:417].rsplit(" ",1)[0] + "…") if len(excerpt) > 420 else excerpt
    tokens = re.findall(r"[^\W\d_]{5,}", material.casefold(), flags=re.UNICODE)
    candidates = Counter(word for word in tokens if word not in STOP)
    tags = [TAGS[platform]]
    for word,_ in candidates.most_common(4):
        tag = "#" + slug(word).replace("-","")
        if tag.lower() not in {existing.lower() for existing in tags}:
            tags.append(tag)
    if len(tags) == 1:
        tags.append("#Cortes")
    return {"title": headline, "description": summary, "hashtags": tags, "source": "local"}


def structured_openai(key, instructions, data, name, schema, tokens=1500):
    if not key:
        raise ValueError("Salve uma chave OpenAI em Configurações ou use o modo local.")
    body = {
        "model": "gpt-4.1-mini", "store": False,
        "instructions": instructions,
        "input": json.dumps(data, ensure_ascii=False),
        "max_output_tokens": tokens,
        "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
    }
    request = Request("https://api.openai.com/v1/responses",
                      data=json.dumps(body).encode("utf-8"),
                      headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=40) as response:
            result = json.load(response)
    except HTTPError as error:
        if error.code in {401,403}:
            raise ValueError("A OpenAI recusou a chave. Confira Configurações.") from error
        if error.code == 429:
            raise ValueError("A OpenAI informou limite ou saldo insuficiente. O modo local continua disponível.") from error
        raise ValueError("A OpenAI não conseguiu gerar o resultado. Use o modo local ou tente novamente.") from error
    except (URLError, TimeoutError) as error:
        raise ValueError("Não foi possível conectar à OpenAI. Confira a internet ou use o modo local.") from error
    for item in result.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                return json.loads(content["text"])
    raise ValueError("A OpenAI não retornou um resultado utilizável. Tente novamente ou use o modo local.")
