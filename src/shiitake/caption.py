"""Instagram キャプションの組み立て。"""

from __future__ import annotations

from .growth import DayResult
from .weather import DayWeather

MAX_LEN = 2200  # Instagram のキャプション上限


def _observation_block(result: DayResult, weather: DayWeather, cfg: dict) -> str:
    lines = [
        f"📍 {cfg['site']['name']}（仮想ほ場）",
        f"🌤 {weather.weather_ja}　{weather.temp_min:.1f}〜{weather.temp_max:.1f}℃　"
        f"湿度{weather.humidity_mean:.0f}%　降水{weather.precipitation_mm:.1f}mm",
        f"🍄 {result.stage_label}",
    ]
    if not result.dormant:
        lines.append(
            f"　傘 {result.cap_diameter_mm:.0f}mm ／ 軸 {result.stem_length_mm:.0f}mm ／ "
            f"{result.count}本 ／ 開傘 {result.cap_opening:.0%}"
        )
        lines.append(f"　生育 {result.total_points:.0f}/100（本日 +{result.points:.1f}）")
    if result.harvested:
        lines.append("　— 本日収穫。明日からまた菌糸にもどります。")
    if result.flush_started:
        lines.append("　— 原基を確認。ここから一週間が勝負です。")
    return "\n".join(lines)


def build_caption(result: DayResult, weather: DayWeather, cfg: dict, poem: str) -> str:
    ccfg = cfg["caption"]
    title = ccfg["title_template"].format(
        day=result.day_index,
        cycle=result.cycle,
        site_short=cfg["site"]["short_name"],
    )
    tags = " ".join(ccfg.get("hashtags", []))
    disclosure = " ".join(str(ccfg.get("disclosure", "")).split())

    caption = "\n\n".join(
        part
        for part in [
            title,
            poem.strip(),
            _observation_block(result, weather, cfg),
            disclosure,
            tags,
        ]
        if part
    )

    if len(caption) > MAX_LEN:
        caption = caption[: MAX_LEN - 1].rstrip() + "…"
    return caption
