"""気象から1日ぶんの成長を決めるモデル。

考え方
------
しいたけ（のと115）の子実体発生と肥大は、ざっくり次の条件に支配される。

  * 温度   : 12〜18℃ が最も伸びる。2℃以下でほぼ停止、28℃以上で生育不良。
  * 湿度   : 85〜95% で良好。乾くと肥大が止まり、傘表面に亀裂が入る。
  * 水分   : 直近の降水（＝散水・しけ）が発生の引き金になる。
  * 風     : 強風は乾燥を招き、肥大を鈍らせる。
  * 低温蓄積: 低温でゆっくり育つほど傘が肉厚になる（冬菇・のとてまり的評価）。

これらを 0〜1 の係数に落とし、基準速度に掛けて「1日の成長ポイント」を出す。
累積 100pt で収穫適期。収穫したら休眠に戻り、次のフラッシュを待つ。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from .weather import DayWeather


@dataclass
class GrowthFactors:
    temperature: float
    humidity: float
    moisture: float
    wind: float

    @property
    def combined(self) -> float:
        return self.temperature * self.humidity * self.moisture * self.wind


@dataclass
class DayResult:
    date: str
    stage_key: str
    stage_label: str
    stage_index: int
    points: float          # その日の成長ポイント
    total_points: float    # 累積
    progress_in_stage: float
    cap_diameter_mm: float
    stem_length_mm: float
    cap_opening: float     # 0=閉じている 1=完全開傘
    thickness: float       # 0=薄い 1=肉厚
    count: int             # 発生している子実体の数
    dormant: bool
    dormant_days: int
    cycle: int
    day_index: int         # 観測開始からの通算日数
    harvested: bool
    flush_started: bool
    factors: GrowthFactors
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "stage_key": self.stage_key,
            "stage_label": self.stage_label,
            "stage_index": self.stage_index,
            "points": round(self.points, 2),
            "total_points": round(self.total_points, 2),
            "progress_in_stage": round(self.progress_in_stage, 3),
            "cap_diameter_mm": round(self.cap_diameter_mm, 1),
            "stem_length_mm": round(self.stem_length_mm, 1),
            "cap_opening": round(self.cap_opening, 3),
            "thickness": round(self.thickness, 3),
            "count": self.count,
            "dormant": self.dormant,
            "dormant_days": self.dormant_days,
            "cycle": self.cycle,
            "day_index": self.day_index,
            "harvested": self.harvested,
            "flush_started": self.flush_started,
            "factors": {
                "temperature": round(self.factors.temperature, 3),
                "humidity": round(self.factors.humidity, 3),
                "moisture": round(self.factors.moisture, 3),
                "wind": round(self.factors.wind, 3),
                "combined": round(self.factors.combined, 3),
            },
            "notes": self.notes,
        }


# --------------------------------------------------------------------------
# 係数


def temperature_factor(temp_mean: float, cfg: dict) -> float:
    lo, hi = cfg["min_temp_c"], cfg["max_temp_c"]
    if temp_mean <= lo:
        return 0.05
    if temp_mean >= hi:
        return 0.0
    peak, sigma = cfg["optimal_temp_c"], cfg["temp_sigma"]
    return math.exp(-((temp_mean - peak) ** 2) / (2 * sigma**2))


def humidity_factor(humidity_mean: float, cfg: dict) -> float:
    optimal, floor = cfg["optimal_humidity"], cfg["humidity_floor"]
    if humidity_mean >= optimal:
        return 1.0
    if humidity_mean <= floor:
        return 0.1
    span = optimal - floor
    return 0.1 + 0.9 * ((humidity_mean - floor) / span) ** 1.3


def moisture_factor(recent: Sequence[DayWeather], cfg: dict) -> float:
    """直近の降水累積を原木・菌床の含水率の代理として使う。0.45〜1.25。"""
    window = cfg["rain_window_days"]
    total = sum(d.precipitation_mm for d in recent[-window:])
    ratio = min(total / cfg["rain_full_mm"], 1.0)
    return 0.45 + 0.8 * ratio


def wind_factor(wind_ms: float, cfg: dict) -> float:
    threshold = cfg["wind_penalty_threshold_ms"]
    if wind_ms <= threshold:
        return 1.0
    return max(0.55, 1.0 - (wind_ms - threshold) * 0.05)


def compute_factors(recent: Sequence[DayWeather], cfg: dict) -> GrowthFactors:
    today = recent[-1]
    return GrowthFactors(
        temperature=temperature_factor(today.temp_mean, cfg),
        humidity=humidity_factor(today.humidity_mean, cfg),
        moisture=moisture_factor(recent, cfg),
        wind=wind_factor(today.wind_max_ms, cfg),
    )


# --------------------------------------------------------------------------
# ステージと見た目


def stage_for(total: float, stages: list[dict], dormant: bool) -> tuple[int, dict]:
    if dormant or total <= 0:
        return 0, stages[0]
    chosen_idx, chosen = 0, stages[0]
    for idx, stage in enumerate(stages):
        if total >= stage["min"]:
            chosen_idx, chosen = idx, stage
    return chosen_idx, chosen


def morphology(total: float, thickness: float, count: int) -> dict[str, float]:
    """累積ポイントから見た目の寸法を決める。

    傘径は収穫期に 55〜85mm 程度、肉厚度が高いほど太く短い軸になる。
    """
    t = max(0.0, min(total, 110.0)) / 100.0
    # 傘はシグモイド的に肥大
    cap = 78.0 / (1 + math.exp(-7.5 * (t - 0.52)))
    cap *= 0.82 + 0.30 * thickness
    # 軸は前半に伸び、後半は止まる。肉厚個体ほど短い。
    stem = 46.0 * (1 - math.exp(-3.0 * t)) * (1.18 - 0.42 * thickness)
    # 開傘は 0.78 を超えてから進む
    opening = 0.0 if t < 0.78 else min(1.0, (t - 0.78) / 0.30)
    opening *= 1.0 - 0.35 * thickness  # 肉厚だと開きにくい
    return {
        "cap_diameter_mm": max(1.5, cap),
        "stem_length_mm": max(1.0, stem),
        "cap_opening": max(0.0, min(1.0, opening)),
    }


# --------------------------------------------------------------------------
# 1日ぶんの前進


def _flush_ready(recent: Sequence[DayWeather], state: dict, cfg: dict) -> tuple[bool, list[str]]:
    trig = cfg["flush_trigger"]
    notes: list[str] = []
    dormant_days = state.get("dormant_days", 0)

    if dormant_days < trig["dormant_min_days"]:
        return False, notes

    if dormant_days >= trig["forced_dormant_days"]:
        notes.append("休眠が長引いたため自然発生")
        return True, notes

    today = recent[-1]
    window = recent[-min(len(recent), cfg["rain_window_days"]):]
    rain = sum(d.precipitation_mm for d in window)
    chilled = today.temp_min <= trig["chill_temp_c"]
    watered = rain >= trig["required_rain_mm"]

    if chilled and watered:
        notes.append(f"低温刺激（最低{today.temp_min:.1f}℃）と降水{rain:.1f}mmで発生開始")
        return True, notes
    return False, notes


def advance(
    recent: Sequence[DayWeather],
    state: dict,
    cfg: dict,
    stages: list[dict],
    seed: str | None = None,
) -> DayResult:
    """state を1日ぶん進めて DayResult を返す（state は破壊的に更新する）。"""
    today = recent[-1]
    rng = random.Random(seed or today.date)
    gcfg = cfg
    factors = compute_factors(recent, gcfg)

    notes: list[str] = []
    dormant = state.get("dormant", True)
    total = float(state.get("total_points", 0.0))
    thickness = float(state.get("thickness", 0.35))
    count = int(state.get("count", 0))
    cycle = int(state.get("cycle", 1))
    day_index = int(state.get("day_index", 0)) + 1
    dormant_days = int(state.get("dormant_days", 0))
    flush_started = False
    harvested = False

    # --- 肉厚度の更新（低温で育つほど厚くなる）
    tcfg = gcfg["thickness"]
    if today.temp_mean <= tcfg["cold_day_temp_c"]:
        thickness = min(1.0, thickness + tcfg["gain_per_cold_day"] * factors.humidity)
    else:
        thickness = max(0.0, thickness - tcfg["loss_per_warm_day"])

    # --- 休眠中なら発生判定だけ行う
    if dormant:
        dormant_days += 1
        state["dormant_days"] = dormant_days
        ready, flush_notes = _flush_ready(recent, state, gcfg)
        notes.extend(flush_notes)
        if ready:
            dormant = False
            flush_started = True
            dormant_days = 0
            total = 0.5
            thickness = 0.30
            # 原木の輪切りから出る数。条件が良いほど多い。
            lo = int(gcfg.get("count_min", 2))
            hi = int(gcfg.get("count_max", 9))
            base_count = lo + int(round((hi - lo) * factors.combined))
            count = max(lo, min(hi, base_count + rng.randint(-1, 1)))
            notes.append(f"{count}本の原基を確認")
        else:
            notes.append("菌糸が蔓延中。発生はまだ")

        points = 0.0
    else:
        # --- 生育中
        points = gcfg["base_rate"] * factors.combined
        # 日ごとの微小なゆらぎ（±8%）。日付シードなので再実行しても同じ。
        points *= 1.0 + rng.uniform(-0.08, 0.08)
        points = max(0.0, points)
        total += points

        if today.temp_mean >= gcfg["max_temp_c"]:
            notes.append("高温で生育停止")
        elif factors.temperature < 0.25:
            notes.append("低温のため歩みが遅い")
        if factors.humidity < 0.45:
            notes.append("乾燥気味。傘の表面に亀裂が入りはじめる")
        if today.is_rainy:
            notes.append("雨。傘が濡れて色が濃い")
        if today.is_snowy:
            notes.append("雪。白いものが積もっている")
        if today.is_frost:
            notes.append("氷点下。縁がわずかに締まる")
        if factors.wind < 0.8:
            notes.append(f"強風（最大{today.wind_max_ms:.1f}m/s）で乾きやすい")

        if total >= gcfg["harvest_threshold"]:
            harvested = True
            notes.append("収穫適期に到達")

    morph = morphology(total, thickness, count)
    stage_idx, stage = stage_for(total, stages, dormant)

    result = DayResult(
        date=today.date,
        stage_key=stage["key"],
        stage_label=stage["label"],
        stage_index=stage_idx,
        points=points,
        total_points=total,
        progress_in_stage=_progress_in_stage(total, stage_idx, stages),
        cap_diameter_mm=morph["cap_diameter_mm"],
        stem_length_mm=morph["stem_length_mm"],
        cap_opening=morph["cap_opening"],
        thickness=thickness,
        count=count,
        dormant=dormant,
        dormant_days=dormant_days,
        cycle=cycle,
        day_index=day_index,
        harvested=harvested,
        flush_started=flush_started,
        factors=factors,
        notes=notes,
    )

    # --- state を書き戻す（収穫したら次サイクルの休眠へ）
    if harvested:
        state.update(
            dormant=True,
            dormant_days=0,
            total_points=0.0,
            thickness=0.35,
            count=0,
            cycle=cycle + 1,
        )
    else:
        state.update(
            dormant=dormant,
            dormant_days=dormant_days,
            total_points=total,
            thickness=thickness,
            count=count,
            cycle=cycle,
        )
    state["day_index"] = day_index
    state["last_date"] = today.date
    return result


def _progress_in_stage(total: float, stage_idx: int, stages: list[dict]) -> float:
    lo = stages[stage_idx]["min"]
    hi = stages[stage_idx + 1]["min"] if stage_idx + 1 < len(stages) else lo + 10.0
    if hi <= lo:
        return 1.0
    return max(0.0, min(1.0, (total - lo) / (hi - lo)))
