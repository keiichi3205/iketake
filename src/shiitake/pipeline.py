"""1日ぶんの処理をまとめるオーケストレーション。

generate: 気象取得 → 種を選ぶ → 役枝を配る → 画像生成 → キャプション → 下書き保存
publish : 下書きを読み、画像をアップロードして Instagram へ投稿
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from . import species as species_mod
from . import state as state_mod
from .caption import build_alt_text, build_caption
from .config import OUT_DIR, load_config, site_for
from .imagery import render_day
from .species import Arrangement
from .weather import DayWeather, fetch_series


def out_dir_for(date: str) -> Path:
    return OUT_DIR / date


def generate(
    target: dt.date | None = None,
    skip_api: bool = False,
    force: bool = False,
    cfg: dict | None = None,
    species_id: str | None = None,
) -> dict[str, Any]:
    cfg = cfg or load_config()
    target = target or dt.date.today()
    date_str = target.isoformat()

    if state_mod.already_processed(date_str):
        if not force:
            raise RuntimeError(
                f"{date_str} はすでに処理済みです。やり直すなら --force を付けてください。"
            )
        state_mod.drop_from(date_str)

    # 0) 席。奥能登のうちどこで生けるかを日ごとに替える。
    #    気象はその土地のものを取るので、席が変われば天気も種も変わる。
    history = state_mod.history_before(date_str)
    recent_sites = [h.get("site", {}).get("name") for h in history[-3:]]
    site = site_for(cfg, date_str, recent=[s for s in recent_sites if s])
    cfg = {**cfg, "site": site}

    # 1) 気象。濡れ具合・光・種の選定に効く
    window = int(cfg.get("arrangement", {}).get("weather_window_days", 3))
    series = fetch_series(
        site["latitude"], site["longitude"], site["timezone"], target,
        past_days=max(7, window + 2),
    )
    weather: DayWeather = series[-1]

    # 2) その日の一作を決める
    arr: Arrangement = species_mod.select(
        date_str, weather, cfg,
        history=history,
        species_id=species_id,
    )

    # 3) 画像
    #
    # 前日の画像は参照に渡さない。日ごとに種も器も替わるので、前日を見せると
    # 昨日の花材を引きずってしまう。構図の固定はベース写真とマスクが担う。
    out_dir = out_dir_for(date_str)
    image_meta = render_day(arr, weather, cfg, out_dir, skip_api=skip_api)

    # 4) キャプション（生花の作品札にならう）
    recent_dai = tuple(h.get("dai") for h in history[-5:] if h.get("dai"))
    caption = build_caption(arr, weather, cfg, recent_dai=recent_dai)
    alt_text = build_alt_text(arr, weather, cfg)

    # 5) 下書きとして保存
    draft = {
        "date": date_str,
        "site": site,
        "weather": weather.as_dict(),
        "arrangement": arr.as_dict(),
        "caption": caption,
        "alt_text": alt_text,
        "image_path": image_meta["image_path"],
        "image_note": image_meta["note"],
        "published": False,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "caption.txt").write_text(caption, encoding="utf-8")

    state_mod.append_history(
        {
            "date": date_str,
            "site": site,
            "dai": caption.split("」")[0].lstrip("「"),
            "species_id": arr.species["id"],
            "name": arr.name,
            "style_label": arr.style_label,
            "image_path": image_meta["image_path"],
            "arrangement": arr.as_dict(),
            "weather": weather.as_dict(),
        }
    )
    return draft


def load_draft(date: str) -> dict[str, Any]:
    path = out_dir_for(date) / "draft.json"
    if not path.exists():
        raise FileNotFoundError(f"{date} の下書きが見つかりません: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def publish(date: str, cfg: dict | None = None) -> dict[str, Any]:
    from .publisher import post_to_instagram, upload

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

    result = post_to_instagram(image_url, draft["caption"], alt_text=draft.get("alt_text"))

    draft["image_url"] = image_url
    draft["publish_result"] = result
    draft["published"] = not result.get("dry_run", False)
    draft["published_at"] = dt.datetime.now().isoformat(timespec="seconds")
    (out_dir_for(date) / "draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return draft
