"""奥能登の気象データ取得（Open-Meteo / APIキー不要）。

日ごとの気温・湿度・降水・風をまとめた DayWeather を返す。
取得結果は state/weather_cache に保存し、再実行とデバッグに使う。
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import requests

from .config import STATE_DIR

API_URL = "https://api.open-meteo.com/v1/forecast"
# 予報APIの past_days は数十日前まで遡れるが、古い日付の値は欠測（null）で返る。
# 一定より昔を見るときは再解析のアーカイブに切り替える。こちらは数日遅れて埋まる。
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_LAG_DAYS = 6
CACHE_DIR = STATE_DIR / "weather_cache"

DAILY_VARS = [
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "temperature_2m_mean",
    "precipitation_sum",
    "snowfall_sum",
    "wind_speed_10m_max",
    "sunshine_duration",
]
HOURLY_VARS = ["relative_humidity_2m"]

# Open-Meteo WMO weather code → 日本語の天気
WEATHER_CODE_JA = {
    0: "快晴", 1: "晴れ", 2: "薄曇り", 3: "曇り",
    45: "霧", 48: "霧氷",
    51: "霧雨", 53: "霧雨", 55: "強い霧雨",
    56: "凍える霧雨", 57: "凍える霧雨",
    61: "小雨", 63: "雨", 65: "強い雨",
    66: "凍雨", 67: "凍雨",
    71: "小雪", 73: "雪", 75: "大雪", 77: "霧雪",
    80: "にわか雨", 81: "にわか雨", 82: "激しいにわか雨",
    85: "にわか雪", 86: "強いにわか雪",
    95: "雷雨", 96: "雹を伴う雷雨", 99: "激しい雷雨",
}


@dataclass
class DayWeather:
    date: str
    temp_max: float
    temp_min: float
    temp_mean: float
    humidity_mean: float
    humidity_min: float
    precipitation_mm: float
    snowfall_cm: float
    wind_max_ms: float
    sunshine_hours: float
    weather_code: int

    @property
    def weather_ja(self) -> str:
        return WEATHER_CODE_JA.get(self.weather_code, "天気不明")

    @property
    def is_rainy(self) -> bool:
        return self.precipitation_mm >= 1.0

    @property
    def is_snowy(self) -> bool:
        return self.snowfall_cm > 0.0

    @property
    def is_frost(self) -> bool:
        return self.temp_min <= 0.0

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["weather_ja"] = self.weather_ja
        return d


def _cache_path(lat: float, lon: float, target: dt.date, past_days: int) -> Path:
    return CACHE_DIR / f"{lat:.3f}_{lon:.3f}_{target.isoformat()}_p{past_days}.json"


def _request(lat: float, lon: float, tz: str, past_days: int, forecast_days: int) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "timezone": tz,
        "past_days": past_days,
        "forecast_days": forecast_days,
        "daily": ",".join(DAILY_VARS),
        "hourly": ",".join(HOURLY_VARS),
    }
    resp = requests.get(API_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _request_archive(lat: float, lon: float, tz: str, start: dt.date, end: dt.date) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "timezone": tz,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(DAILY_VARS),
        "hourly": ",".join(HOURLY_VARS),
    }
    resp = requests.get(ARCHIVE_URL, params=params, timeout=60)
    resp.raise_for_status()
    return resp.json()


def _daily_humidity(payload: dict) -> dict[str, tuple[float, float]]:
    """時別湿度を日ごとの (平均, 最小) に畳む。"""
    hourly = payload.get("hourly", {})
    times = hourly.get("time", []) or []
    values = hourly.get("relative_humidity_2m", []) or []
    buckets: dict[str, list[float]] = {}
    for t, v in zip(times, values):
        if v is None:
            continue
        buckets.setdefault(t[:10], []).append(float(v))
    return {
        day: (statistics.fmean(vals), min(vals))
        for day, vals in buckets.items()
        if vals
    }


def fetch_series(
    lat: float,
    lon: float,
    tz: str,
    target: dt.date,
    past_days: int = 7,
    use_cache: bool = True,
) -> list[DayWeather]:
    """target を末尾に含む、直近 past_days+1 日ぶんの気象を返す。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = _cache_path(lat, lon, target, past_days)

    payload: dict | None = None
    if use_cache and cache.exists():
        payload = json.loads(cache.read_text(encoding="utf-8"))
    else:
        today = dt.date.today()
        delta = (today - target).days
        if delta > ARCHIVE_LAG_DAYS:
            # 昔の日付。予報APIでは欠測になるのでアーカイブから取る。
            payload = _request_archive(
                lat, lon, tz, target - dt.timedelta(days=past_days), target
            )
        else:
            # target が過去なら past_days を伸ばし、未来なら forecast を伸ばす
            past = max(past_days + max(delta, 0), 1)
            forecast = max(1 - min(delta, 0), 1)
            payload = _request(
                lat, lon, tz, past_days=min(past, 92), forecast_days=min(forecast, 16)
            )
        cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    humidity = _daily_humidity(payload)
    daily = payload["daily"]
    days: list[DayWeather] = []

    for idx, date_str in enumerate(daily["time"]):
        day = dt.date.fromisoformat(date_str)
        if day > target or (target - day).days > past_days:
            continue

        def pick(key: str, default: float = 0.0) -> float:
            seq = daily.get(key) or []
            if idx >= len(seq) or seq[idx] is None:
                return default
            return float(seq[idx])

        rh_mean, rh_min = humidity.get(date_str, (75.0, 60.0))
        tmax = pick("temperature_2m_max", 12.0)
        tmin = pick("temperature_2m_min", 5.0)
        days.append(
            DayWeather(
                date=date_str,
                temp_max=tmax,
                temp_min=tmin,
                temp_mean=pick("temperature_2m_mean", (tmax + tmin) / 2),
                humidity_mean=round(rh_mean, 1),
                humidity_min=round(rh_min, 1),
                precipitation_mm=pick("precipitation_sum"),
                snowfall_cm=pick("snowfall_sum"),
                wind_max_ms=pick("wind_speed_10m_max") / 3.6,  # km/h -> m/s
                sunshine_hours=round(pick("sunshine_duration") / 3600, 1),
                weather_code=int(pick("weather_code")),
            )
        )

    days.sort(key=lambda d: d.date)
    if not days:
        raise RuntimeError(f"{target} の気象データを取得できませんでした")
    return days
