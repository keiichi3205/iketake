"""コマンドラインインターフェース。

  python -m shiitake.cli generate              今日ぶんの下書きを作る
  python -m shiitake.cli generate --skip-api   OpenAI を呼ばずに流れだけ確認
  python -m shiitake.cli generate --species tamagotake  種を手で選ぶ
  python -m shiitake.cli publish --date ...    下書きを Instagram へ投稿
  python -m shiitake.cli weather               気象だけ確認
  python -m shiitake.cli season                図鑑の月別一覧
  python -m shiitake.cli plan --days 14        直近14日ぶんの選定を試算（API不要）
  python -m shiitake.cli history               これまで生けたもの
  python -m shiitake.cli auth                  Instagram の認可URLを出す
  python -m shiitake.cli auth --code ... --save 認可コードをトークンに替えて .env へ書く
  python -m shiitake.cli whoami                トークンの生死とアカウントを確認
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from . import species as species_mod
from . import state as state_mod
from .config import load_config
from .pipeline import generate, publish
from .weather import fetch_series


def _date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def cmd_generate(args) -> int:
    draft = generate(
        target=args.date, skip_api=args.skip_api, force=args.force,
        species_id=args.species,
    )
    a = draft["arrangement"]
    w = draft["weather"]
    print(f"\n=== {draft['date']} / {draft['site']['short_name']} ===")
    print(f"空　　: {w['weather_ja']} {w['temp_min']:.1f}〜{w['temp_max']:.1f}℃ "
          f"湿度{w['humidity_mean']:.0f}% 降水{w['precipitation_mm']:.1f}mm")
    print(f"花材　: {a['name']}（{a['latin']}）／ {a['edibility']}")
    print(f"花器　: {a['vessel']}")
    print(f"花型　: {a['style_label']}　{a['count']}本"
          f"（主枝{a['shushi_cm']}cm・客枝{a['kyakushi_cm']}cm・中間枝{a['chukanshi']}本）")
    if a["notes"]:
        print("覚書　: " + " / ".join(a["notes"]))
    print(f"画像　: {draft['image_path']}  ({draft['image_note']})")
    print(f"\n--- キャプション ---\n{draft['caption']}\n")
    return 0


def cmd_publish(args) -> int:
    date = (args.date or dt.date.today()).isoformat()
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


def cmd_season(_args) -> int:
    """図鑑を月別に並べて、季節の穴を確かめる。"""
    cfg = load_config()
    for month, names in species_mod.season_table(cfg):
        print(f"{month:>2}月 ({len(names):>2}種)  " + "、".join(names))
    return 0


def cmd_plan(args) -> int:
    """API を使わず、直近の実気象でどの種が選ばれるかだけを試算する。"""
    cfg = load_config()
    site = cfg["site"]
    end = args.date or dt.date.today()
    series = fetch_series(
        site["latitude"], site["longitude"], site["timezone"], end,
        past_days=args.days + 3,
    )
    recent = series[-args.days:]
    history: list[dict] = []
    print(f"{'日付':<12}{'天気':<7}{'湿%':>4}{'雨mm':>6}  {'花材':<12}{'花型':<12}本数  食毒")
    print("-" * 82)
    for day in recent:
        arr = species_mod.select(day.date, day, cfg, history=history)
        print(f"{day.date:<12}{day.weather_ja:<7}{day.humidity_mean:>4.0f}"
              f"{day.precipitation_mm:>6.1f}  {arr.name:<12}{arr.style_label:<12}"
              f"{arr.count:>2}本  {arr.edibility}")
        history.append({"date": day.date, "species_id": arr.species["id"]})
    return 0


def cmd_history(_args) -> int:
    records = state_mod.read_history()
    print(f"これまで {len(records)} 日ぶん")
    for r in records[-20:]:
        print(f"  {r.get('date')}  {r.get('name', '?')}  {r.get('style_label', '')}")
    return 0


def cmd_auth(args) -> int:
    from .publisher import authorize_url, exchange_code

    if not args.code:
        print("次のURLをブラウザで開き、Instagram アカウントで許可してください。")
        print("戻り先のURLをそのまま --code に渡せます（code= の部分を拾います）。\n")
        print(authorize_url())
        return 0

    data = exchange_code(args.code, save=args.save)
    accounts = data.get("accounts") or []
    print(f"アカウント: {data['username'] or '?'}（{data['user_id']}）")
    if len(accounts) > 1:
        others = "、".join(a.get("username", a["id"]) for a in accounts[1:])
        print(f"　ほかに扱えるアカウント: {others}")
    if data.get("expires_in"):
        print(f"有効期限: {data['expires_in']} 秒")
    else:
        print("有効期限: なし（システムユーザートークン）")

    if data.get("saved_to"):
        print(f"\n{data['saved_to']} に IG_ACCESS_TOKEN と IG_USER_ID を書きました。")
    else:
        print("\n--save を付けると .env へ直に書き込みます"
              "（トークンを画面に出さずに済みます）。")
    return 0


def cmd_whoami(_args) -> int:
    from .publisher import publishing_limit, whoami

    print(whoami())
    limit = publishing_limit()
    if limit:
        print(limit)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iketake", description="生茸（いけたけ）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="その日の下書きを生成する")
    p_gen.add_argument("--date", type=_date, default=None)
    p_gen.add_argument("--skip-api", action="store_true", help="OpenAI を呼ばない")
    p_gen.add_argument("--force", action="store_true", help="処理済みでもやり直す")
    p_gen.add_argument("--species", default=None, help="図鑑の id を指定して種を選ぶ")
    p_gen.set_defaults(func=cmd_generate)

    p_pub = sub.add_parser("publish", help="下書きを Instagram へ投稿する")
    p_pub.add_argument("--date", type=_date, default=None)
    p_pub.set_defaults(func=cmd_publish)

    p_w = sub.add_parser("weather", help="気象データを表示する")
    p_w.add_argument("--date", type=_date, default=None)
    p_w.set_defaults(func=cmd_weather)

    p_se = sub.add_parser("season", help="図鑑の月別一覧")
    p_se.set_defaults(func=cmd_season)

    p_pl = sub.add_parser("plan", help="直近の実気象で選定を試算する（API不要）")
    p_pl.add_argument("--days", type=int, default=14)
    p_pl.add_argument("--date", type=_date, default=None, help="試算の最終日")
    p_pl.set_defaults(func=cmd_plan)

    p_h = sub.add_parser("history", help="これまで生けたものを表示する")
    p_h.set_defaults(func=cmd_history)

    p_a = sub.add_parser("auth", help="Instagram の認可（認可URL／コードの交換）")
    p_a.add_argument("--code", default=None, help="戻り先のURL、または code の値")
    p_a.add_argument("--save", action="store_true",
                     help="取れたトークンを .env に書き込む（画面には出さない）")
    p_a.set_defaults(func=cmd_auth)

    p_me = sub.add_parser("whoami", help="トークンとアカウントを確認する")
    p_me.set_defaults(func=cmd_whoami)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        print(f"エラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
