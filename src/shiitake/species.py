"""その日に生ける一種を選び、役枝の配りを決める。

成長日記ではないので、ここに「育つ」概念はない。あるのは

  その月に実際に出る種のうち、その日の空にふさわしい一種を選ぶ
  → 種に合わせた器を取り合わせる
  → 盛花・瓶花の作法に従って役枝（主枝・客枝・中間枝）を配る

という一日ぶんの「生け」だけである。同じ日付なら何度走らせても
同じ取り合わせになるよう、乱数は日付でシードする。

役枝の寸法について
------------------
小原流の盛花では、客枝は主枝の約三分の一、中間枝は左右に主枝の
半分を超えず、高さは主枝を、前後は客枝を超えない——という配りが
一般に教えられている。ここでも同じ比率を使っているが、出典は
愛好家の記録であって家元の教材ではない。数値は目安として扱う。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml

from .config import PROJECT_ROOT
from .weather import DayWeather

CATALOG_PATH = PROJECT_ROOT / "config" / "mushrooms.yaml"

# 花型（小原流の呼び方に合わせる）
MORIBANA = "盛花"
HEIKA = "瓶花"
UPRIGHT = "直立型"
SLANTING = "傾斜型"
WATER_VIEW = "観水型"

# 器の形から様式を見分ける手がかり
_HEIKA_VESSEL = ("花入", "壺", "徳利", "筒型")
# 姿が傾く・垂れる・横たわる種
_SLANTING_HINT = ("垂れ", "横たえ", "横たわ", "波打", "重な", "覆瓦", "笠を広げ", "反り返")
_WATER_HINT = ("水を張", "浅く水", "水面")


# --------------------------------------------------------------------------
# 図鑑


@lru_cache(maxsize=4)
def load_catalog(path: str | None = None) -> tuple[dict[str, Any], ...]:
    target = Path(path) if path else CATALOG_PATH
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    species = data.get("species") or []
    if not species:
        raise RuntimeError(f"図鑑に種が入っていません: {target}")
    for s in species:
        for key in ("id", "name", "latin", "months", "edibility", "appearance", "vessel"):
            if not s.get(key):
                raise RuntimeError(f"図鑑の {s.get('id', '?')} に {key} がありません")
    return tuple(species)


def find(species_id: str, path: str | None = None) -> dict[str, Any]:
    for s in load_catalog(path):
        if s["id"] == species_id:
            return s
    raise KeyError(f"図鑑に {species_id} は居ません")


def in_season(species: dict, month: int) -> bool:
    return month in species["months"]


# --------------------------------------------------------------------------
# 取り合わせ


@dataclass
class Arrangement:
    """その日の一作。画像生成とキャプションの両方がこれだけを見る。"""

    date: str
    species: dict[str, Any]
    style: str              # 盛花 / 瓶花
    kakei: str              # 直立型 / 傾斜型 / 観水型
    vessel: str
    accent: str
    shushi_cm: float        # 主枝（いちばん高い一本）
    kyakushi_cm: float      # 客枝（主枝の約三分の一、前へ倒す）
    chukanshi: int          # 中間枝の本数
    wet: bool               # 濡れた姿に生けるか
    notes: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        """生ける本数。主枝＋客枝＋中間枝。"""
        return 2 + self.chukanshi

    @property
    def style_label(self) -> str:
        return f"{self.style}・{self.kakei}"

    @property
    def name(self) -> str:
        return str(self.species["name"])

    @property
    def latin(self) -> str:
        return str(self.species["latin"])

    @property
    def edibility(self) -> str:
        return str(self.species["edibility"])

    @property
    def dangerous(self) -> bool:
        return self.edibility in {"毒", "猛毒"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "species_id": self.species["id"],
            "name": self.name,
            "latin": self.latin,
            "edibility": self.edibility,
            "style": self.style,
            "kakei": self.kakei,
            "style_label": self.style_label,
            "vessel": self.vessel,
            "accent": self.accent,
            "shushi_cm": round(self.shushi_cm, 1),
            "kyakushi_cm": round(self.kyakushi_cm, 1),
            "chukanshi": self.chukanshi,
            "count": self.count,
            "wet": self.wet,
            "notes": self.notes,
        }


# --------------------------------------------------------------------------
# 寸法


_SIZE_RE = re.compile(r"(高さ|傘|径|全長)?\s*([\d.]+)\s*[〜~−\-]\s*([\d.]+)\s*cm")


def parse_size_cm(size: str) -> tuple[float, float]:
    """図鑑の size 欄から「立ち上がりの高さ」の範囲(cm)を読む。

    傘径・径で書かれている種は、立てたときの高さを径の 1.25 倍と見積もる。
    """
    m = _SIZE_RE.search(str(size or ""))
    if not m:
        return 4.0, 9.0
    kind, lo, hi = m.group(1), float(m.group(2)), float(m.group(3))
    if kind in {"傘", "径"}:
        lo, hi = lo * 1.25, hi * 1.25
    return lo, max(hi, lo + 0.5)


def _yakueda(size: str, rng: random.Random) -> tuple[float, float, int]:
    """主枝・客枝・中間枝の本数を決める。"""
    lo, hi = parse_size_cm(size)
    # 主枝は範囲の上寄り（見応えのある一本を真に使う）
    shushi = lo + (hi - lo) * rng.uniform(0.62, 1.0)
    # 客枝は主枝の約三分の一
    kyakushi = shushi * rng.uniform(0.30, 0.38)
    # 小さい種は数で見せ、大きい種は本数を抑える
    if shushi >= 14:
        chukanshi = rng.randint(1, 2)
    elif shushi >= 7:
        chukanshi = rng.randint(2, 3)
    else:
        chukanshi = rng.randint(3, 5)
    return round(shushi, 1), round(max(kyakushi, 0.6), 1), chukanshi


# --------------------------------------------------------------------------
# 様式と花型


def _style_and_kakei(species: dict, wet: bool, rng: random.Random) -> tuple[str, str]:
    vessel = str(species.get("vessel", ""))
    appearance = str(species.get("appearance", ""))
    blob = vessel + appearance

    style = HEIKA if any(k in vessel for k in _HEIKA_VESSEL) else MORIBANA
    slanting = any(k in blob for k in _SLANTING_HINT)
    water = any(k in vessel for k in _WATER_HINT)

    # 観水型は水面を見せる花型。水を張る器で、濡れた姿に生ける日だけ。
    if style == MORIBANA and water and wet:
        return style, WATER_VIEW
    if slanting:
        return style, SLANTING
    return style, rng.choice([UPRIGHT, UPRIGHT, SLANTING])


# --------------------------------------------------------------------------
# 選定


def _weather_weight(species: dict, weather: DayWeather) -> tuple[float, list[str]]:
    """その日の空に合うかどうかで重みを付ける。"""
    notes: list[str] = []
    w = 1.0
    wet_species = bool(species.get("wet"))
    rainy = weather.is_rainy or weather.precipitation_mm >= 1.0
    humid = weather.humidity_mean >= 85.0
    dry = weather.humidity_mean <= 62.0

    if wet_species:
        if rainy:
            w *= 3.0
            notes.append("雨。濡れて艶の出る種を選ぶ")
        elif humid:
            w *= 1.8
        elif dry:
            w *= 0.35
    else:
        if rainy:
            w *= 0.8
        elif dry:
            w *= 1.3

    if weather.is_snowy and species.get("habitat") == "地上生":
        w *= 0.6  # 雪の日に地面から立つ姿は選びにくい
        notes.append("雪。地上生より材上生を取る")
    return w, notes


def _weighted_pick(items: Sequence[tuple[dict, float]], rng: random.Random) -> dict:
    total = sum(w for _, w in items)
    if total <= 0:
        return rng.choice([s for s, _ in items])
    threshold = rng.uniform(0, total)
    acc = 0.0
    for species, w in items:
        acc += w
        if acc >= threshold:
            return species
    return items[-1][0]


def recent_ids(history: Iterable[dict], limit: int) -> list[str]:
    """直近に生けた種の id を、新しい順に並べて返す。"""
    ids: list[str] = []
    for record in reversed(list(history)):
        sid = (record.get("arrangement") or {}).get("species_id") or record.get("species_id")
        if sid:
            ids.append(str(sid))
        if len(ids) >= limit:
            break
    return ids


def _least_recent(candidates: list[dict], recent: list[str], keep: int) -> list[dict]:
    """最後に生けてから遠い順に並べ、前半だけを残す。

    図鑑に対して日数が多いと、季節の候補はいずれ全部が「直近に生けた種」に
    なる。そこで単純に除外するのではなく、最後に生けた日が古い順に並べて
    古い側だけを残す。こうすると候補が尽きても同じ種が二日続かない。
    """
    def age(species: dict) -> int:
        try:
            return recent.index(species["id"])   # 0 が最も新しい
        except ValueError:
            return len(recent) + 1               # 一度も生けていない
    ordered = sorted(candidates, key=lambda s: -age(s))
    return ordered[: max(keep, 1)]


def select(
    date: str,
    weather: DayWeather,
    cfg: dict,
    history: Iterable[dict] = (),
    species_id: str | None = None,
) -> Arrangement:
    """その日の一作を決める。species_id を渡せばそれを生ける（手で選ぶとき）。"""
    acfg = cfg.get("arrangement", {})
    catalog = load_catalog(acfg.get("catalog"))
    rng = random.Random(f"{date}:ikebana")
    month = int(date.split("-")[1])
    notes: list[str] = []

    if species_id:
        chosen = find(species_id, acfg.get("catalog"))
        notes.append("種は手で指定")
    else:
        seasonal = [s for s in catalog if in_season(s, month)]
        if not seasonal:
            seasonal = [s for s in catalog if len(s["months"]) >= 12] or list(catalog)
            notes.append("当月に出る種が図鑑に無く、通年の種から選ぶ")

        # 直近に生けた種は避ける。候補が尽きたら、最後に生けてから遠い順に絞る。
        avoid_days = int(acfg.get("avoid_repeat_days", 21))
        recent = recent_ids(history, avoid_days)
        fresh = [s for s in seasonal if s["id"] not in recent]
        if len(fresh) >= 2:
            seasonal = fresh
        else:
            if fresh:
                notes.append("当月の種をひと巡りした")
            else:
                notes.append("当月の種をひと巡りし、間の開いた種から選ぶ")
            seasonal = _least_recent(seasonal, recent, max(len(seasonal) // 2, 2))

        weighted: list[tuple[dict, float]] = []
        for s in seasonal:
            w, wnotes = _weather_weight(s, weather)
            weighted.append((s, w))
            if wnotes and w > 1.0:
                notes.extend(wnotes)
        chosen = _weighted_pick(weighted, rng)

    notes = list(dict.fromkeys(notes))  # 重複を落とす

    wet = bool(chosen.get("wet")) and (
        weather.is_rainy or weather.precipitation_mm >= 1.0 or weather.humidity_mean >= 88.0
    )
    style, kakei = _style_and_kakei(chosen, wet, rng)
    shushi, kyakushi, chukanshi = _yakueda(chosen.get("size", ""), rng)

    accent = str(chosen.get("accent") or "").strip()
    if accent in {"なし", "無し", "-"}:
        accent = ""      # 一種生け。添えを置かない種もある
    elif not accent:
        accent = _season_accent(month, cfg, rng)

    if chosen.get("edibility") in {"毒", "猛毒"}:
        notes.append("毒のある種。姿を見るためだけに生ける")

    return Arrangement(
        date=date,
        species=chosen,
        style=style,
        kakei=kakei,
        vessel=str(chosen["vessel"]),
        accent=accent,
        shushi_cm=shushi,
        kyakushi_cm=kyakushi,
        chukanshi=chukanshi,
        wet=wet,
        notes=notes,
    )


def _season_accent(month: int, cfg: dict, rng: random.Random) -> str:
    for group in cfg.get("season_accents", []):
        if month in group.get("months", []):
            items = group.get("items") or []
            if items:
                return str(rng.choice(items))
    return ""


# --------------------------------------------------------------------------
# 図鑑の見通し（cli から使う）


def season_table(cfg: dict | None = None) -> list[tuple[int, list[str]]]:
    catalog = load_catalog((cfg or {}).get("arrangement", {}).get("catalog"))
    out = []
    for month in range(1, 13):
        names = [s["name"] for s in catalog if in_season(s, month)]
        out.append((month, names))
    return out
