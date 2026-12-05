"""1日ぶんの処理をまとめるオーケストレーション。

generate: 気象取得 → 成長計算 → 画像生成 → ポエム → キャプション → 下書き保存
publish : 下書きを読み、画像をアップロードして Instagram へ投稿
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from . import state as state_mod
from .caption import build_caption
from .config import OUT_DIR, load_config
from .growth import DayResult, advance
from .imagery import render_day
from .poem import generate_poem
from .publisher import post_to_instagram, upload
from .weather import DayWeather, fetch_series


def out_dir_for(date: str) -> Path:
    return OUT_DIR / date


def generate(
    target: dt.date | None = None,
    skip_api: bool = False,
    force: bool = False,
    cfg: dict | None = None,
) -> dict[str, Any]:
    cfg = cfg or load_config()
    site = cfg["site"]
    target = target or dt.date.today()
    date_str = target.isoformat()

    if not force and state_mod.already_processed(date_str):
        raise RuntimeError(
            f"{date_str} はすでに処理済みです。やり直すなら --force を付けてください。"
        )

    # 1) 気象
    series = fetch_series(
        site["latitude"], site["longitude"], site["timezone"], target,
        past_days=max(7, cfg["growth"]["rain_window_days"] + 2),
    )
    weather: DayWeather = series[-1]

    # 2) 成長
    # force のときは履歴を巻き戻してから進める（advance の二重適用を防ぐ）
    st = state_mod.rewind_to(date_str) if force else state_mod.load_state()
    if not force and st.get("last_date") == date_str:
        raise RuntimeError(f"state が既に {date_str} まで進んでいます。--force を検討してください。")
    state_before = dict(st)
    result: DayResult = advance(series, st, cfg["growth"], cfg["stages"])

    # 3) 画像
    out_dir = out_dir_for(date_str)
    reference = state_mod.previous_image(date_str)
    image_meta = render_day(result, weather, cfg, out_dir, reference=reference, skip_api=skip_api)

    # 4) ポエム＆キャプション
    poem = generate_poem(result, weather, cfg)
    caption = build_caption(result, weather, cfg, poem)

    # 5) 下書きとして保存
    draft = {
        "date": date_str,
        "site": site,
        "weather": weather.as_dict(),
        "growth": result.as_dict(),
        "poem": poem,
        "caption": caption,
        "image_path": image_meta["image_path"],
        "image_note": image_meta["note"],
        "published": False,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "caption.txt").write_text(caption, encoding="utf-8")

    state_mod.save_state(st)
    state_mod.append_history(
        {
            "date": date_str,
            "poem": poem,
            "image_path": image_meta["image_path"],
            "state_before": state_before,
            "state_after": dict(st),
            **result.as_dict(),
        }
    )
    return draft


def load_draft(date: str) -> dict[str, Any]:
    path = out_dir_for(date) / "draft.json"
    if not path.exists():
        raise FileNotFoundError(f"{date} の下書きが見つかりません: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def publish(date: str, cfg: dict | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    draft = load_draft(date)
    if draft.get("published"):
        raise RuntimeError(f"{date} はすでに投稿済みです")

    image_path = Path(draft["image_path"])
    if not image_path.exists():
        raise FileNotFoundError(f"画像が見つかりません: {image_path}")

    image_url = upload(image_path, date, cfg)
    if image_url is None:
        raise RuntimeError(
            "uploader が none のため公開URLを作れません。"
            "config.yaml の publish.uploader を github_raw か s3 にしてください。"
        )

    result = post_to_instagram(image_url, draft["caption"])

    draft["image_url"] = image_url
    draft["publish_result"] = result
    draft["published"] = not result.get("dry_run", False)
    draft["published_at"] = dt.datetime.now().isoformat(timespec="seconds")
    (out_dir_for(date) / "draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return draft
