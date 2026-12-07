"""Seleciona trechos usando frases completas, ritmo, pausas e sinais no texto."""

from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from math import ceil, floor, log1p, sqrt
import re
import subprocess
import unicodedata

END = re.compile(r"""[.!?]+["'”’)]*$""")
ABBREVIATION = re.compile(r"\b(?:sr|sra|dr|dra|prof|etc|ex|p\. ex)\.$", re.I)
CUES = (
    ("Dado surpreendente", r"\b(?:\d+(?:[.,]\d+)?\s*(?:%|mil|milhao|milhoes|vezes)|estatistica|pesquisa mostrou)"),
    ("Gancho explicativo", r"\b(?:como|por que|porque|o que acontece|o segredo|voce sabia|presta atencao)\b"),
    ("Sinal de história", r"\b(?:um dia|quando eu|naquela epoca|foi ai|lembro|aconteceu|de repente)\b"),
    ("Sinal de emoção", r"\b(?:emocao|surpres[ao]|incrivel|medo|chor[oa]i?|impressionante|revoltad[oa])\b"),
    ("Sinal de humor", r"\b(?:risos|engracad[oa]|piada|hilari[oa]|caiu na risada)\b"),
    ("Sinal de debate", r"\b(?:polemica|discordo|controvers[oa]|ninguem fala|precisamos falar|mito)\b"),
)
FILLER_START = re.compile(r"^(?:e|mas|entao|tambem|ai|por isso|dai)\b")
STOPWORDS = set("a o e os as um uma de da do das dos em na no nas nos para por que com se eu ele ela voce".split())


def normalize(text):
    return "".join(
        char for char in unicodedata.normalize("NFKD", text.lower())
        if not unicodedata.combining(char)
    )


def finish_sentence(text):
    return END.search(text) and not ABBREVIATION.search(text)


def sentences(segments):
    pieces = []
    current = []
    start = previous_end = last_time = 0
    opening_pause = 0
    weak = set("a o as os um uma uns umas e ou que de da do das dos pra para por em no na nas nos se um com porque".split())

    def close(end):
        sentence = re.sub(r"\s+([,.!?;:])", r"\1", " ".join(current))
        if end > start:
            pieces.append((start,end,sentence,opening_pause))
        current.clear()

    for phrase in segments:
        words = phrase.get("words") or []
        # Uma frase corrigida mantém os limites da fala original.
        tokens = words if words and not phrase.get("edited") else [phrase]
        for token in tokens:
            fragment = token["text"].strip()
            if not fragment:
                continue
            if current and len(current) >= 5:
                gap = token["start"] - last_time
                last_word = normalize(current[-1]).strip(" ,.;:!?")
                next_words = normalize(fragment).split()
                next_word = next_words[0].strip(" ,.;:!?") if next_words else ""
                if ((gap >= .4)
                        and last_word not in weak and next_word not in weak):
                    close(last_time)
                    previous_end = last_time
            if not current:
                start = token["start"]
                opening_pause = max(0,start-previous_end)
            current.append(fragment)
            last_time = token["end"]
            if finish_sentence(fragment):
                close(last_time)
                previous_end = last_time
    return pieces

