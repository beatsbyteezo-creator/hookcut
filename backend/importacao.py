"""Validacao e opcoes comuns das importacoes de links."""

import ipaddress
import socket
from urllib.parse import urlsplit


def public_url(raw):
    try:
        address = urlsplit(raw.strip())
        if address.scheme not in {"https", "http"} or not address.hostname or address.username or address.password:
            raise ValueError()
        port = address.port or (443 if address.scheme == "https" else 80)
        if port not in {80, 443}:
            raise ValueError()
        addresses = socket.getaddrinfo(address.hostname, port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise ValueError()
    except (ValueError, OSError) as error:
        raise ValueError("Cole um link completo de um site público.") from error
    return address._replace(fragment="").geturl()


def platform_name(info, url):
    host = (urlsplit(url).hostname or "").lower()
    platforms = {
        "youtu.be":"YouTube", "youtube.com":"YouTube", "x.com":"X", "twitter.com":"X",
        "twitch.tv":"Twitch", "kick.com":"Kick", "tiktok.com":"TikTok",
        "instagram.com":"Instagram", "facebook.com":"Facebook", "fb.watch":"Facebook",
        "reddit.com":"Reddit", "redd.it":"Reddit", "vimeo.com":"Vimeo",
    }
    for domain, name in platforms.items():
        if host == domain or host.endswith("."+domain):
            return name
    return info.get("extractor_key") if info.get("extractor_key") not in (None,"Generic") else host


def downloader_error(error):
    message = str(error).lower()
    if "private" in message:
        return "Este vídeo é privado. Use um link ao qual você tem acesso."
    if any(word in message for word in ("login","sign in","cookies","log in")):
        return "Este vídeo exige login. Se você tiver acesso, habilite os cookies do navegador em Configurações."
    if any(word in message for word in ("removed","deleted","no longer","404")):
        return "O vídeo pode ter sido removido. Confira se o link ainda abre no site."
    if any(word in message for word in ("403","429","forbidden","cloudflare","blocked")):
        return "A plataforma bloqueou a solicitação. Tente atualizar o downloader em Configurações."
    if "unsupported url" in message:
        return "O downloader não reconheceu este link. Cole o endereço direto do vídeo."
    return "Não consegui abrir este vídeo. Confira o link ou tente Atualizar downloader em Configurações."


def chat_bins(lines):
    import json
    from collections import Counter

    bins = Counter()
    for line in lines:
        try:
            replay = json.loads(line)["replayChatItemAction"]
            start = max(0, int(replay["videoOffsetTimeMsec"])//5000)*5
            bins[start] += sum("addChatItemAction" in action for action in replay.get("actions", []))
        except (KeyError, ValueError, TypeError):
            continue
    return {time:count for time,count in bins.items() if count}


def score_chat(candidates, bins, origin=0):
    if not bins:
        return candidates
    mean = sum(bins.values())/len(bins)
    for clip in candidates:
        peak=max((count for time,count in bins.items()
                  if clip["start"]+origin-5<=time<=clip["end"]+origin),default=0)
        if peak>=max(5,mean*1.8):
            clip["score"]=min(99,clip["score"]+min(12,round(peak/mean*3)))
            clip["reasons"].insert(0,"Chat explodiu")
    return sorted(candidates,key=lambda clip:-clip["score"])

def imported_chat_bins(payload):
    from collections import Counter
    from math import isfinite

    entries = payload if isinstance(payload,list) else payload.get("comments",payload.get("messages",[])) if isinstance(payload,dict) else []
    bins = Counter()
    for entry in entries:
        if not isinstance(entry,dict):
            continue
        moment = next((entry[key] for key in ("content_offset_seconds","time_in_seconds","offset_seconds","seconds")
                       if key in entry),None)
        try:
            moment = float(moment)
            if isfinite(moment) and 0 <= moment < 7*86400:
                bins[int(moment)//5*5] += 1
        except (TypeError,ValueError):
            continue
    return dict(bins)


def download_worker():
    import json
    import sys
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import download_range_func

    def emit(data):
        print(json.dumps(data,ensure_ascii=True),flush=True)

    class Quiet:
        def debug(self,message): pass
        def warning(self,message): pass
        def error(self,message): pass

    def progress(item):
        total=item.get("total_bytes") or item.get("total_bytes_estimate")
        if total:
            emit({"phase":"download","progress":min(.98,item.get("downloaded_bytes",0)/total)})

    def postprocess(item):
        name=str(item.get("postprocessor") or "").lower()
        if "merger" in name:
            phase="merge"
        elif item.get("status")=="finished":
            phase="download-finalize"
        else:
            phase="download-finalize"
        emit({"phase":phase,"postprocessor":item.get("postprocessor"),"status":item.get("status")})

    address, options, times = json.load(sys.stdin)
    options.update(logger=Quiet(),progress_hooks=[progress],postprocessor_hooks=[postprocess])
    if times is not None:
        start,end=times
        options["download_ranges"]=download_range_func(None,[(start,end if end is not None else float("inf"))])
    try:
        with YoutubeDL(options) as downloader:
            info=downloader.extract_info(address,download=True)
            emit({"phase":"download-finalize"})
            fields=("title","channel","uploader","extractor_key","was_live")
            emit({"info":{**{key:info.get(key) for key in fields},"filename":downloader.prepare_filename(info)}})
    except Exception as error:
        emit({"error":str(error)})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(download_worker())
