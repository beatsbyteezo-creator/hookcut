import subprocess


def music_features(executable, path):
    import numpy as np

    rate = 8000
    result = subprocess.run(
        [executable, "-v", "error", "-nostdin", "-i", str(path), "-t", "180",
         "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "pipe:1"],
        capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    signal = np.frombuffer(result.stdout, dtype="<f4")
    if result.returncode or len(signal) < rate:
        return {"mood": "calma/informativa", "bpm": None, "energy": 0, "brightness": 0, "peak": 0}
    frames = signal[:len(signal)//320*320].reshape(-1, 320)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    energy = float(np.mean(rms))
    onsets = np.maximum(0, np.diff(rms))
    onsets = onsets - np.mean(onsets)
    lags = range(8, 27)
    strengths = [float(np.dot(onsets[lag:],onsets[:-lag])/(len(onsets)-lag))
                 for lag in lags if lag < len(onsets)]
    bpm = round(1500 / (8 + max(range(len(strengths)), key=strengths.__getitem__))) if strengths and max(strengths)>0 else None
    spectrum = np.abs(np.fft.rfft(frames*np.hanning(320),axis=1))
    brightness = float(spectrum[:,42:].sum() / max(1.,spectrum.sum()))
    averages = np.convolve(rms,np.full(125,1/125),mode="valid") if len(rms) >= 125 else rms
    peak = round(float(np.argmax(averages))*.04,1)
    if energy < .06:
        mood = "calma/informativa"
    elif bpm and bpm >= 125:
        mood = "animada/engraçada" if brightness > .09 else "tensa/séria"
    elif energy > .19:
        mood = "épica"
    else:
        mood = "emocionante" if brightness > .1 else "tensa/séria"
    return {"mood":mood,"bpm":bpm,"energy":round(energy,3),"brightness":round(brightness,3),"peak":peak}


from functools import lru_cache


@lru_cache(maxsize=1)
def clip_model():
    try:
        import torch
        from transformers import CLIPModel, CLIPProcessor
    except ImportError as error:
        raise RuntimeError("Instale o motor CLIP nas configurações.") from error

    source = "openai/clip-vit-base-patch32"
    model = CLIPModel.from_pretrained(source).eval()
    return torch, model, CLIPProcessor.from_pretrained(source)


def rank_visual(objects, descriptions):
    try:
        from PIL import Image
    except ImportError as error:
        raise RuntimeError("Instale o motor CLIP nas configurações.") from error
    from io import BytesIO

    torch, model, processor = clip_model()
    images = [Image.open(BytesIO(content)).convert("RGB") for content in objects]
    input_data = processor(text=descriptions,images=images,padding=True,truncation=True,return_tensors="pt")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        with torch.inference_mode():
            logits = model.to(device)(**input_data.to(device)).logits_per_text
    except (RuntimeError, OSError):
        if device == "cpu":
            raise
        with torch.inference_mode():
            logits = model.to("cpu")(**input_data.to("cpu")).logits_per_text
        device="cpu"
    return {"ranks":logits.argsort(dim=1,descending=True).cpu().tolist(),"device":device}
