from fractions import Fraction
"""Análise de áudio e montagem não destrutiva do corte."""

from array import array
from bisect import bisect_right
from math import ceil, floor, hypot, sqrt
from pathlib import Path
from statistics import median
import re
import subprocess

BIN = .05
SAMPLES = 200
MIN_KEEP = .12
MAX_JOIN = 180


def scan_audio(ffmpeg, path, job, duration):
    args = [ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
            "-vn", "-af", "aresample=4000:async=1:first_pts=0", "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1"]
    levels = []
    try:
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            job["process"] = process
            if job["cancel"].is_set():
                process.terminate()
            while block := process.stdout.read(SAMPLES * 2):
                samples = array("h", block[:len(block) // 2 * 2])
                if samples:
                    levels.append(sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768)
                    if len(levels) % 100 == 0:
                        job["progress"] = min(.99, len(levels) * BIN / duration)
            if job["cancel"].is_set():
                raise RuntimeError("Análise de áudio interrompida.")
            return levels if process.wait() == 0 else []
    finally:
        job.pop("process", None)


def waveform(levels, duration):
    count = 1600
    if not levels:
        return []
    bins = []
    for index in range(count):
        first = floor(index * duration / count / BIN)
        last = max(first + 1, ceil((index + 1) * duration / count / BIN))
        bins.append(max(levels[first:last], default=0))
    peak = max(bins, default=0)
    return [round(sqrt(value / peak), 3) for value in bins] if peak else [0] * count


def silence_ranges(levels, start, end, db, minimum):
    threshold = 10 ** (db / 20)
    candidate = None
    for index in range(max(0, floor(start / BIN)), min(len(levels), ceil(end / BIN)) + 1):
        time = min(end, index * BIN)
        if index < len(levels) and time < end and levels[index] <= threshold:
            if candidate is None:
                candidate = max(start, time)
        elif candidate is not None:
            if time - candidate >= minimum:
                yield candidate + .08, time - .08, "silêncio"
            candidate = None
    if candidate is not None and end - candidate >= minimum and end <= (len(levels) + 1) * BIN:
        yield candidate + .08, end - .08, "silêncio"


def filler_ranges(segments, gap):
    # Só remove vícios isolados por pausas. Um “é” ligando duas palavras fica no corte.
    words = [word for segment in segments for word in segment.get("words", [])]
    for index, word in enumerate(words):
        text = re.sub(r"[^\w]", "", word["text"].lower())
        if text not in {"é", "tipo", "né"}:
            continue
        start, end = word["start"], word["end"]
        if not .07 <= end - start <= .95:
            continue
        before = start - words[index - 1]["end"] if index else start
        after = words[index + 1]["start"] - end if index + 1 < len(words) else gap
        if min(before, after) >= gap:
            yield max(0, start - .015), end + .02, "vício"


def merge_ranges(ranges, start, end):
    merged = []
    for left, right, kind in sorted(ranges):
        left, right = max(start, left), min(end, right)
        if right - left < .055:
            continue
        if merged and merged[-1]["end"] + .025 >= left:
            previous = merged[-1]
            previous["end"] = max(right, previous["end"])
            if kind not in previous["kinds"]:
                previous["kinds"].append(kind)
        else:
            merged.append({"start": left, "end": right, "kinds": [kind]})
    return merged


def keep_ranges(start, end, removed):
    cursor = start
    kept = []
    for span in removed:
        if span["start"] - cursor >= MIN_KEEP:
            kept.append((cursor, span["start"]))
        cursor = span["end"]
    if end - cursor >= MIN_KEEP:
        kept.append((cursor, end))
    return kept


def zoom_ranges(levels, kept):
    picks = []
    for left, right in kept:
        first, last = max(0, ceil(left / BIN)), min(len(levels), floor(right / BIN))
        if last - first < 18:
            continue
        voice = sorted(value for value in levels[first:last] if value >= .008)
        if not voice:
            continue
        baseline = voice[len(voice) // 2]
        for index in range(first + 4, last - 12, 4):
            center = index * BIN
            loudness = sum(levels[index:index + 5]) / 5
            ratio = loudness / max(.012, baseline)
            if ratio >= 1.48:
                picks.append((ratio, center, min(center + .85, right)))
    selected = []
    for _, left, right in sorted(picks, key=lambda pick: (-pick[0], pick[1])):
        if all(abs(left - previous["start"]) >= 3.2 for previous in selected):
            selected.append({"start": left, "end": right})
            if len(selected) == 8:
                break
    return sorted(selected, key=lambda pulse: pulse["start"])


def edit_plan(levels, segments, start, end, options):
    proposed = []
    if options.silence and levels:
        protected = sorted((max(start, word["start"]-.05), min(end,word["end"]+.05))
                           for segment in segments for word in segment.get("words", [])
                           if word["end"]>start and word["start"]<end)
        for left, right, reason in silence_ranges(levels, start, end, options.silence_db, options.silence_min):
            cursor = left
            for word_start, word_end in protected:
                if word_end <= cursor:
                    continue
                if word_start >= right:
                    break
                if word_start-cursor >= .12:
                    proposed.append((cursor,word_start,reason))
                cursor=max(cursor,word_end)
            if right-cursor >= .12:
                proposed.append((cursor,right,reason))
    if options.fillers:
        proposed.extend(filler_ranges(segments, options.filler_gap))
    removed = merge_ranges(proposed, start, end)
    kept = keep_ranges(start, end, removed) if removed else [(start, end)]
    # Um intervalo curto entre duas remoções também precisa aparecer na prévia.
    if removed and kept:
        removed = []
        cursor = start
        for left, right in kept + [(end, end)]:
            if left > cursor:
                source = [kind for lo, hi, kind in proposed if hi > cursor and lo < left]
                removed.append({"start": cursor, "end": left, "kinds": sorted(set(source))})
            cursor = right
    if sum(right - left for left, right in kept) < min(.22, end - start):
        removed, kept = [], [(start, end)]
    return {
        "removed": removed, "kept": kept, "has_audio": bool(levels),
        "zoom_intensity": options.zoom_intensity,
        "zooms": zoom_ranges(levels, kept) if options.zoom else [],
        "duration": sum(right - left for left, right in kept),
    }


def time_map(kept, rate=None):
    """The edit decision list in source and output seconds, snapped once to CFR."""
    ratio = Fraction(rate) if rate else None
    timeline = []
    cursor = Fraction(0)
    for start, end in kept:
        if ratio:
            start = Fraction(round(Fraction(str(start))*ratio), 1)/ratio
            end = Fraction(round(Fraction(str(end))*ratio), 1)/ratio
        else:
            start, end = Fraction(str(start)), Fraction(str(end))
        if end > start:
            timeline.append({"start": float(start), "end": float(end), "output": float(cursor)})
            cursor += end-start
    return timeline, float(cursor)


def filter_graph(plan, options, start, frame, size, fps, layout="center", tracking=(), gameplay=False, subtitles="", decorate=None, audio_input=0, gameplay_input=1, sharpen="", facecam=None, seam=None, broll=(), background_audio=False, background_volume=.15):
    """Concatena intervalos preservados e aplica os efeitos ao relógio do resultado."""
    kept = plan["kept"]
    has_audio = plan["has_audio"]
    if len(kept) > MAX_JOIN:
        raise ValueError("Há muitas remoções neste intervalo. Encurte o trecho ou aumente a tolerância de silêncio.")
    count = len(kept)
    rate = str(Fraction(fps))
    rate_value = float(Fraction(rate))
    graph = [f"[0:v]fps={rate}:start_time=0[clockv]"]
    background_audio_labels=[]
    if has_audio:
        graph.append(f"[{audio_input}:a]aresample=48000:async=1:first_pts=0,apad=whole_dur={kept[-1][1]:.9f}[clocka]")
    if count > 1:
        graph.append(f"[clockv]split={count}" + "".join(f"[v{i}]" for i in range(count)))
        if has_audio:
            graph.append(f"[clocka]asplit={count}" + "".join(f"[a{i}]" for i in range(count)))
    for i, (left, right) in enumerate(kept):
        v = f"v{i}" if count > 1 else "clockv"
        first = round((left-start)*rate_value)
        last = round((right-start)*rate_value)
        graph.append(f"[{v}]trim=start_frame={first}:end_frame={last},setpts=PTS-STARTPTS[vc{i}]")
        if has_audio:
            a = f"a{i}" if count > 1 else "clocka"
            graph.append(f"[{a}]atrim=start={left:.9f}:end={right:.9f},asetpts=PTS-STARTPTS[ac{i}]")
    if count > 1:
        graph.append("".join(f"[vc{i}]" for i in range(count))+f"concat=n={count}:v=1:a=0[joinedv]")
        if has_audio:
            graph.append("".join(f"[ac{i}]" for i in range(count))+f"concat=n={count}:v=0:a=1[joineda]")
        video_label, audio_label = "joinedv", "joineda"
    else:
        video_label, audio_label = "vc0", "ac0"
    graph.append(f"[{video_label}]settb=AVTB,setpts=N/(({rate})*TB)[editclock]")
    video_label = "editclock"
    source_audio_label=audio_label

    zoom = ""
    if plan["zooms"]:
        # O zoompan usa uma saída CFR para manter o mesmo número de quadros por segundo.
        rate = str(Fraction(fps))
        clock = 0.
        windows = []
        for left, right in kept:
            for pulse in plan["zooms"]:
                if left <= pulse["start"] < right:
                    lo = clock + pulse["start"] - left
                    hi = clock + min(pulse["end"], right) - left
                    windows.append(f"between(on/({rate}),{lo:.5f},{hi:.5f})")
            clock += right - left
        width, height = size
        zoom = (f",fps={rate},zoompan=z='1+{plan.get('zoom_intensity',13)/100:.2f}*min(1,{' + '.join(windows)})'"
                f":x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={width}x{height}:fps={rate}")
    if broll:
        width, height = size
        rate = str(Fraction(fps))
        top = round(height*seam[0]/200)*2 - round(seam[1]*height/1920/4)*2
        lower = height-top
        elapsed = sum(entry[2] for entry in broll)
        tail = max(0,plan["duration"]-elapsed)
        if tail > 1/rate_value:
            last = broll[-1]
            broll = [*broll[:-1], (*last[:2], last[2] + tail, *last[3:])]
        overlap = min(.18,min(entry[2] for entry in broll)/2) if len(broll)>1 else 0
        for index, entry in enumerate(broll):
            input_index, offset, length, still = entry[:4]
            has_scene_audio=bool(entry[4]) if len(entry)>4 else False
            source_length=max(.08,float(entry[5])) if len(entry)>5 else length
            padded = length + (overlap if index<len(broll)-1 else 0)
            if still:
                source_length=padded
            effect = (f",zoompan=z='min(zoom+0.0009,1.12)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':"
                      f"d=1:s={width}x{lower}:fps={rate},") if still else ","
            source=f"{input_index}:v" if isinstance(input_index,int) else input_index
            blur="boxblur=14:2,eq=brightness=-.12," if source=="brollfallback" else "eq=brightness=-.02:contrast=1.03,"
            loop_video=(f"loop=loop=-1:size={max(1,ceil(source_length*rate_value))}:start=0," if not still and source_length+1/rate_value<padded else "")
            graph.append(f"[{source}]trim=start={offset:.6f}:duration={source_length:.6f},setpts=PTS-STARTPTS,"
                         f"{cover(width,lower)}{effect}{blur}fps={rate},{loop_video}"
                         f"trim=duration={padded:.6f},"
                         f"setpts=PTS-STARTPTS,setsar=1,format=yuv420p,settb=AVTB[scene{index}]")
            if background_audio and source!="brollfallback":
                audio_label=f"backgroundaudio{index}"
                volume=max(0.,min(1.,float(background_volume)))
                if has_scene_audio and isinstance(input_index,int):
                    audio_loop=(f",aloop=loop=-1:size={max(1,ceil(source_length*48000))}:start=0" if source_length+1/rate_value<padded else "")
                    graph.append(f"[{input_index}:a]atrim=start={offset:.6f}:duration={source_length:.6f},asetpts=PTS-STARTPTS,aresample=48000{audio_loop},"
                                 f"volume={volume:.4f},apad=pad_dur={padded:.6f},atrim=duration={padded:.6f},"
                                 f"asetpts=PTS-STARTPTS[{audio_label}]")
                else:
                    graph.append(f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration={padded:.6f},"
                                 f"asetpts=PTS-STARTPTS[{audio_label}]")
                background_audio_labels.append(audio_label)
        previous="scene0"
        elapsed=broll[0][2]
        for index in range(1,len(broll)):
            label=f"brollmix{index}"
            graph.append(f"[{previous}][scene{index}]xfade=transition=fade:duration={overlap:.6f}:"
                         f"offset={elapsed:.6f}[{label}]")
            elapsed+=broll[index][2]
            previous=label
        graph.append(f"[{previous}]fps={rate},setpts=PTS-STARTPTS,setsar=1,format=yuv420p,settb=AVTB[brollv]")
        if background_audio_labels:
            audio_mix=background_audio_labels[0]
            for index,next_audio in enumerate(background_audio_labels[1:],1):
                mixed=f"backgroundaudiomix{index}"
                if overlap>0:
                    graph.append(f"[{audio_mix}][{next_audio}]acrossfade=d={overlap:.6f}:c1=tri:c2=tri[{mixed}]")
                else:
                    graph.append(f"[{audio_mix}][{next_audio}]concat=n=2:v=0:a=1[{mixed}]")
                audio_mix=mixed
            background_audio_labels=[audio_mix]
        gameplay, gameplay_input = True, "brollv"
    if layout != "center":
        arrange_layout(graph, video_label, layout, size, fps, plan["kept"], tracking, gameplay, gameplay_input, facecam, seam,
                       plan["duration"])
        video_label = "layoutv"
        frame = "null"
    graph.append(f"[{video_label}]{frame}{zoom}{sharpen}{subtitles},setsar=1,format=yuv420p[outv]")
    maps = ["-map", "[outv]"]
    output_audio=None
    if has_audio:
        filters = []
        if options.denoise:
            filters.append(f"afftdn=nr={options.denoise_strength}:tn=1")
        if options.normalize:
            filters.append("loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000")
        graph.append(f"[{source_audio_label}]" + (",".join(filters) or "anull") + "[outa]")
        output_audio="outa"
    if background_audio and gameplay and gameplay_input!="brollv" and isinstance(gameplay_input,int):
        volume=max(0.,min(1.,float(background_volume)))
        graph.append(f"[{gameplay_input}:a]atrim=duration={plan['duration']:.6f},asetpts=PTS-STARTPTS,"
                     f"aresample=48000,volume={volume:.4f},afade=t=in:st=0:d=.25,"
                     f"afade=t=out:st={max(0.,plan['duration']-.35):.6f}:d=.35[backgroundaudio0]")
        background_audio_labels.append("backgroundaudio0")
    if background_audio_labels:
        background_label=background_audio_labels[0]
        if output_audio:
            graph.append(f"[{background_label}][{output_audio}]sidechaincompress=threshold=.025:ratio=8:attack=18:release=280[duckedbackground]")
            graph.append(f"[{output_audio}][duckedbackground]amix=inputs=2:duration=first:normalize=0[audiofinal]")
            output_audio="audiofinal"
        else:
            output_audio=background_label
    if output_audio:
        maps.extend(["-map",f"[{output_audio}]"])
    if decorate:
        maps = decorate(graph, "outv", output_audio)
    return ["-filter_complex_threads", "2", "-filter_complex", ";".join(graph), *maps]

MAX_TRACK_SECONDS = 300
TRACK_RATE = 4
CENTER = (.5, .42, .28, .42, .72, .42)


def jpeg_frames(stream):
    pending = b""
    while block := stream.read(32768):
        pending += block
        while True:
            start = pending.find(b"\xff\xd8")
            end = pending.find(b"\xff\xd9", start + 2) if start >= 0 else -1
            if end < 0:
                break
            yield pending[start:end + 2]
            pending = pending[end + 2:]
        if len(pending) > 2_000_000:
            pending = pending[-2:]


def face_patches(gray, box, cv2):
    x, y, w, h = box
    face = gray[y:y+h, x:x+w]
    if not face.size:
        return None
    face = cv2.resize(face, (48, 48), interpolation=cv2.INTER_AREA)
    return face[27:43, 10:38], face[9:23, 10:38]


def face_detections(gray, classifier, profile, cv2):
    display = cv2.equalizeHist(gray)
    # Webcams de streamer podem virar rostos de 18–25 px após reduzir o quadro.
    boxes = list(classifier.detectMultiScale(display, 1.1, 5, minSize=(18, 18)))
    if not boxes:
        boxes = list(profile.detectMultiScale(display, 1.1, 5, minSize=(18, 18)))
        if not boxes:
            for x, y, w, h in profile.detectMultiScale(cv2.flip(display, 1), 1.1, 5, minSize=(18, 18)):
                boxes.append((gray.shape[1] - x - w, y, w, h))
    return sorted(boxes, key=lambda box: box[2] * box[3], reverse=True)[:4]


def update_faces(gray, boxes, previous, cv2):
    height, width = gray.shape
    for face in previous:
        face["missed"] += 1
    observed = []
    for box in boxes:
        x, y, w, h = map(int, box)
        cx, cy = (x + w / 2) / width, (y + h / 2) / height
        patch = face_patches(gray, (x, y, w, h), cv2)
        if patch is None:
            continue
        distance = lambda face: hypot(cx - face["x"], cy - face["y"])
        nearest = min(
            (face for face in previous if face["missed"] and distance(face) <= .20),
            key=distance, default=None,
        )
        if nearest is None:
            nearest = {"x": cx, "y": cy, "motion": 0.}
            previous.append(nearest)
        else:
            mouth, brow = patch
            old_mouth, old_brow = nearest["patch"]
            mouth_change = float(cv2.mean(cv2.absdiff(mouth, old_mouth))[0])
            whole_face_change = float(cv2.mean(cv2.absdiff(brow, old_brow))[0])
            activity = max(0., mouth_change - .72 * whole_face_change)
            nearest["motion"] = .62 * nearest["motion"] + .38 * activity
        nearest.update(x=cx, y=cy, size=w * h / (width * height), missed=0, patch=patch)
        observed.append(nearest)
    previous[:] = [face for face in previous if face["missed"] <= 3]
    return observed


def follow_faces(ffmpeg, path, start, end, job):
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise RuntimeError("O motor de rostos não está disponível. Rode instalar.bat.") from error

    root = Path(cv2.data.haarcascades)
    classifier = cv2.CascadeClassifier(str(root / "haarcascade_frontalface_default.xml"))
    profile = cv2.CascadeClassifier(str(root / "haarcascade_profileface.xml"))
    if classifier.empty() or profile.empty():
        raise RuntimeError("Classificadores de rosto indisponíveis. Rode instalar.bat.")
    args = [ffmpeg, "-v", "error", "-nostdin", "-ss", str(start), "-t", str(end-start), "-i", str(path),
            "-map", "0:v:0", "-an", "-vf",
            f"fps={TRACK_RATE},scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1",
            "-c:v", "mjpeg", "-threads", "1", "-q:v", "4", "-f", "image2pipe", "pipe:1"]
    points = []
    camera_samples = []
    visible_count = stable_count = 0
    smoothed = CENTER
    faces = []
    focus = challenger = None
    votes = 0
    try:
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            job["process"] = process
            if job["cancel"].is_set():
                process.terminate()
            for index, jpeg in enumerate(jpeg_frames(process.stdout)):
                gray = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                if gray is None:
                    continue
                observed = update_faces(gray, face_detections(gray, classifier, profile, cv2), faces, cv2)
                if gray.shape[1] >= 1.3 * gray.shape[0]:
                    # Webcams pequenas costumam ocupar menos de 0,1% da área do frame.
                    # Guardamos posição e tamanho para agrupar a mesma câmera ao longo do trecho.
                    camera_samples.append([(f["x"], f["y"], f["size"]) for f in observed
                                           if .00012 <= f["size"] <= .055 and
                                           (f["x"] < .40 or f["x"] > .60) and
                                           (f["y"] < .42 or f["y"] > .58)])
                visible_count = max(visible_count, len(observed))
                stable_count += bool(observed)
                if observed:
                    best = max(observed, key=lambda face: face["motion"] + 13 * face["size"])
                    if focus is None or not any(face is focus for face in faces):
                        focus, challenger, votes = best, None, 0
                    elif best is not focus and best["motion"] + 13 * best["size"] > focus["motion"] + 13 * focus["size"] + .6:
                        votes = votes + 1 if challenger is best else 1
                        challenger = best
                        if votes >= 3:
                            focus, challenger, votes = best, None, 0
                    else:
                        challenger, votes = None, 0
                if focus is not None and not any(face is focus for face in faces):
                    focus = None
                best_pair = sorted(sorted(faces, key=lambda face: (face["missed"], -face["size"]))[:2],
                                   key=lambda face: face["x"])
                left, right = (.28, .42), (.72, .42)
                if len(best_pair) == 2:
                    left = (best_pair[0]["x"], best_pair[0]["y"])
                    right = (best_pair[1]["x"], best_pair[1]["y"])
                elif best_pair:
                    face = best_pair[0]
                    if face["x"] < .5:
                        left = (face["x"], face["y"])
                    else:
                        right = (face["x"], face["y"])
                target = ((focus["x"], focus["y"]) if focus is not None else CENTER[:2]) + left + right
                smoothed = target if not points else tuple(old if abs(new-old)<.008 else old+.31*max(-.24,min(.24,new-old)) for old,new in zip(smoothed,target))
                time = min(end, start + index / TRACK_RATE)
                points.append([round(time, 4), *(round(value, 5) for value in smoothed)])
                job["progress"] = min(.99, (time-start) / (end-start))
            code = process.wait()
            if job["cancel"].is_set():
                raise RuntimeError("Análise de rostos interrompida.")
            if code or not points:
                raise RuntimeError("Não foi possível ler as imagens do trecho para analisar os rostos.")
    finally:
        job.pop("process", None)
    return {"points": points, "faces": visible_count, "coverage": round(stable_count / len(points), 2),
            "facecam": stable_facecam(camera_samples)}


def stable_facecam(samples):
    if not samples:
        return None
    candidates=[]
    # Testa primeiro os quatro cantos; uma webcam fixa reaparece no mesmo grupo
    # mesmo quando o Haar perde o rosto em alguns dos frames amostrados.
    for right in (False, True):
        for bottom in (False, True):
            cluster=[(x,y,size) for frame in samples for x,y,size in frame
                     if (x>.5)==right and (y>.5)==bottom]
            if len(cluster)<3:
                continue
            cx,cy,size=(median(axis) for axis in zip(*cluster))
            stable=sum(any(abs(x-cx)<.085 and abs(y-cy)<.10 for x,y,_ in frame)
                       for frame in samples)
            if stable<max(3,len(samples)*.20):
                continue
            # Face quadrada estimada em coordenadas normalizadas do frame 16:9.
            face_w=sqrt(size*9/16)
            face_h=sqrt(size*16/9)
            width=min(.62,max(.22,face_w*3.5))
            height=min(.62,max(.20,face_h*3.5))
            x=max(0,min(1-width,cx-width*(.66 if not right else .34)))
            y=max(0,min(1-height,cy-height*(.65 if not bottom else .35)))
            corner_distance=hypot(cx-(.04 if not right else .96),cy-(.04 if not bottom else .96))
            candidates.append((stable/len(samples),-corner_distance,[x,y,width,height]))
    if not candidates:
        return None
    return max(candidates,key=lambda item:(item[0],item[1]))[2]


def project_tracking(points, kept):
    if not points:
        return [[0., *CENTER]]
    times = [point[0] for point in points]
    def at(time):
        index = bisect_right(times, time)
        if index == 0:
            return points[0][1:]
        if index == len(points):
            return points[-1][1:]
        first, last = points[index-1], points[index]
        ratio = (time - first[0]) / (last[0] - first[0])
        return [a + ratio * (b-a) for a,b in zip(first[1:],last[1:])]
    result = []
    clock = 0.
    for left, right in kept:
        result.append([clock, *at(left)])
        for point in points[bisect_right(times,left):bisect_right(times,right)]:
            if point[0] < right:
                result.append([clock + point[0] - left, *point[1:]])
        clock += right-left
        # O quadro seguinte ao corte recebe a coordenada do próximo intervalo.
        if clock - result[-1][0] > .002:
            result.append([clock-.001, *at(right)])
    return result


def position_expr(points, axis):
    def expression(lo, hi):
        if hi - lo == 1:
            start, value = points[lo][0], points[lo][axis]
            if hi >= len(points):
                return f"{value:.5f}"
            finish, next_value = points[hi][0], points[hi][axis]
            if abs(next_value - value) < .00005:
                return f"{value:.5f}"
            slope = (next_value - value) / max(.0001, finish-start)
            return f"({value:.5f}+{slope:.5f}*clip(t-{start:.5f},0,{finish-start:.5f}))"
        middle = (hi+lo)//2
        return f"if(lt(t,{points[middle][0]:.5f}),{expression(lo,middle)},{expression(middle,hi)})"
    return expression(0,len(points))


def cover(width, height, x=".5", y=".5", anchor=".5"):
    return (f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2:reset_sar=1:flags=lanczos,"
            f"crop={width}:{height}:x='clip(iw*({x})-ow/2,0,iw-ow)'"
            f":y='clip(ih*({y})-oh*{anchor},0,ih-oh)',setsar=1")


def gameplay_without_camera(camera):
    x, y, width, height = camera
    regions = [(0, 0, x, 1), (x+width, 0, 1-x-width, 1),
               (0, 0, 1, y), (0, y+height, 1, 1-y-height)]
    return max(regions, key=lambda region: region[2] * region[3])


def arrange_layout(graph, label, layout, size, fps, kept, tracking, gameplay, gameplay_input, facecam=None, seam=None, duration=None):
    width,height = size
    rate = str(Fraction(fps))
    clip_duration = max(0.,float(duration if duration is not None else sum(right-left for left,right in kept)))
    if layout == "follow":
        points = project_tracking(tracking, kept)
        frame = cover(width,height,position_expr(points,1),position_expr(points,2),".40")
        graph.append(f"[{label}]{frame}[layoutv]")
        return
    if layout == "blur":
        graph.extend([
            f"[{label}]split=2[back][front]",
            f"[back]{cover(width,height)},boxblur=18:2[soft]",
            f"[front]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1:flags=lanczos[whole]",
            "[soft][whole]overlay=(W-w)/2:(H-h)/2:shortest=1[layoutv]",
        ])
        return
    top = (height//4)*2
    bottom = height-top
    if layout == "custom":
        ratio, softness = seam or (50,70)
        top = round(height*ratio/200)*2
        overlap = round(softness*height/1920/4)*4
        top_start = top-overlap//2
        top_end = top+overlap//2
        points = project_tracking(tracking, kept)
        graph.extend([
            f"[{label}]fps={rate},setpts=PTS-STARTPTS,split=2[customtop][custombase]",
            f"[customtop]{cover(width,top_end,position_expr(points,1),position_expr(points,2),'.36')},"
            f"setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[upper]",
        ])
        lower = "[custombase]"
        if gameplay:
            lower = ("[brollv]" if gameplay_input == "brollv" else
                     f"[{gameplay_input}:v]trim=duration={clip_duration:.6f},setpts=PTS-STARTPTS,fps={rate},")
        if gameplay:
            graph.append("[custombase]nullsink")
        soft = "" if gameplay else ",boxblur=14:2,eq=brightness=-.12"
        graph.append(f"{lower}{cover(width,height-top_start)}{soft},"
                     f"setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[lower]")
        if overlap:
            graph.extend([
                f"[lower]pad={width}:{height}:0:{top_start}[base]",
                f"[upper]format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*clip(({top_end}-Y)/{overlap},0,1)'[fade]",
                "[base]fps="+str(rate)+",setpts=PTS-STARTPTS,setsar=1,format=yuv420p,settb=AVTB[basecfr]",
                "[fade]fps="+str(rate)+",setpts=PTS-STARTPTS,setsar=1,format=yuva420p,settb=AVTB[fadecfr]",
                "[basecfr][fadecfr]overlay=0:0:shortest=1:eof_action=endall[layoutv]",
            ])
        else:
            graph.append("[upper][lower]vstack=inputs=2:shortest=1[layoutv]")
        return
    if layout == "streamer":
        x, y, cam_width, cam_height = facecam
        ratio,softness=seam or (50,70)
        top=round(height*ratio/200)*2
        overlap=round(softness*height/1920/4)*4
        top_start=top-overlap//2
        top_end=top+overlap//2
        lower=height-top_start
        game_x=".25" if x>.5 else ".75"
        game_source = "[game]"
        camera_source = "[camera]"
        if gameplay:
            camera_source = f"[{label}]"
            game_source = ("[brollv]" if gameplay_input == "brollv" else
                           f"[{gameplay_input}:v]trim=duration={clip_duration:.6f},setpts=PTS-STARTPTS,fps={rate},")
            game_x = ".5"
        else:
            gx, gy, gw, gh = gameplay_without_camera(facecam)
            graph.append(f"[{label}]split=2[camera][gamefull]")
            graph.append(
                f"[gamefull]crop=w='max(2,trunc(iw*{gw}/2)*2)':h='max(2,trunc(ih*{gh}/2)*2)':"
                f"x='ceil(iw*{gx}/2)*2':y='ceil(ih*{gy}/2)*2'[game]"
            )
            game_x = ".5"
        graph.extend([
            f"{camera_source}crop=w='iw*{cam_width}':h='ih*{cam_height}':"
            f"x='clip(iw*{x},0,iw-ow)':y='clip(ih*{y},0,ih-oh)',{cover(width,top_end)}"
            f",setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[streamtop]",
            f"{game_source}{cover(width,lower,game_x)},"
            f"setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[streamlower]",
            f"[streamlower]pad={width}:{height}:0:{top_start}[streambase]",
            f"[streamtop]format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
            f"a='255*clip(({top_end}-Y)/{max(1,overlap)},0,1)'[streamfade]",
            "[streambase][streamfade]overlay=0:0:shortest=1:eof_action=endall[layoutv]",
        ])
        return
    elif layout == "split":
        points = project_tracking(tracking, kept)
        graph.extend([
            f"[{label}]fps={rate},split=2[first][second]",
            f"[first]{cover(width,top,position_expr(points,3),position_expr(points,4),'.44')}[top]",
            f"[second]{cover(width,bottom,position_expr(points,5),position_expr(points,6),'.44')}[bottom]",
        ])
    elif gameplay:
        lower_input = ("[brollv]" if gameplay_input == "brollv" else
                       f"[{gameplay_input}:v]trim=duration={clip_duration:.6f},setpts=PTS-STARTPTS,fps={rate},")
        graph.extend([
            f"[{label}]fps={rate},setpts=PTS-STARTPTS,{cover(width,top)},"
            f"setsar=1,format=yuv420p,settb=AVTB[top]",
            f"{lower_input}{cover(width,bottom)},setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[bottom]",
        ])
    else:
        graph.extend([
            f"[{label}]fps={rate},split=2[upper][lower]",
            f"[upper]{cover(width,top)}[top]",
            f"[lower]{cover(width,bottom)},boxblur=14:2,eq=brightness=-.12[bottom]",
        ])
    graph.append("[top][bottom]vstack=inputs=2:shortest=1[layoutv]")
