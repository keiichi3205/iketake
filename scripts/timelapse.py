#!/usr/bin/env python3
"""これまでの投稿画像をつないでタイムラプス動画を書き出す（月次リール用）。

    python scripts/timelapse.py --days 30 --fps 6
    python scripts/timelapse.py --since 2026-12-01 --out out/timelapse_12月.mp4

ffmpeg が必要。
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from shiitake.config import OUT_DIR, PROJECT_ROOT  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--since", default=None, help="YYYY-MM-DD")
    ap.add_argument("--fps", type=int, default=6)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if not shutil.which("ffmpeg"):
        print("ffmpeg が見つかりません。`brew install ffmpeg` などで入れてください。")
        return 1

    since = (
        dt.date.fromisoformat(args.since)
        if args.since
        else dt.date.today() - dt.timedelta(days=args.days)
    )
    images = sorted(
        p for p in OUT_DIR.glob("*/post.jpg")
        if p.parent.name >= since.isoformat()
    )
    if len(images) < 2:
        print(f"画像が足りません（{len(images)}枚）")
        return 1

    out_path = Path(args.out) if args.out else OUT_DIR / f"timelapse_{since.isoformat()}.mp4"
    with tempfile.TemporaryDirectory() as tmp:
        for idx, src in enumerate(images):
            shutil.copy(src, Path(tmp) / f"{idx:05d}.jpg")
        subprocess.run(
            [
                "ffmpeg", "-y", "-framerate", str(args.fps),
                "-i", str(Path(tmp) / "%05d.jpg"),
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-vf", "scale=1080:1080",
                str(out_path),
            ],
            check=True,
            cwd=PROJECT_ROOT,
        )
    print(f"書き出しました: {out_path}（{len(images)}枚）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
