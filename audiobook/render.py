#!/usr/bin/env python3
"""Render a chapter segment file to one MP3 with a cast of Kokoro and Chatterbox voices.

Run with the Chatterbox venv, which also has Kokoro:
    ~/.venvs/chatterbox/bin/python render.py casts/xeras-contract.json segments/xera-ch01-beat1.json out.mp3

Segment file: a JSON list of {"v": voice, "t": text, "p": pause_ms_after, "ex"/"cfg"/"speed": overrides}.
Each rendered segment is cached by its text and settings, so a re-render only redoes changed lines.
"""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

SR = 24000
HERE = Path(__file__).parent
CACHE = HERE / "cache"
REF_TEXT = ("The road north was long, and the rain had not stopped for three days. "
            "We will rest here tonight, and tomorrow we will see what the river has left us.")

_kokoro, _chatterbox = {}, None


def kokoro(text, voice, speed):
    """Synthesize text with a Kokoro voice."""
    from kokoro import KPipeline
    pipe = _kokoro.setdefault(voice[0], KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M"))
    return np.concatenate([a for _, _, a in pipe(text, voice=voice, speed=speed)])


def chatterbox(text, ref, ex, cfg, seed):
    """Synthesize text with Chatterbox, cloned from a reference clip."""
    global _chatterbox
    if _chatterbox is None:
        from chatterbox.tts import ChatterboxTTS
        _chatterbox = ChatterboxTTS.from_pretrained(device="mps" if torch.backends.mps.is_available() else "cpu")
    torch.manual_seed(seed)
    wav = _chatterbox.generate(text, audio_prompt_path=str(ref), exaggeration=ex, cfg_weight=cfg)
    return wav.squeeze(0).numpy()


def ffmpeg_filter(audio, af):
    """Run audio through an ffmpeg filter chain."""
    out = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-",
         "-af", af, "-f", "f32le", "-ar", str(SR), "-ac", "1", "-"],
        input=audio.astype(np.float32).tobytes(), capture_output=True, check=True)
    return np.frombuffer(out.stdout, dtype=np.float32)


