#!/usr/bin/env python3
"""ベース画像から編集マスクの雛形を作る。

白い領域＝AIに描き替えさせる範囲（しいたけが生える範囲）。
黒い領域＝毎日まったく同じに固定される範囲（背景・袋のしわなど）。

    python scripts/make_mask.py                     # 既定の楕円で作る
    python scripts/make_mask.py --cx 0.5 --cy 0.62 --rx 0.46 --ry 0.40
    python scripts/make_mask.py --preview           # 重ねて確認用の画像も出す

作ったあと assets/base/mask.png を画像編集ソフトで直接塗り足してもよい。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from shiitake.config import load_config, resolve  # noqa: E402
from shiitake.imagery import _square  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--mode", choices=["stage", "ellipse", "bloom"], default="stage",
        help="stage=角丸矩形（器ごと描き替える／既定） / ellipse=楕円 / bloom=楕円＋下半分",
    )
    ap.add_argument("--cx", type=float, default=0.40, help="楕円中心X（0〜1）")
    ap.add_argument("--cy", type=float, default=0.68, help="楕円中心Y（0〜1）")
    ap.add_argument("--rx", type=float, default=0.35, help="楕円半径X（0〜1）")
    ap.add_argument("--ry", type=float, default=0.27, help="楕円半径Y（0〜1）")
    ap.add_argument("--floor", type=float, default=0.58,
                    help="bloom時、このYより下は全幅を編集対象にする（0〜1）")
    ap.add_argument("--lock-below", type=float, default=0.86,
                    help="このYより下は常に固定する（器や床を毎日同じに保つ）")
    ap.add_argument("--x0", type=float, default=0.12, help="stage時の左辺（0〜1）")
    ap.add_argument("--y0", type=float, default=0.22, help="stage時の上辺（0〜1）")
    ap.add_argument("--x1", type=float, default=0.88, help="stage時の右辺（0〜1）")
    ap.add_argument("--y1", type=float, default=0.97, help="stage時の下辺（0〜1）")
    ap.add_argument("--radius", type=float, default=0.12, help="stage時の角の丸み（0〜1）")
    ap.add_argument("--preview", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    base_path = resolve(cfg["image"]["base_image"])
    if not base_path.exists():
        print(f"ベース画像がありません: {base_path}")
        return 1

    size = int(cfg["image"]["size"].split("x")[0])
    base = _square(Image.open(base_path).convert("RGB"), size)

    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)

    if args.mode == "stage":
        # 器そのものが種ごとに替わるので、器と花材と影が入る範囲をまとめて開ける。
        # 外側に残す黒い枠が、背景・卓の水平線・余白の取り方を毎日固定する。
        draw.rounded_rectangle(
            [args.x0 * size, args.y0 * size, args.x1 * size, args.y1 * size],
            radius=args.radius * size,
            fill=255,
        )
        _save(mask, base, cfg, size, args.preview)
        return 0

    cx, cy, rx, ry = args.cx * size, args.cy * size, args.rx * size, args.ry * size
    draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=255)
    if args.mode == "bloom":
        # 菌床から出たきのこは左右の画面端や下方向まで広がるため、
        # 一定の高さより下は全幅を編集対象にする。
        draw.rectangle([0, args.floor * size, size, size], fill=255)

    if args.lock_below < 1.0:
        # 器や床は「毎日そこにある同じもの」。編集対象から外して定点性を担保する。
        draw.rectangle([0, args.lock_below * size, size, size], fill=0)

    _save(mask, base, cfg, size, args.preview)
    return 0


def _save(mask: Image.Image, base: Image.Image, cfg: dict, size: int, preview: bool) -> None:
    out = resolve(cfg["image"]["mask_image"])
    out.parent.mkdir(parents=True, exist_ok=True)
    mask.save(out)
    opened = sum(1 for v in mask.convert("L").tobytes() if v > 127) / (size * size)
    print(f"マスクを書き出しました: {out}（描き替える面積 {opened:.0%}）")

    if preview:
        overlay = Image.new("RGB", (size, size), (255, 0, 0))
        prev = Image.composite(Image.blend(base, overlay, 0.35), base, mask)
        prev_path = out.with_name("mask_preview.png")
        prev.save(prev_path)
        print(f"確認用プレビュー: {prev_path}（赤い部分が毎日描き替わります）")


if __name__ == "__main__":
    raise SystemExit(main())
