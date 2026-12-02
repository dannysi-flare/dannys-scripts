#!/usr/bin/env python3
"""Measure each rendered segment: edge silence, speech rate, pitch range and a Whisper check of the words.

    ~/.venvs/chatterbox/bin/python analyze.py casts/xeras-contract.json segments/xera-ch01-beat1.json

Columns: start time in the final mix, voice, length, silence at the start/end of the clip (ms),
words per second, pitch spread in semitones (low = flat delivery), Whisper match (1.00 = exact), text.
"""
import argparse
import difflib
import json
import re
from pathlib import Path

import librosa
import mlx_whisper
import numpy as np
import soundfile as sf

from render import SR, cache_entry, edge_silence

FLAT_ST = 2.0  # pitch spread below this sounds monotone


def words(s):
    """Lower-case word list, for a loose text match."""
    return re.findall(r"[a-z']+", s.lower())


def pitch_spread(audio):
    """Standard deviation of the voiced pitch, in semitones."""
    f0, voiced, _ = librosa.pyin(audio, fmin=60, fmax=500, sr=SR)
    f0 = f0[voiced & ~np.isnan(f0)]
    return float(np.std(12 * np.log2(f0 / np.median(f0)))) if f0.size > 5 else 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cast", type=Path)
    ap.add_argument("segments", type=Path)
    args = ap.parse_args()
    cast, segments = json.loads(args.cast.read_text()), json.loads(args.segments.read_text())
    t = 0.0
    for seg in segments:
        _, _, path = cache_entry(seg, cast)
        audio = sf.read(path, dtype="float32")[0]
        lead, trail = edge_silence(audio)
        heard = mlx_whisper.transcribe(str(path), path_or_hf_repo="mlx-community/whisper-small-mlx")["text"]
        match = difflib.SequenceMatcher(None, words(seg["t"]), words(heard)).ratio()
        speech = (audio.size - lead - trail) / SR
        st = pitch_spread(audio)
        flags = ("FLAT " if st < FLAT_ST and len(words(seg["t"])) > 2 else "") + ("WORDS " if match < 0.8 else "")
        print(f"{int(t // 60)}:{t % 60:04.1f} {seg['v']:8} {audio.size / SR:5.1f}s "
              f"edge {lead * 1000 // SR:4.0f}/{trail * 1000 // SR:4.0f}ms "
              f"{len(words(seg['t'])) / max(speech, 0.1):4.1f}w/s pitch {st:4.1f}st match {match:.2f} "
              f"{flags}| {seg['t'][:50]}" + (f"  [heard: {heard.strip()[:50]}]" if match < 0.8 else ""), flush=True)
        t += audio.size / SR + seg.get("p", 400) / 1000


if __name__ == "__main__":
    main()