def edge_silence(audio, db=-40):
    """Return the silent samples at the start and the end of a clip (10 ms frames, relative to the peak)."""
    frame = SR // 100
    n = audio.size // frame
    rms = np.sqrt(np.mean(audio[:n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = np.flatnonzero(20 * np.log10(rms / (rms.max() + 1e-12)) > db)
    if loud.size == 0:
        return 0, 0
    return loud[0] * frame, audio.size - (loud[-1] + 1) * frame


def chime():
    """Two-note chime that opens a System window."""
    t1, t2 = np.arange(int(SR * 0.18)) / SR, np.arange(int(SR * 0.45)) / SR
    a = np.sin(2 * np.pi * 1319 * t1) * np.linspace(1, 0.2, t1.size)
    b = np.sin(2 * np.pi * 1760 * t2) * np.exp(-t2 * 7)
    return ffmpeg_filter(np.concatenate([a, b]) * 0.3, "aecho=0.8:0.6:60:0.3")


def ref_path(voice, cfg):
    """Return the Chatterbox reference clip; make it from a Kokoro voice the first time."""
    if "ref" in cfg:
        return HERE / cfg["ref"]
    path = HERE / "voices" / "kokoro-refs" / f"{cfg['ref_kokoro']}.wav"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(path, kokoro(REF_TEXT, cfg["ref_kokoro"], 1.0), SR)
    return path


def cache_entry(seg, cast):
    """Return the resolved voice settings, cache key and cache path of a segment."""
    cfg = {**cast[seg["v"]], **{k: seg[k] for k in ("ex", "cfg", "speed") if k in seg}}
    ctx = [seg.get("pre", ""), seg.get("post", "")]
    key = hashlib.sha1(json.dumps([seg["t"], cfg] + (ctx if any(ctx) else []), sort_keys=True).encode()).hexdigest()[:16]
    return cfg, key, CACHE / f"{key}.wav"


def trim(audio, margin=0.03):
    """Cut the silence at both ends of a clip, so the pause in the segment file is the real pause."""
    lead, trail = edge_silence(audio)
    m = int(SR * margin)
    return audio[max(lead - m, 0):audio.size - max(trail - m, 0)]


def letters(s):
    """Lower-case letters only, for a loose text match that forgives spelling of names."""
    return "".join(c for c in s.lower() if c.isalpha())


def heard(audio):
    """Transcribe a clip with Whisper."""
    import librosa
    import mlx_whisper
    a16 = librosa.resample(audio.astype(np.float32), orig_sr=SR, target_sr=16000)
    return mlx_whisper.transcribe(a16, path_or_hf_repo="mlx-community/whisper-small-mlx")["text"]


def best_take(seg, cfg, key, tries=5):
    """Generate Chatterbox takes until one has the right words and a sane length; else keep the best one."""
    import difflib
    max_s = 2.0 + 0.12 * len(seg["t"])
    best, best_score = None, -1.0
    for attempt in range(tries):
        take = trim(chatterbox(seg["t"], ref_path(seg["v"], cfg), cfg.get("ex", 0.5), cfg.get("cfg", 0.5),
                               int(key[:8], 16) + attempt))
        match = difflib.SequenceMatcher(None, letters(seg["t"]), letters(heard(take))).ratio()
        too_long = take.size / SR > max_s
        if len(seg["t"].split()) <= 3 and not too_long:
            match = max(match, 0.75)  # Whisper mishears short lines with names or homophones (Kael threw / Kale through)
        score = match - (0.5 if too_long else 0)
        if score > best_score:
            best, best_score = take, score
        if score >= 0.75:
            break
        print(f"  retry {attempt + 1}: match {match:.2f}, {take.size / SR:.1f}s", flush=True)
    if best_score < 0.75:
        print(f"  WARN: best take only scored {best_score:.2f}; check this line", flush=True)
    return best


def extract(seg, cast):
    """Render the line inside its full quote (pre + t + post), then cut out the part for this segment.

    A short line such as "Boxcars." gets the emotion of the whole quote this way. The cut goes at the
    pause nearest to where the text says the part starts and ends.
    """
    pre, post = seg.get("pre", ""), seg.get("post", "")
    full = " ".join(s for s in (pre, seg["t"], post) if s)
    take = render({k: v for k, v in seg.items() if k not in ("pre", "post", "t")} | {"t": full}, cast)
    gaps = pauses(take)

    def cut_at(frac):
        target = frac * take.size
        return min(gaps, key=lambda g: abs(g - target)) if gaps else int(target)

    start = cut_at(len(pre) / len(full)) if pre else 0
    end = cut_at((len(full) - len(post)) / len(full)) if post else take.size
    return trim(take[start:end])


def pauses(audio, db=-35, min_ms=80):
    """Return the centre sample of each pause inside a clip."""
    frame = SR // 100
    n = audio.size // frame
    rms = np.sqrt(np.mean(audio[:n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    quiet = 20 * np.log10(rms / (rms.max() + 1e-12)) < db
    out, run = [], 0
    for i, q in enumerate(np.append(quiet, False)):
        if q:
            run += 1
        else:
            if run * 10 >= min_ms:
                out.append((i - run // 2) * frame)
            run = 0
    return out


def render(seg, cast):
    """Render one segment, from the cache when the text and settings did not change."""
    cfg, key, path = cache_entry(seg, cast)
    if path.exists():
        return sf.read(path, dtype="float32")[0]
    if seg.get("pre") or seg.get("post"):
        audio = extract(seg, cast)
    elif cfg["engine"] == "kokoro" and cfg.get("split_ms"):
        # System windows: each field after a period or colon is its own phrase, with a clear gap.
        gap = np.zeros(int(SR * cfg["split_ms"] / 1000), dtype=np.float32)
        fields = [f.strip() for f in re.split(r"[.:]", seg["t"]) if f.strip()]
        audio = np.concatenate([x for f in fields for x in (trim(kokoro(f + ".", cfg["voice"], cfg.get("speed", 1.0))), gap)][:-1])
    elif cfg["engine"] == "kokoro":
        audio = trim(kokoro(seg["t"], cfg["voice"], cfg.get("speed", 1.0)))
    else:
        audio = best_take(seg, cfg, key)
    if "fx" in cfg:
        audio = ffmpeg_filter(audio, cfg["fx"])
    if cfg.get("chime"):
        audio = np.concatenate([chime(), np.zeros(int(SR * 0.2)), audio])
    CACHE.mkdir(exist_ok=True)
    sf.write(path, audio, SR)
    return audio


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cast", type=Path)
    ap.add_argument("segments", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    cast, segments = json.loads(args.cast.read_text()), json.loads(args.segments.read_text())
    parts = []
    for i, seg in enumerate(segments, 1):
        print(f"[{i}/{len(segments)}] {seg['v']}: {seg['t'][:60]}", flush=True)
        parts += [render(seg, cast), np.zeros(int(SR * seg.get("p", 400) / 1000), dtype=np.float32)]
    wav = args.out.with_suffix(".wav")
    sf.write(wav, np.concatenate(parts), SR)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "160k", str(args.out)], check=True)
    wav.unlink()
    print("wrote", args.out)


if __name__ == "__main__":
    main()
