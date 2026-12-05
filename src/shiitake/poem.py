"""しいたけポエムの生成。

『ピーナッツ』の4コマの最後のコマのような、静かで少しとぼけた独白を狙う。
既存キャラクターの名前やセリフは使わない（スタイルだけを借りる）。
文体の指示は config/poem_style.md に外出ししてあるので、そちらを編集すれば
声のトーンを変えられる。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import requests

from .config import env, resolve
from .growth import DayResult
from .state import read_history
from .weather import DayWeather

API_URL = "https://api.openai.com/v1/chat/completions"

SYSTEM_PROMPT = """あなたは日本語の短詩を書く人です。
毎日ひとつの菌床から生えるしいたけを定点観測している記録に添える、短い詩を書きます。
以下のスタイル指示を厳密に守ってください。本文だけを出力し、前置き・解説・タイトル・
ハッシュタグ・絵文字・鉤括弧は付けないでください。

{style}
"""

USER_TEMPLATE = """設え:
いけばなの黒釉の水盤に、コナラの原木を短く輪切りにしたものが一つ据えてある。
根元に青苔、脇に季節の草木が一本。しいたけはその原木の木口と樹皮から生える。
菌床・ビニール袋・栽培キットといった言葉は使わないこと。

今日の観測データ:
- 日付: {date}（観測{day}日目・第{cycle}サイクル）
- 場所: {site}
- 天気: {weather_ja} / 平均{temp_mean:.1f}℃（最低{temp_min:.1f}℃ 最高{temp_max:.1f}℃）
- 平均湿度: {humidity:.0f}% / 降水 {rain:.1f}mm / 最大風速 {wind:.1f}m/s
- ステージ: {stage}
- 傘の直径: {cap:.0f}mm / 開き具合: {opening:.0%} / 本数: {count}
- 今日の伸び: {points:.1f}pt（累積 {total:.1f}/100）
- 所見: {notes}

直近に使った詩の語り口や単語とは変えてください。
これまでの数日の詩:
{recent}

この観測にそえる詩を{max_lines}行以内で書いてください。"""


def _load_style(cfg: dict) -> str:
    path = resolve(cfg["poem"]["style_file"])
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _recent_poems(limit: int = 5) -> str:
    poems = [r.get("poem", "") for r in read_history()[-limit:] if r.get("poem")]
    if not poems:
        return "（まだありません）"
    return "\n---\n".join(poems)


def _clean(text: str, max_lines: int) -> str:
    text = text.strip()
    # コードフェンスで囲まれて返ることがある
    text = re.sub(r"^```[a-zA-Z]*\n?|```$", "", text).strip()
    text = re.sub(r"^[「『\"']+|[」』\"']+$", "", text).strip()
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith(("#", "```"))]
    return "\n".join(lines[:max_lines])


def _fallback(result: DayResult, weather: DayWeather) -> str:
    """API が使えないときの、気象から組み立てる簡易ポエム。"""
    if result.dormant:
        return "まだ なにも出ていない\n木口の年輪が\n水をすって\n静かに考えている"
    if weather.is_snowy:
        return f"雪の日は\n{result.cap_diameter_mm:.0f}ミリのまま\n急がないことに\n決めた"
    if weather.is_rainy:
        return "雨が降ったので\n今日はすこし伸びた\nだれも見ていないあいだに\n伸びるのが いちばん楽だ"
    if result.cap_opening > 0.7:
        return "傘をひらいてしまった\nもどせないけれど\nひらいた日の光は\n思ったより やわらかい"
    return f"今日は {result.points:.0f} ミリぶんの朝\n袋のなかは しずか\nそれで じゅうぶんだ"


def generate_poem(result: DayResult, weather: DayWeather, cfg: dict) -> str:
    pcfg = cfg["poem"]
    max_lines = int(pcfg.get("max_lines", 6))

    api_key = env("OPENAI_API_KEY")
    if not api_key:
        return _fallback(result, weather)

    user = USER_TEMPLATE.format(
        date=result.date,
        day=result.day_index,
        cycle=result.cycle,
        site=cfg["site"]["name"],
        weather_ja=weather.weather_ja,
        temp_mean=weather.temp_mean,
        temp_min=weather.temp_min,
        temp_max=weather.temp_max,
        humidity=weather.humidity_mean,
        rain=weather.precipitation_mm,
        wind=weather.wind_max_ms,
        stage=result.stage_label,
        cap=result.cap_diameter_mm,
        opening=result.cap_opening,
        count=result.count,
        points=result.points,
        total=result.total_points,
        notes="、".join(result.notes) or "特になし",
        recent=_recent_poems(),
        max_lines=max_lines,
    )

    model = pcfg.get("model", "gpt-5")
    body: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT.format(style=_load_style(cfg))},
            {"role": "user", "content": user},
        ],
        # 推論トークンを含む上限。gpt-5 は短い詩でも400前後を推論に使うため
        # 余裕を持たせないと本文が空のまま返ってくる。
        "max_completion_tokens": 4000,
    }
    if model.startswith(("gpt-5", "o1", "o3", "o4")):
        # 詩に深い推論は要らない。推論を抑えて本文ぶんの枠を残す。
        body["reasoning_effort"] = "low"
    else:
        body["temperature"] = 1.0

    try:
        resp = requests.post(
            API_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            data=json.dumps(body),
            timeout=120,
        )
        resp.raise_for_status()
        choice = resp.json()["choices"][0]
        content = choice["message"].get("content") or ""
        if not content.strip():
            print(f"[poem] 本文が空でした (finish_reason={choice.get('finish_reason')})")
    except Exception as exc:  # noqa: BLE001 - ポエムで日次実行を落とさない
        print(f"[poem] 生成に失敗したためフォールバックします: {exc}")
        return _fallback(result, weather)

    cleaned = _clean(content or "", max_lines)
    return cleaned or _fallback(result, weather)