def audio_energy(executable, path, job):
    """Calcula a energia RMS a cada segundo em PCM mono de baixa taxa."""
    args = [executable, "-v", "error", "-nostdin", "-i", str(path),
            "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "2000", "-f", "s16le", "pipe:1"]
    energy = []
    try:
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            job["process"] = process
            if job["cancel"].is_set():
                process.terminate()
            while block := process.stdout.read(4000):
                values = array("h", block[:len(block) // 2 * 2])
                if values:
                    energy.append(sqrt(sum(value * value for value in values) / len(values)))
            if process.wait():
                return []
    except OSError:
        return []
    finally:
        job.pop("process", None)
    return energy


def shorten(text, limit):
    if len(text) <= limit:
        return text
    head = text[:limit - 1]
    return (head.rsplit(" ", 1)[0] if " " in head else head).rstrip(",;: ") + "…"


def duration_overlap(first, second):
    start, end = first
    other_start, other_end = second
    overlap = max(0, min(end, other_end) - max(start, other_start))
    return overlap / max(0.01, min(end - start, other_end - other_start))


TOPIC_STOP = STOPWORDS | set("""
abandono agora agorao ainda algo algum alguma ali ambos aquela aquele aqui assim bem bom cada cara certo coisa
coisas comigo como consigo contigo demais depois desde disse disso disto dizer dois durante ela elas eles
embora enquanto entao entendi entre era eram essa essas esse esses esta estao estava estar estou faz fazer
feito fiquem fosse foram forma gente grande isso isto isso ja jogo la lhe lugar mais mano mesma mesmo menos
meu minha momento muita muito nada nao naquele naquele nessa nesse ninguem nos nossa nosso numero oba olha
onde outro ouvir painel parece parte passa pelo pela pessoal pode poderiam poderia porque ponto precisa
primeiro proprio pro qual quando quem quero saber sabe segundo seja sendo sempre sente ser sera sim sobre
soma sua suas ta tal talvez tambem teve tipo toda todas todo todos tudo uma umas vem verdade vez vezes video
videos voce voces vou vamos vai vao valor ver visto fala falou falando maneira opinião opiniao hoje aqui
rapaziada galera serio literal literalmente beleza tranquilo realmente inclusive exemplo justo pra tras pouco nem quer
sao digo mim ganhar ganha sempre sentir entende imagine pensar pensa teria tivesse disseram dever deixa demais
""".split())
OPINION = re.compile(r"\b(?:ra[sz][oa]s?|discord\w*|superestimad[oa]s?|subestimad[oa]s?|melhor|pior|problema|critica|"
                     r"engano|frustr\w*|esperava|decep\w*|exager\w*|promess\w*|absurd\w*)\b")
ANTICIPATION = re.compile(r"\b(?:trailer|lancamento|vazament\w*|rumor\w*|teoria|previsao|revela\w*|"
                          r"spoiler|novidade|confirm\w*|anunci\w*|surpreend\w*)\b")
CTA = re.compile(r"\b(?:se inscrev\w*|deixa o like|ativa o sininho|seja bem vindo|link na descricao|"
                 r"segue no instagram|salve galera|ate o proximo|vale[u] galera)\b")


META_OPEN = re.compile(r"^(?:eu queria (?:falar|comentar)|eu vou falar|antes de comecar|fala galera|"
                       r"(?:ta|tudo) bem[.!?]|na minha opiniao[,. ]+eu acho|por exemplo[,.?!])")
STRONG_TOPICS = (
    (r"\bred dead\b", "Comparação com Red Dead"),
    (r"\b(?:breaking bad|walter white)\b", "Comparação com Breaking Bad"),
    (r"\b(?:gta (?:5|v|4|iv)|cyberpunk|death strand\w*)\b", "Comparação entre jogos"),
    (r"\b(?:missao|missoes) secundarias?\b", "Missões secundárias"),

    (r"\b(?:escolhas?|decisoes?)\b", "Escolhas do jogador"),
    (r"\bmundo aberto\b", "Mundo aberto"),
    (r"\b(?:desenvolver|desenvolvimento) (?:mais |melhor )?(?:um |o |os |a |as )?personage", "Desenvolvimento de personagens"),
    (r"\b(?:protagonistas?|protagonismo)\b", "Protagonismo"),
    (r"\b(?:trailer|trailers|teaser)\b", "Trailer"),
    (r"\b(?:lancamento|estreia)\b", "Lançamento"),
    (r"\b(?:rockstar)\b", "Rockstar"),
    (r"\b(?:personagen?s? (?:sao |ser |e )?ra[sz][oa]s?|pessoa ra[sz]a)\b", "Personagens rasos"),
)

def topic_words(text):
    clean = re.sub(r"\braz([oa]s?)\b", r"ras\1", normalize(text))
    return [word for word in re.findall(r"\b[\w]+\b", clean)
            if (len(word) >= 3 and word not in TOPIC_STOP and not word.isdecimal())]


def spellings(title, phrases):
    labels = {}
    for source in [title, *(phrase[2] for phrase in phrases)]:
        for text in re.findall(r"[^\W\d_][\w]+", source, flags=re.UNICODE):
            key = normalize(text)
            if key not in labels or text.isupper():
                labels[key] = text if source == title or text.isupper() else text.lower()
    return labels


def topic_label(keys, labels, plain):
    words = [labels.get(key,key) for key in keys[:3]]
    if "gta" in keys and re.search(r"\bgta\s+(?:6|vi)\b", plain):
        words = [re.sub(r"^gta$", "GTA 6", word, flags=re.I) for word in words]
    guess = next((label for pattern,label in STRONG_TOPICS if re.search(pattern,plain)), "")
    if guess:
        words = [word for word in words if normalize(word) not in normalize(guess).split()]
        return " · ".join([guess, *words[:2]])
    return " · ".join(words)


def hook_title(topic, opener, details, reasons):
    # Use the actual spoken hook as the headline, avoiding formulaic titles.
    answer=re.sub(r"\s+"," ",opener).strip(" \t\r\n.,;:!?—–-")
    answer=re.sub(r"^(?:(?:cara|mano|então|tipo|bom|olha)[, ]+)+", "", answer, flags=re.I)
    if not answer:
        answer=re.sub(r"\s+"," ",details).strip(" \t\r\n.,;:!?—–-")
    if not answer:
        answer="O detalhe que muda o trecho"
    if len(answer)>68:
        clause=re.split(r"[,;:—–]",answer,maxsplit=1)[0].strip()
        answer=clause if 18<=len(clause)<=68 else " ".join(answer.split()[:9]).rstrip(".,;:")
    return answer[0].upper()+answer[1:]

def sentence_summary(text):
    line = re.sub(r"\s+", " ", text).strip()
    if not line:
        return ""
    line = line[0].upper() + line[1:]
    return line if line.endswith((".", "!", "?", "…")) else line + "."


MAX_CUT_SECONDS = 70

def suggest(segments, duration, minimum, maximum, count, excluded, energy=(), title="", scene_points=(), on_pick=None, ideal=40):
    minimum = max(15, minimum)
    maximum = min(MAX_CUT_SECONDS, maximum)
    phrases = sentences(segments)
    if not phrases:
        return []
    ends = [phrase[1] for phrase in phrases]
    average = sum(energy) / len(energy) if energy else 0
    energy_sum = [0]
    for value in energy:
        energy_sum.append(energy_sum[-1] + value)
    words_by_phrase = [Counter(topic_words(phrase[2])) for phrase in phrases]
    documents = Counter(word for words in words_by_phrase for word in words)
    title_words = set(topic_words(title))
    labels = spellings(title, phrases)
    goal = min(maximum, max(minimum, ideal))
    candidates = []
    excluded_intervals = []
    for key in excluded:
        start, end = (int(value) / 100 for value in key.split("-"))
        excluded_intervals.append((start, end))

    for first, (start, _, opener, pause) in enumerate(phrases):
        if first and not finish_sentence(phrases[first-1][2]) and pause < .4:
            continue
        stop = bisect_right(ends, start + maximum, lo=first)
        terms = Counter()
        opening = normalize(opener)
        for last in range(first, stop):
            terms.update(words_by_phrase[last])
            if not finish_sentence(phrases[last][2]) and not (last+1 < len(phrases) and phrases[last+1][3] >= .4):
                continue
            end = min(duration, ceil(ends[last] * 100) / 100)
            begin = max(0, floor(start * 100) / 100)
            length = round(end - begin, 4)
            if not minimum <= length <= maximum:
                continue
            key = f"{round(begin * 100)}-{round(end * 100)}"
            if key in excluded or any(begin < prior[1] and prior[0] < end for prior in excluded_intervals):
                continue
            selection = phrases[first:last + 1]
            full_text = " ".join(phrase[2] for phrase in selection)
            plain = normalize(full_text)
            word_count = len(re.findall(r"\b\w+\b", plain))
            if word_count < 7:
                continue

            if len(words_by_phrase[first]) < 3 or META_OPEN.search(opening):
                continue
            score = 36 - (10 if begin < 2 else 0) - min(12, abs(length - goal) * .31) - max(0, length - 55) * .65
            reasons = []
            if not FILLER_START.search(opening):
                score += 6
                reasons.append("Abertura direta")
            if "?" in opener:
                score += 10
                reasons.append("Começa com uma pergunta")
            matched_title = title_words & terms.keys()
            if matched_title:
                bonus = min(19, 3 * len(matched_title) + 5 * len(title_words & words_by_phrase[first].keys()))
                score += bonus
                reasons.append("Desenvolve um tema central do vídeo")
            if OPINION.search(plain):
                score += 10 if OPINION.search(opening) else 6
                reasons.append("Opinião forte ou ponto de conflito")
            if ANTICIPATION.search(plain):
                score += 7 if ANTICIPATION.search(opening) else 4
                reasons.append("Novidade, revelação ou expectativa")
            cue_bonus = 0
            for label, pattern in CUES:
                if re.search(pattern, opening):
                    cue_bonus += 6
                    reasons.append(label)
                elif re.search(pattern, plain):
                    cue_bonus += 2
                    reasons.append(label)
            score += min(13, cue_bonus)
            if CTA.search(opening):
                score -= 20
                reasons.append("Abertura com chamada de canal")
            elif CTA.search(plain):
                score -= 8
            if pause >= .32 and first:
                score += min(8, pause * 5)
                reasons.append("Pausa antes da abertura")
            density=word_count/length
            if 1.35 <= density <= 3.6:
                score += 4
                reasons.append(f"Densidade de fala de {density:.1f} palavras/s")
            lo = min(floor(begin), len(energy))
            hi = min(ceil(end), len(energy))
            if average and hi > lo and (energy_sum[hi] - energy_sum[lo]) / (hi - lo) > average * 1.15:
                score += 5
                reasons.append("Pico de intensidade no áudio")

            # Cenas próximas do gancho e variedade visual pesam sem premiar cortes em excesso.
            if scene_points:
                lead = bisect_right(scene_points, begin+1.7) - bisect_left(scene_points,begin-.4)
                transitions = bisect_left(scene_points,end) - bisect_left(scene_points,begin)
                if lead:
                    score += 6
                    reasons.append("Mudança de cena perto da abertura")
                elif transitions:
                    score += min(5,transitions*1.8)
                    reasons.append("Mudanças de cena no trecho")
            def importance(word):
                # Termos repetidos no trecho e menos comuns no resto do vídeo revelam subtemas.
                specificity = 1 + min(3., log1p(len(phrases) / (1 + documents[word])))
                return (log1p(terms[word]) * specificity + (2.2 if word in title_words else 0)
                        + (.65 if word in words_by_phrase[first] else 0))

            informative = sorted(terms, key=lambda word:(-importance(word),word))[:8]
            if len(informative) < 3:
                continue
            theme_keys = [word for word in informative if terms[word] > 1 or word in title_words]
            theme_keys = (theme_keys + [word for word in informative if word not in theme_keys])[:5]
            if informative:
                coherence = sum(terms[word] >= 2 for word in informative[:5])
                score += min(7, coherence * 1.7)
            details = selection[1:] or selection
            summary = max(details, key=lambda phrase: len(set(topic_words(phrase[2])) & set(informative)) * 2
                          + min(6,len(set(topic_words(phrase[2])))))
            theme=topic_label(theme_keys,labels,plain)
            headline=hook_title(theme,opener,summary[2],reasons)
            if len(headline.split()) > 8:
                subject=theme.split(" · ")[0].strip()
                headline=f"O que está em jogo em {subject}?" if 0 < len(subject.split()) <= 2 else "O que muda com essa decisão?"
            if not reasons:
                reasons.append("Fecha em fim de frase ou pausa")
            candidates.append({
                "id":key,"start":begin,"end":end,"duration":length,
                "title":headline,"summary":sentence_summary(summary[2]),
                "topic":theme,
                "score":round(min(89,max(38,50+(score-58)*1.05))),"reasons":reasons[:8], "_rank":score,
                "_terms":frozenset(theme_keys),
            })

    def similarity(first, second):
        common = first & second
        return len(common) / max(1, min(len(first),len(second)))

    chosen = []
    pool = sorted(candidates, key=lambda item: (-item["_rank"], abs(item["duration"] - goal), item["start"]))[:1800]
    while pool and len(chosen) < count:
        def priority(candidate):
            similarity_penalty = max((similarity(candidate["_terms"], item["_terms"]) for item in chosen), default=0)
            proximity = max((max(0,1-abs(candidate["start"]-item["start"])/240) for item in chosen), default=0)
            same_topic = sum(bool(candidate["topic"]) and candidate["topic"].split(" · ")[0] == item["topic"].split(" · ")[0]
                             for item in chosen)
            return candidate["_rank"] - 14 * similarity_penalty - 17 * proximity - min(26, same_topic*15)
        best = max(pool, key=priority)
        span = (best["start"], best["end"])
        chosen.append(best)
        if on_pick:
            on_pick(best)
        pool = [candidate for candidate in pool if candidate is not best and
                (candidate["end"] <= span[0] or candidate["start"] >= span[1])]
    for item in chosen:
        item.pop("_terms")
        item.pop("_rank")
    return chosen
