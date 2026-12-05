"""コマンドラインインターフェース。

  python -m shiitake.cli generate            今日ぶんの下書きを作る
  python -m shiitake.cli generate --skip-api OpenAI を呼ばずに流れだけ確認
  python -m shiitake.cli publish --date ...  下書きを Instagram へ投稿
  python -m shiitake.cli weather             気象だけ確認
  python -m shiitake.cli simulate --days 30  成長モデルを30日ぶん試算
  python -m shiitake.cli state               いまの状態を表示
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from . import state as state_mod
from .config import load_config
from .growth import advance
from .pipeline import generate, publish
from .publisher import token_days_left
from .weather import fetch_series


def _date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def cmd_generate(args) -> int:
    draft = generate(target=args.date, skip_api=args.skip_api, force=args.force)
    g = draft["growth"]
    w = draft["weather"]
    print(f"\n=== {draft['date']} / {draft['site']['short_name']} ===")
    print(f"天気   : {w['weather_ja']} {w['temp_min']:.1f}〜{w['temp_max']:.1f}℃ "
          f"湿度{w['humidity_mean']:.0f}% 降水{w['precipitation_mm']:.1f}mm")
    print(f"ステージ: {g['stage_label']}  累積 {g['total_points']:.1f}/100 "
          f"(本日 +{g['points']:.1f})")
    if not g["dormant"]:
        print(f"見た目 : 傘{g['cap_diameter_mm']:.0f}mm 軸{g['stem_length_mm']:.0f}mm "
              f"{g['count']}本 開傘{g['cap_opening']:.0%}")
    print(f"画像   : {draft['image_path']}  ({draft['image_note']})")
    print(f"\n--- ポエム ---\n{draft['poem']}")
    print(f"\n--- キャプション ---\n{draft['caption']}\n")
    return 0


def cmd_publish(args) -> int:
    date = (args.date or dt.date.today()).isoformat()
    left = token_days_left()
    if left is not None and left < 7:
        print(f"[警告] Instagram アクセストークンの残り {left} 日。更新してください。")
    draft = publish(date)
    if draft.get("published"):
        print(f"投稿しました: {draft.get('image_url')}")
    else:
        print(f"DRY_RUN のため未投稿。公開URL: {draft.get('image_url')}")
    return 0


def cmd_weather(args) -> int:
    cfg = load_config()
    site = cfg["site"]
    target = args.date or dt.date.today()
    series = fetch_series(site["latitude"], site["longitude"], site["timezone"], target)
    for day in series:
        print(f"{day.date}  {day.weather_ja:6s} "
              f"{day.temp_min:5.1f}〜{day.temp_max:5.1f}℃ "
              f"平均{day.temp_mean:5.1f}℃  湿度{day.humidity_mean:5.1f}%  "
              f"降水{day.precipitation_mm:5.1f}mm  風{day.wind_max_ms:4.1f}m/s")
    return 0


def cmd_simulate(args) -> int:
    """API を一切使わずに、成長モデルの挙動だけを確かめる。"""
    cfg = load_config()
    site = cfg["site"]
    end = args.date or dt.date.today()
    start = end - dt.timedelta(days=args.days - 1)

    series = fetch_series(
        site["latitude"], site["longitude"], site["timezone"], end,
        past_days=args.days + cfg["growth"]["rain_window_days"] + 2,
    )
    by_date = {d.date: d for d in series}

    st = dict(state_mod.INITIAL_STATE)
    print(f"{'日付':<11}{'天気':<7}{'平均℃':>6}{'湿%':>5}{'雨mm':>6}  "
          f"{'係数':>5}{'pt':>6}{'累積':>7}  ステージ")
    print("-" * 86)
    for offset in range(args.days):
        day = start + dt.timedelta(days=offset)
        if day.isoformat() not in by_date:
            continue
        window = [d for d in series if d.date <= day.isoformat()]
        res = advance(window, st, cfg["growth"], cfg["stages"])
        w = by_date[day.isoformat()]
        print(f"{res.date:<11}{w.weather_ja:<7}{w.temp_mean:>6.1f}{w.humidity_mean:>5.0f}"
              f"{w.precipitation_mm:>6.1f}  {res.factors.combined:>5.2f}{res.points:>6.1f}"
              f"{res.total_points:>7.1f}  {res.stage_label}"
              + (f"  ← {res.notes[0]}" if res.notes else ""))
    return 0


def cmd_state(_args) -> int:
    st = state_mod.load_state()
    print(json.dumps(st, ensure_ascii=False, indent=2))
    history = state_mod.read_history()
    print(f"\n履歴: {len(history)} 日ぶん")
    if history:
        print(f"最終: {history[-1]['date']} / {history[-1].get('stage_label')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shiitake", description="しいたけ定点観測")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="その日の下書きを生成する")
    p_gen.add_argument("--date", type=_date, default=None)
    p_gen.add_argument("--skip-api", action="store_true", help="OpenAI を呼ばない")
    p_gen.add_argument("--force", action="store_true", help="処理済みでもやり直す")
    p_gen.set_defaults(func=cmd_generate)

    p_pub = sub.add_parser("publish", help="下書きを Instagram へ投稿する")
    p_pub.add_argument("--date", type=_date, default=None)
    p_pub.set_defaults(func=cmd_publish)

    p_w = sub.add_parser("weather", help="気象データを表示する")
    p_w.add_argument("--date", type=_date, default=None)
    p_w.set_defaults(func=cmd_weather)

    p_sim = sub.add_parser("simulate", help="成長モデルを試算する（API不要）")
    p_sim.add_argument("--days", type=int, default=30)
    p_sim.add_argument("--date", type=_date, default=None, help="試算の最終日")
    p_sim.set_defaults(func=cmd_simulate)

    p_st = sub.add_parser("state", help="現在の状態を表示する")
    p_st.set_defaults(func=cmd_state)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        print(f"エラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
