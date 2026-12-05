#!/usr/bin/env python3
"""生花（いけばな）の設えによる定点ベース画像の候補を生成する。

    python scripts/make_base.py --all
    python scripts/make_base.py --variant suiban --n 2

採用した候補を assets/base/bed.png にコピーして使う。
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import sys
from pathlib import Path

import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from shiitake.config import PROJECT_ROOT, env, load_config  # noqa: E402

API_URL = "https://api.openai.com/v1/images/generations"

COMMON = (
    "いけばなの設え。被写体は床から少し浮いた位置に置かれ、周囲には十分な余白がある。"
    "背景は継ぎ目のない無地で、わずかなグラデーションだけがある。"
    "光は大きなディフューザー越しの柔らかい自然光で、影は薄く、画面の右下に静かに伸びる。"
    "彩度は低く、質感は繊細。構図は左右非対称で、上方に大きく余白を残す。"
    "正方形。高級な写真集のような、静かで洗練された空気。"
    "文字・ロゴ・ウォーターマーク・人物・手を一切入れないこと。"
    "きのこはまだ一本も生えていない状態で描くこと。"
)

VARIANTS = {
    "suiban": (
        "淡い生成り色の背景の前に、信楽焼のような素朴な浅い陶器の水盤が置かれている。"
        "その中央に、しいたけの菌床ブロック（円柱状、濃い焦茶色のおが粉成型、"
        "表面に白い菌糸の斑が広がる）が一つ、まっすぐに据えられている。"
        "水盤の底にはごく浅く水が張られ、縁がしっとり濡れている。"
    ),
    "kuro": (
        "薄墨色のグラデーション背景の前に、黒釉の浅い水盤が置かれている。"
        "その中にコナラの原木を短く輪切りにしたもの（樹皮が残り、木口に年輪が見える）が"
        "一つ、やや斜めに据えられている。木口はしっとりと湿っている。"
    ),
    "bon": (
        "和紙のような温かみのある白い背景の前に、黒漆の平たい盆が置かれている。"
        "その上に、しいたけの菌床ブロック（円柱状、濃い焦茶色、表面に白い菌糸の斑）が"
        "一つ据えられ、脇に青苔がひとかたまり静かに添えられている。"
    ),
}


def generate(variant: str, prompt: str, index: int, cfg: dict) -> Path:
    key = env("OPENAI_API_KEY", required=True)
    body = {
        "model": cfg["image"]["model"],
        "prompt": prompt,
        "size": cfg["image"]["size"],
        "n": 1,
    }
    if cfg["image"].get("quality"):
        body["quality"] = cfg["image"]["quality"]

    resp = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        data=json.dumps(body),
        timeout=300,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"{resp.status_code}: {resp.text[:400]}")

    img = Image.open(io.BytesIO(base64.b64decode(resp.json()["data"][0]["b64_json"])))
    out_dir = PROJECT_ROOT / "assets" / "candidates"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{variant}_{index}.png"
    img.save(path)
    (out_dir / f"{variant}_{index}.txt").write_text(prompt, encoding="utf-8")
    print(f"  → {path}")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", choices=list(VARIANTS), default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--n", type=int, default=1)
    args = ap.parse_args()

    cfg = load_config()
    targets = list(VARIANTS) if args.all or not args.variant else [args.variant]
    for name in targets:
        prompt = f"{VARIANTS[name]} {COMMON}"
        for i in range(1, args.n + 1):
            print(f"[{name} #{i}] 生成中…")
            generate(name, prompt, i, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
