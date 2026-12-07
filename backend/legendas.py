"""Tempos das legendas e saída de texto para ASS e SRT."""

from difflib import SequenceMatcher
import re
import unicodedata

FONTS = ("Montserrat", "Arial", "Segoe UI", "Verdana", "Tahoma", "Impact", "Georgia")
BASE_STYLE = {
    "font": "Montserrat", "size": 62, "color": "#ffffff", "highlight": "#d1fb65",
    "keyword_color": "#ffda83", "outline_color": "#121715", "outline": 4, "shadow": 3, "position": 84,
    "bold": True, "uppercase": False,
}
PRESETS = {
    "clean": ("Montserrat", {}),
    "yellow": ("Amarelo bold", {"font": "Impact", "size": 70, "highlight": "#ffd340", "outline": 6, "uppercase": True}),
    "neon": ("Neon", {"font": "Verdana", "size": 55, "highlight": "#44ffee", "outline_color": "#321152", "outline": 5, "shadow": 5}),
    "minimal": ("Minimalista", {"font": "Segoe UI", "size": 50, "highlight": "#bce7d5", "outline": 1, "shadow": 2, "bold": False}),
    "karaoke": ("Karaokê", {"font": "Tahoma", "size": 62, "highlight": "#76f2ff", "outline": 5, "position": 89}),
    "contrast": ("Alto contraste", {"font": "Arial", "size": 67, "color": "#f7f7f7", "highlight": "#ff9c55", "outline": 8, "shadow": 0}),
    "pink": ("Pop rosa", {"font": "Arial", "size": 61, "highlight": "#ff95c9", "outline_color": "#461333", "outline": 5, "shadow": 5}),
    "editorial": ("Editorial", {"font": "Georgia", "size": 58, "color": "#ffeccf", "highlight": "#ffb469", "outline": 2, "shadow": 4, "bold": False, "position": 80}),
}
EMOJI_RULES = (
    (r"\b(?:amei|amor|adoro|querido|coracao)\b", "❤"),
    (r"\b(?:incrivel|fantastico|sucesso|parabens|conquista)\b", "★"),
    (r"\b(?:atencao|rapido|choque|energia|explosao|fogo)\b", "⚡"),
    (r"\b(?:cafe|cha|cafezinho)\b", "☕"),
    (r"\b(?:ideia|dica|segredo|truque)\b", "✦"),
    (r"\b(?:sol|amanhecer|luz|ensolarado)\b", "☀"),
)


def lexical(text):
    simplified = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in simplified if char.isalnum() or char.isspace()).strip()


def raw_word(text, start, end):
    return {"text": text.strip(), "start": round(start, 4), "end": round(end, 4)}


def distribute(parts, start, end):
    weight = [max(2, len(lexical(part))) for part in parts]
    total = sum(weight)
    elapsed = 0
    result = []
    for part, units in zip(parts, weight):
        before = elapsed
        elapsed += units
        result.append(raw_word(part, start + (end-start) * before / total,
                               start + (end-start) * elapsed / total))
    return result


def timed_words(segment):
    original = [word for word in segment.get("words", []) if word["text"].strip() and word["end"] > word["start"]]
    tokens = re.findall(r"\S+", segment["text"])
    if not tokens:
        return []
    if not original:
        return distribute(tokens, segment["start"], segment["end"])
    if not segment.get("edited"):
        return [raw_word(word["text"], word["start"], word["end"]) for word in original]
    matcher = SequenceMatcher(
        None, [lexical(word["text"]) for word in original], [lexical(token) for token in tokens], autojunk=False
    )
    result = []
    for action, lo, hi, left, right in matcher.get_opcodes():
        if action == "equal":
            for old, token in zip(original[lo:hi], tokens[left:right]):
                result.append(raw_word(token, old["start"], old["end"]))
        elif action != "delete":
            if lo < hi:
                start, end = original[lo]["start"], original[hi-1]["end"]
            else:
                start = original[lo-1]["end"] if lo else segment["start"]
                end = original[lo]["start"] if lo < len(original) else segment["end"]
                if end-start < .03:
                    # Uma inserção sem pausa disponível compartilha uma pequena parte da palavra vizinha.
                    if lo < len(original):
                        end = original[lo]["start"] + min(.16, (original[lo]["end"]-original[lo]["start"])*.4)
                        start = original[lo]["start"]
                    else:
                        end = original[-1]["end"]
                        start = end - min(.16, (end-original[-1]["start"])*.4)
            result.extend(distribute(tokens[left:right], start, end))
    for previous, current in zip(result, result[1:]):
        if previous["end"] > current["start"]:
            midpoint = max(previous["start"], min(current["end"], (previous["end"] + current["start"]) / 2))
            previous["end"] = current["start"] = round(midpoint, 4)
    return [word for word in result if word["end"] > word["start"]]


