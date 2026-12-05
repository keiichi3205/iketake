#!/usr/bin/env python3
"""定点の「舞台」を生成する。

生茸では器が種ごとに替わるので、毎日固定するのは舞台だけ——
背景のグラデーション、卓の水平線と木目、光の向きと余白の取り方。
器も花材も載っていない空の卓を作り、それをベースにする。

    python scripts/make_stage.py --n 3

気に入った候補を assets/base/stage.png にコピーして使う。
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

PROMPT = (
    "いけばなの作品を据えるための、何も載っていない空の舞台を写した写真。"
    "薄墨色の、継ぎ目のない無地のグラデーション背景。"
    "画面の下三分の一に、わずかに木目の見える暗い拭き漆の卓が水平に広がる。"
    "卓の面は半光沢で、背景がごく淡く映り込む。背景と卓の境は柔らかく溶ける。"
    "卓の上には器も花も何も置かれていない。完全に空である。"
    "光は大きなディフューザー越しの柔らかい自然光が斜め上から差し、"
    "卓の面にごく薄い明暗の階調だけを残す。"
    "彩度は低く、質感は繊細。上方に大きく余白を残す。正方形。"
    "中判カメラで f/8 で撮影した写実的な写真。ごく微細なフィルムグレイン。"
    "文字・ロゴ・ウォーターマーク・人物・手・花・器・きのこを一切入れないこと。"
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3, help="生成する候補の数")
    args = ap.parse_args()

    cfg = load_config()
    icfg = cfg["image"]
    out_dir = PROJECT_ROOT / "out" / "stage_candidates"
    out_dir.mkdir(parents=True, exist_ok=True)
    key = env("OPENAI_API_KEY", required=True)

    for i in range(1, args.n + 1):
        body = {
            "model": icfg["model"],
            "prompt": PROMPT,
            "size": icfg["size"],
            "n": 1,
        }
        if icfg.get("quality"):
            body["quality"] = icfg["quality"]
        resp = requests.post(
            API_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            data=json.dumps(body),
            timeout=300,
        )
        if resp.status_code >= 400:
            print(f"エラー {resp.status_code}: {resp.text[:400]}")
            return 1
        b64 = resp.json()["data"][0]["b64_json"]
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        path = out_dir / f"stage_{i}.png"
        img.save(path)
        print(f"  {path}")

    print(f"\n気に入った一枚を assets/base/stage.png にコピーしてください。")
    print("  cp out/stage_candidates/stage_1.png assets/base/stage.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
