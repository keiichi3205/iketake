"""プロフィール画像（アイコン）を作る。

Instagram のアイコンは円に切られ、一覧では40px ほどにしか出ない。
作品そのもの（薄暗い卓上の写真）を置くと、その大きさでは
ただの黒い円になる。そこで家紋にならった平たい印を一つ作る。

    .venv/bin/python scripts/make_avatar.py --variants 3

out/avatar/ に候補を書き出す。選んだものを assets/brand/avatar.png に置く。
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from shiitake.config import PROJECT_ROOT, env, load_config  # noqa: E402

API_URL = "https://api.openai.com/v1/images/generations"

PROMPTS = {
    "mon": (
        "A Japanese family crest (kamon) of a single mushroom. "
        "Flat, symmetrical, graphic, drawn as a traditional mon: "
        "one cap seen from the side with gills suggested by a few radiating lines, "
        "and a short straight stem. Solid vermilion red (shu) on warm off-white "
        "washi paper. The mon sits centred in a perfect circle and fills about "
        "two thirds of the frame. No ring, no border, no text, no letters, "
        "no signature, no shadow, no gradient. Clean hard edges, like a stencil."
    ),
    "seal": (
        "A Japanese carved stone seal impression (rakkan) pressed on warm "
        "off-white washi paper. The impression is a square block of vermilion "
        "ink with a single mushroom shape reserved in white inside it: one cap "
        "and a short stem, simplified to a few thick strokes. Slightly uneven "
        "ink, a few tiny gaps where the stone did not touch the paper. "
        "Centred, with generous margins: the seal occupies only the middle "
        "half of the frame, so that a circular crop never touches its corners. "
        "No text, no letters, no characters, no signature."
    ),
    "sumi": (
        "A single mushroom painted in sumi ink on warm off-white paper, in the "
        "manner of a zenga brush painting. Two or three confident strokes only: "
        "a dark wet cap and one dry-brush stem. Large negative space around it. "
        "Centred, filling about half the frame. Soft bleed of ink into the paper. "
        "No text, no letters, no characters, no signature, no seal."
    ),
}


def generate(prompt: str, model: str, size: str, api_key: str) -> Image.Image:
    resp = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "prompt": prompt, "size": size, "n": 1},
        timeout=300,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"OpenAI Images API エラー {resp.status_code}: {resp.text[:600]}")
    b64 = resp.json()["data"][0]["b64_json"]
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def circle_preview(img: Image.Image, px: int = 160) -> Image.Image:
    """Instagram の円に切ったときの見えかたを確かめる。"""
    small = img.resize((px, px), Image.LANCZOS)
    mask = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
    out = Image.new("RGB", (px, px), (16, 16, 16))
    out.paste(small, (0, 0), mask.resize((px, px), Image.LANCZOS))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kinds", default="mon,seal,sumi")
    ap.add_argument("--size", default="1024x1024")
    args = ap.parse_args()

    cfg = load_config()
    model = cfg["image"]["model"]
    api_key = env("OPENAI_API_KEY", required=True)

    out_dir = PROJECT_ROOT / "out" / "avatar"
    out_dir.mkdir(parents=True, exist_ok=True)

    for kind in [k.strip() for k in args.kinds.split(",") if k.strip()]:
        img = generate(PROMPTS[kind], model, args.size, api_key)
        img.save(out_dir / f"{kind}.png")
        circle_preview(img).save(out_dir / f"{kind}-circle.png")
        print(f"{kind}: {out_dir / (kind + '.png')}")


if __name__ == "__main__":
    main()