def emoji_for(words):
    text = " ".join(lexical(word["text"]) for word in words)
    return next((symbol for pattern, symbol in EMOJI_RULES if re.search(pattern, text)), "")


def cue(words, index):
    return {"start": words[0]["start"], "end": words[-1]["end"], "words": words,
            "segment": index, "emoji": emoji_for(words)}


COMMON_PT = {"voce":"você","voces":"vocês","vc":"você","vcs":"vocês","nao":"não",
             "tbm":"também","tambem":"também","ne":"né","ta":"tá","pq":"porque"}
KEYWORD_CUE = re.compile(r"(segredo|risco|histor|mudan|escolh|protagon|conflit|interess|surpreen|"
                         r"controvers|impact|incrivel|novidade|melhor|pior|problema|sucesso)")
KEYWORD_SKIP = set("aquele aqueles aquela aquelas realmente exatamente simplesmente basicamente provavelmente"
                   " ultimamente principalmente geralmente normalmente praticamente completamente praticamente"
                   " porque embora alguma algumas algum alguns mesmo mesma nossos nosso agora quando".split())

def correct_pt(text):
    def replace(match):
        token=match[0]
        revised=COMMON_PT.get(token.lower())
        if not revised:
            return token
        if token.isupper():
            return revised.upper()
        return revised.capitalize() if token[0].isupper() else revised
    return re.sub(r"\b[^\W\d_]+\b",replace,text,flags=re.UNICODE)

