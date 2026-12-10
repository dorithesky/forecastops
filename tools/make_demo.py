"""Render the demo video from real run output + real Sentry screenshots.

    python tools/make_demo.py
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H = 1280, 720
BG = (10, 12, 18)
FG = (226, 232, 240)
ACCENT = (167, 139, 250)   # Sentry purple
GREEN = (52, 211, 153)
RED = (248, 113, 113)
MONO = "/workspace/.local/share/fonts/JetBrainsMono.ttf"
SANS = "/workspace/.local/share/fonts/Inter.ttf"


def font(path: str, size: int):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


F_TITLE = font(SANS, 44)
F_SUB = font(SANS, 24)
F_MONO = font(MONO, 19)
F_SMALL = font(SANS, 18)
F_CAP = font(SANS, 22)


def blank():
    img = Image.new("RGB", (W, H), BG)
    return img, ImageDraw.Draw(img)


def card(title: str, sub: str = "", accent=ACCENT):
    img, d = blank()
    d.rectangle([0, 0, W, 6], fill=accent)
    d.text((60, 250), title, font=F_TITLE, fill=FG)
    if sub:
        for i, line in enumerate(sub.split("\n")):
            d.text((60, 320 + i * 36), line, font=F_SUB, fill=(148, 163, 184))
    return img


def terminal(lines: list[str], header: str, hl: set[int] | None = None):
    img, d = blank()
    d.rectangle([0, 0, W, 56], fill=(17, 20, 28))
    d.text((24, 16), header, font=F_SMALL, fill=(148, 163, 184))
    y = 84
    for idx, line in enumerate(lines[-28:]):
        colour = FG
        if line.strip().startswith("---"):
            colour = GREEN
        if "rejected" in line:
            colour = RED
        if "MarketVerifier" in line:
            colour = ACCENT
        if hl and idx in hl:
            colour = ACCENT
        d.text((40, y), line[:150], font=F_MONO, fill=colour)
        y += 26
    return img


def screenshot(path: Path, caption: str):
    img = Image.new("RGB", (W, H), BG)
    shot = Image.open(path).convert("RGB")
    shot.thumbnail((W - 80, H - 120))
    img.paste(shot, ((W - shot.width) // 2, 70))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 6], fill=ACCENT)
    d.text((40, 24), caption, font=F_CAP, fill=FG)
    return img


def main():
    log = (ROOT / "data" / "demo_log.txt").read_text(encoding="utf-8").splitlines()
    v1_start = next(i for i, l in enumerate(log) if "config v1" in l)
    v2_start = next(i for i, l in enumerate(log) if "config v2" in l)
    v1_lines = [l for l in log[v1_start:v2_start] if l.strip()]
    v2_lines = [l for l in log[v2_start:] if l.strip()]

    shots = [
        ("sentry-conv-v1-45230-2026-12-10-161649.png",
         "Sentry · Conversation conv-v1-45230 — the tool returned a bare number"),
        ("sentry-v1-45230-tool-attributes-2026-12-10-162546.png",
         "Sentry · span attributes: the matched markets and the confidence the model never saw"),
        ("sentry-v2-45230-verifier-rejected.png",
         "Sentry · MarketVerifier rejects an H5N1 market for a question about attacking Oman"),
        ("sentry-agents-overview-2026-12-10-161623.png",
         "Sentry · Agents overview — cost, runs and tool calls for the whole experiment"),
    ]

    frames: list[Image.Image] = []
    frames += [card("ForecastOps", "Debugging a live forecasting agent\nwith Sentry Agent Tracing")] * 45
    frames += [card("Same question. Two tool contracts.",
                    "Will the United States attack Oman before 2027?\n"
                    "v1: the tool returns only a probability.\n"
                    "v2: every candidate market is verified first.")] * 55

    # v1 transcript typed out
    for i in range(1, len(v1_lines) + 1):
        frames += [terminal(v1_lines[:i], "v1 · number-only market tool")] * (7 if i < len(v1_lines) else 90)
    for p, cap in shots[:1]:
        path = ROOT / "browser" / p
        if path.exists():
            frames += [screenshot(path, cap)] * 90

    for i in range(1, len(v2_lines) + 1):
        frames += [terminal(v2_lines[:i], "v2 · verified evidence contract")] * (7 if i < len(v2_lines) else 90)
    for p, cap in shots[1:]:
        path = ROOT / "browser" / p
        if path.exists():
            frames += [screenshot(path, cap)] * 90

    frames += [card("24 pts mean |v1 - v2| where the market was someone else's",
                    "7 of 16 questions had a candidate market that asks a different question.\n"
                    "Verification costs 40% more tokens and removes the wrong anchors.")] * 90

    out = ROOT / "demo" / "forecastops-demo.mp4"
    out.parent.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    for i, frame in enumerate(frames):
        frame.save(tmp / f"{i:05d}.png")
    subprocess.run([
        "ffmpeg", "-y", "-framerate", "25", "-i", str(tmp / "%05d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", str(out),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{out} · {len(frames)/25:.1f}s · {out.stat().st_size/1e6:.1f} MB")


if __name__ == "__main__":
    main()
