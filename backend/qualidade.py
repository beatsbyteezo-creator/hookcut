"""Diagnóstico dos encoders, análise de cenas e ampliação opcional."""

from fractions import Fraction
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess

AUTOMATION = {
    "transcribe": True, "suggest": True, "scenes": True, "ai": True,
    "faces": True, "karaoke": True, "keywords": True, "corrections": True,
    "publication": True, "silence": True, "fillers": True, "notify": True,
}
TOOLS = Path(__file__).resolve().parent / "modelos" / "realesrgan"
AUDIO_NORM = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
DISPLAY_SIZE = (1080, 1920)
QUALITY_SPECS = {
    "fast": {"label":"Rápido","crf":18,"cpu":"medium","gpu":"p5","cq":19,"rate":12.},
    "balanced": {"label":"Alta","crf":17,"cpu":"medium","gpu":"p6","cq":17,"rate":16.},
    "high": {"label":"Máxima","crf":16,"cpu":"slow","gpu":"p7","cq":16,"rate":20.},
}


def encoder_args(quality, encoder):
    spec = QUALITY_SPECS[quality]
    rate = int(spec["rate"])
    bitrate = f"{rate}M"
    limits = ["-b:v", bitrate, "-minrate", bitrate, "-maxrate", bitrate,
              "-bufsize", f"{2 * rate}M"]
    if encoder == "nvenc":
        return ["-c:v", "h264_nvenc", "-preset", spec["gpu"], "-tune", "hq",
                "-rc", "cbr", *limits, "-rc-lookahead", "20", "-spatial-aq", "1",
                "-temporal-aq", "1", "-bf", "3", "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", spec["cpu"], *limits,
            "-x264-params", "nal-hrd=cbr", "-profile:v", "high"]


@lru_cache(maxsize=4)
def has_nvenc(ffmpeg):
    try:
        result = subprocess.run(
            [ffmpeg,"-v","error","-f","lavfi","-i","color=size=1080x1920:rate=30","-frames:v","1",
             *encoder_args("balanced","nvenc"),"-f","null","-"],
            capture_output=True,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return result.returncode == 0
    except (OSError,subprocess.TimeoutExpired):
        return False


def gpu_failure(text):
    lower = text.lower()
    return "nvenc" in lower or "cuda" in lower or "encodepicture" in lower


def inspect_streams(ffprobe,path):
    args = [ffprobe,"-v","error","-show_entries",
            "stream=codec_type,width,height,avg_frame_rate,r_frame_rate,start_time,duration,sample_rate:stream_side_data=rotation:format=duration,bit_rate,start_time",
            "-of","json",str(path)]
    result = subprocess.run(args,capture_output=True,text=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("Não consegui ler os dados do vídeo.")
    data=json.loads(result.stdout)
    streams=data.get("streams",[])
    video=next((stream for stream in streams if stream.get("codec_type")=="video"),None)
    if not video:
        raise ValueError("O arquivo não tem faixa de vídeo.")
    duration=float(data.get("format",{}).get("duration") or 0)
    if not 0 < duration < float("inf"):
        raise ValueError("O arquivo não contém um vídeo com duração válida.")
    width,height=int(video["width"]),int(video["height"])
    if any(abs(item.get("rotation",0))%180==90 for item in video.get("side_data_list",[])):
        width,height=height,width
    rate=Fraction(30)
    for key in ("r_frame_rate","avg_frame_rate"):
        try:
            candidate=Fraction(video.get(key) or "0")
        except (ValueError,ZeroDivisionError):
            continue
        if 1<=candidate<=240:
            rate=candidate
            break
    stream_timing = {item["codec_type"]: {name: item.get(name) for name in
                     ("start_time", "duration", "sample_rate", "avg_frame_rate", "r_frame_rate")}
                     for item in streams if item.get("codec_type") in {"audio","video"}}
    return {"stream_timing":stream_timing,"format_start":data.get("format",{}).get("start_time"),
            "duration":duration,"fps":float(rate),"fps_ratio":f"{rate.numerator}/{rate.denominator}",
            "width":width,"height":height,"resolution":f"{width} × {height}",
            "bitrate":int(data.get("format",{}).get("bit_rate") or 0),
            "audio":any(stream.get("codec_type")=="audio" for stream in streams)}


def scenes(ffmpeg,path,job):
    points=[]
    args=[ffmpeg,"-hide_banner","-nostdin","-loglevel","info","-i",str(path),"-an",
          "-vf","fps=4,scale=320:-2:flags=fast_bilinear,select='gt(scene,0.30)',showinfo",
          "-f","null","-"]
    try:
        with subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                              text=True,encoding="utf-8",errors="replace",
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            job["process"]=process
            if job["cancel"].is_set():
                process.terminate()
            for line in process.stderr:
                if "showinfo" in line and (match := re.search(r"pts_time:([0-9.]+)",line)):
                    points.append(float(match[1]))
            if job["cancel"].is_set():
                raise RuntimeError("Análise cancelada.")
            if process.wait():
                return []
    except OSError:
        return []
    finally:
        job.pop("process",None)
    return points


def realesrgan_binary():
    if not TOOLS.is_dir():
        return None
    for executable in TOOLS.rglob("realesrgan-ncnn-vulkan.exe"):
        if (executable.parent/"models"/"realesrgan-x4plus.param").is_file():
            return executable
    return None


def run_stage(args,job,cwd=None):
    with subprocess.Popen(args,cwd=cwd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                          text=True,encoding="utf-8",errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        job["process"]=process
        try:
            if job["cancel"].is_set():
                process.terminate()
            _,detail=process.communicate()
            if job["cancel"].is_set():
                raise RuntimeError("Exportação cancelada.")
            if process.returncode:
                raise RuntimeError(detail.strip()[-1000:] or "Não foi possível ampliar as imagens.")
        finally:
            job.pop("process",None)


def upscale_frames(ffmpeg,binary,folder,source,start,duration,fps,job):
    original=folder/"entrada"
    filtered=folder/"ampliado"
    original.mkdir()
    filtered.mkdir()
    args=[ffmpeg,"-v","error","-nostdin","-ss",str(start),"-t",str(duration),"-i",str(source),
          "-map","0:v:0","-an","-vf",
          "scale=w='min(iw,640)':h='min(ih,640)':force_original_aspect_ratio=decrease:"
          "force_divisible_by=2:flags=lanczos,setsar=1",
          "-r",fps,"-threads","1",str(original/"%08d.png")]
    run_stage(args,job)
    if not any(original.glob("*.png")):
        raise RuntimeError("O trecho não contém quadros suficientes para ampliar.")
    try:
        run_stage([str(binary),"-i",str(original),"-o",str(filtered),"-m",str(binary.parent/"models"),
                   "-n","realesrgan-x4plus","-s","4","-f","png","-t","200"],job,binary.parent)
    except RuntimeError as error:
        if job["cancel"].is_set():
            raise
        raise RuntimeError("O Real-ESRGAN não conseguiu processar o trecho. Confira o driver Vulkan ou desligue a ampliação com IA.") from error
    expected=len(list(original.glob("*.png")))
    if len(list(filtered.glob("*.png")))!=expected:
        raise RuntimeError("O Real-ESRGAN não devolveu todos os quadros.")
    return filtered/"%08d.png"