def emphasize(words):
    choices=[]
    for index,word in enumerate(words):
        text=word["text"].strip(".,!?;:")
        key=lexical(text)
        if not key or key in KEYWORD_SKIP:
            continue
        rank=(4 if KEYWORD_CUE.search(key) else 0)+(3 if index and text[0].isupper() and len(text)>2 else 0)
        rank+=(2 if len(key)>=7 else 0)+(2 if any(char.isdecimal() for char in key) else 0)
        if rank>=2:
            choices.append((-rank,index))
    for _,index in sorted(choices)[:max(1,len(words)//3)]:
        words[index]["keyword"]=True

def caption_cues(segments, keywords=True, corrections=True):
    cues = []
    for index, segment in enumerate(segments):
        current = []
        for word in timed_words(segment):
            if corrections and not segment.get("edited"):
                word["text"]=correct_pt(word["text"])
            if current and (len(current) >= 5 or len(" ".join(item["text"] for item in current)) + len(word["text"]) > 41
                            or word["start"] - current[-1]["end"] > .33
                            or word["end"] - current[0]["start"] > 3.2):
                cues.append(cue(current, index))
                current = []
            current.append(word)
        if current:
            cues.append(cue(current, index))
    if keywords:
        for item in cues:
            emphasize(item["words"])
    cues.sort(key=lambda item: item["start"])
    for previous, following in zip(cues, cues[1:]):
        previous["end"] = min(previous["end"], following["start"])
    return [item for item in cues if item["end"] - item["start"] > .015]


def group_seam_cues(cues):
    result = []
    for item in cues:
        words = item["words"]
        while words:
            size = 2 if len(words) == 4 else 3
            result.append(cue(words[:size], item["segment"]))
            words = words[size:]
    return result


def slice_cues(cues, kept, timeline=None):
    if timeline is None:
        from edicao import time_map
        timeline, _ = time_map(kept)
    result = []
    cursor = 0
    for row in timeline:
        left,right,offset = row["start"],row["end"],row["output"]
        while cursor < len(cues) and cues[cursor]["end"] <= left:
            cursor += 1
        index = cursor
        while index < len(cues) and cues[index]["start"] < right:
            source = cues[index]
            words = []
            for word in source["words"]:
                start = max(word["start"], left, source["start"])
                end = min(word["end"], right, source["end"])
                if end - start >= .025 and end - start > (word["end"]-word["start"])*.5 - .0001:
                    words.append({**raw_word(word["text"], offset + start-left, offset + end-left),
                                  "keyword":word.get("keyword",False)})
            if words:
                result.append(cue(words, source["segment"]))
            index += 1
    return result


def timestamp(seconds, ass=False):
    resolution = 100 if ass else 1000
    units = max(0, round(seconds * resolution))
    whole, fraction = divmod(units, resolution)
    minutes, sec = divmod(whole, 60)
    hour, minute = divmod(minutes, 60)
    if ass:
        return f"{hour}:{minute:02d}:{sec:02d}.{fraction:02d}"
    return f"{hour:02d}:{minute:02d}:{sec:02d},{fraction:03d}"


def srt_text(cues, emojis=False):
    entries = []
    for index, item in enumerate(cues, 1):
        words = " ".join(word["text"] for word in item["words"])
        if emojis and item["emoji"]:
            words += " " + item["emoji"]
        entries.append(f"{index}\n{timestamp(item['start'])} --> {timestamp(item['end'])}\n{words}\n")
    return "\n".join(entries)


def ass_color(hex_color):
    return hex_color[5:7] + hex_color[3:5] + hex_color[1:3]


def safe_ass(text):
    return text.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝", "\n": " ", "\r": " "}))


def ass_text(cues, style, width, height):
    font = style["font"]
    color = ass_color(style["color"])
    outline_color = ass_color(style["outline_color"])
    accent = ass_color(style["highlight"])
    keyword = ass_color(style.get("keyword_color",BASE_STYLE["keyword_color"]))
    x = style.get("x")
    y = style.get("y")
    center = width * (x if x is not None else 50) / 100
    box = width * style.get("box_width",87) / 100
    left = max(0, round(center-box/2))
    right = max(0, round(width-center-box/2))
    alignment = 5 if style.get("seam") or y is not None else 2
    vertical = y if y is not None else style["position"]
    anchor = f"{{\\an{alignment}\\pos({round(center)},{round(height*vertical/100)})}}"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{font},{style['size']},&H00{color},&H00{accent},&H00{outline_color},&H90000000,"
        f"{-1 if style['bold'] else 0},0,0,0,100,100,0,0,1,{style['outline']},{style['shadow']},2,{left},{right},0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for item in cues:
        words = item["words"]
        for index, active in enumerate(words):
            start = max(item["start"], active["start"])
            end = min(item["end"], words[index+1]["start"]) if index+1 < len(words) else item["end"]
            if end <= start or timestamp(start, True) == timestamp(end, True):
                continue
            text = []
            for number, word in enumerate(words):
                content = word["text"].upper() if style["uppercase"] else word["text"]
                if style.get("my_style"):
                    content = content.lower()
                    scale = 110 if number == index else 100
                    text.append(f"{{\\fscx{scale}\\fscy{scale}}}" + safe_ass(content))
                    continue
                ink=accent if number==index else keyword if word.get("keyword") else color
                text.append(f"{{\\1c&H{ink}&}}" + safe_ass(content))
            if style["emoji"] and item["emoji"]:
                text.append(f"{{\\fnSegoe UI Symbol\\1c&H{accent}&}}" + item["emoji"])
            lines.append(
                f"Dialogue: 0,{timestamp(start, True)},{timestamp(end, True)},Caption,,0,0,0,,{anchor}{' '.join(text)}"
            )
    return "\n".join(lines) + "\n"
