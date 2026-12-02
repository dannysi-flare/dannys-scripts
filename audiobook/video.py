#!/usr/bin/env python3
"""Build a slideshow video from a chapter MP3 and the images linked in a covers note.

The covers note has "## MM:SS–MM:SS" sections (images for that minute) and portrait
sections with "(first heard at M:SS)". Each minute's images share that minute; a
portrait cuts in for PORTRAIT_S at its time. The thumbnail image opens the video and
is embedded as the MP4 cover.
"""
import argparse, re, subprocess
from pathlib import Path

W, H, FPS, PORTRAIT_S, FADE = 1920, 1080, 25, 7.0, 0.4


def ts(s):
    """Convert 'M:SS' or 'MM:SS' to seconds."""
    m, s = s.split(":")
    return int(m) * 60 + int(s)


def parse(note, vault):
    """Return (minute_sections, portraits) as lists of (start_s, [image paths])."""
    minutes, portraits, cur = [], [], None
    for line in note.read_text().splitlines():
        if line.startswith("## "):
            if m := re.match(r"## (\d+:\d+)\s*[–-]", line):
                cur = (ts(m[1]), []); minutes.append(cur)
            elif m := re.search(r"first heard at (\d+:\d+)", line):
                cur = (ts(m[1]), []); portraits.append(cur)
            else:
                cur = None
        for name in re.findall(r"!\[\[([^\]]+)\]\]", line):
            if cur is not None:
                cur[1].append(vault / name)
    return minutes, portraits


def timeline(minutes, portraits, total, thumb):
    """Return a list of (image, start, end) covering 0..total."""
    starts = [s for s, _ in minutes] + [total]
    shots = []
    for (s, imgs), e in zip(minutes, starts[1:]):
        step = (e - s) / len(imgs)
        shots += [(img, s + i * step, s + (i + 1) * step) for i, img in enumerate(imgs)]
    # Cut portraits in over whatever is under them.
    cuts = [(imgs[0], t, t + PORTRAIT_S) for t, imgs in portraits] + [(thumb, 0, 5.0)]
    for img, a, b in cuts:
        out = []
        for i, s, e in shots:
            if e <= a or s >= b:
                out.append((i, s, e))
                continue
            if s < a: out.append((i, s, a))
            if e > b: out.append((i, b, e))
        shots = sorted(out + [(img, a, b)], key=lambda x: x[1])
    return [x for x in shots if x[2] - x[1] > 0.5]


def clip(img, dur, out):
    """Render one still as a slow-zoom clip on a blurred fill of itself.

    PIL draws each frame with a float affine transform. ffmpeg's zoompan rounds to whole
    pixels per frame, which makes a slow zoom shake.
    """
    from PIL import Image, ImageEnhance, ImageFilter
    src = Image.open(img).convert("RGB")
    s = max(W / src.width, H / src.height)
    bg = src.resize((round(src.width * s), round(src.height * s)), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    base = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(40))).enhance(0.6)
    fg = src.resize((round(src.width * H / src.height), H), Image.LANCZOS)
    base.paste(fg, ((W - fg.width) // 2, 0))
    n = int(dur * FPS)
    enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                            "-vf", f"fade=in:d={FADE},fade=out:st={dur - FADE}:d={FADE},format=yuv420p",
                            "-c:v", "libx264", "-preset", "medium", "-crf", "20", str(out)], stdin=subprocess.PIPE)
    for i in range(n):
        z = 1 + 0.05 * i / n
        # Output pixel (x, y) samples base at (x/z + cx, y/z + cy), centred.
        cx, cy = W / 2 * (1 - 1 / z), H / 2 * (1 - 1 / z)
        enc.stdin.write(base.transform((W, H), Image.AFFINE, (1 / z, 0, cx, 0, 1 / z, cy), Image.BICUBIC).tobytes())
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError(f"ffmpeg failed on {img}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("audio"); ap.add_argument("note"); ap.add_argument("thumb"); ap.add_argument("out")
    ap.add_argument("--vault", default=None, help="folder that holds the images (default: note's vault root)")
    a = ap.parse_args()
    note = Path(a.note)
    vault = Path(a.vault) if a.vault else note.parents[2]
    total = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                           "-of", "csv=p=0", a.audio]))
    minutes, portraits = parse(note, vault)
    shots = timeline(minutes, portraits, total, Path(a.thumb))
    # Clips are kept beside the output, keyed by image and length, so a rebuild reuses them.
    tmp = Path(a.out).parent / "clips"; tmp.mkdir(exist_ok=True)
    lst = tmp / "list.txt"; lines = []
    for k, (img, s, e) in enumerate(shots):
        print(f"[{k+1}/{len(shots)}] {s/60:5.2f}m {e-s:5.1f}s {img.name}", flush=True)
        name = f"{img.stem.replace(' ', '_')}_{e - s:.2f}.mp4"
        if not (tmp / name).exists():
            clip(img, e - s, tmp / name)
        lines.append(f"file '{name}'")
    lst.write_text("\n".join(lines))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-i", a.audio, "-i", a.thumb, "-map", "0:v", "-map", "1:a", "-map", "2:v",
                    "-c:v:0", "copy", "-c:a", "aac", "-b:a", "192k", "-c:v:1", "mjpeg",
                    "-disposition:v:1", "attached_pic", "-movflags", "+faststart", a.out],
                   check=True)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
