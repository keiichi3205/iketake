"""Instagram キャプションの組み立て。

生花の作品札・稽古記録にならう
------------------------------
いけばなの展覧会で作品に添えられる札は、おおむね

    花材 ／ 花器 ／ 花型（様式）／ 作者

の四つを並べる。稽古の記録ではそこに役枝の配りと席・日付が加わる。
生茸のキャプションもこれに倣い、次の順で書く。

    生茸　（日付・節気）
    花材　和名　学名
    　　　添えの草木
    花器
    花型　様式・花型（一種生け／二種生け）
    配り　主枝・客枝・中間枝
    席　　場所と日付
    空　　その日の気象
    食毒　可食か、毒か
    ※　　AI生成であることの明示
    （ハッシュタグ）

役枝の比率（客枝は主枝の約三分の一、中間枝は主枝の半ばを越えない）は
小原流の盛花で一般に教えられている配りに倣っている。ただし典拠は
愛好家の稽古記録であって家元の教材ではないので、数値は目安。
"""

from __future__ import annotations

from .species import Arrangement
from .weather import DayWeather

MAX_LEN = 2200  # Instagram のキャプション上限

_KANJI = "〇一二三四五六七八九"


def _kanji_num(n: int) -> str:
    """1〜31 を漢数字にする（十二、二十五 のかたち）。"""
    if n < 10:
        return _KANJI[n]
    if n == 10:
        return "十"
    tens, ones = divmod(n, 10)
    head = "十" if tens == 1 else _KANJI[tens] + "十"
    return head + (_KANJI[ones] if ones else "")


def kanji_date(date: str) -> str:
    _, m, d = date.split("-")
    return f"{_kanji_num(int(m))}月{_kanji_num(int(d))}日"


# 二十四節気。日付は年によって一日前後するため目安。
_SEKKI = [
    ((1, 6), "小寒"), ((1, 20), "大寒"), ((2, 4), "立春"), ((2, 19), "雨水"),
    ((3, 5), "啓蟄"), ((3, 20), "春分"), ((4, 5), "清明"), ((4, 20), "穀雨"),
    ((5, 5), "立夏"), ((5, 21), "小満"), ((6, 6), "芒種"), ((6, 21), "夏至"),
    ((7, 7), "小暑"), ((7, 23), "大暑"), ((8, 7), "立秋"), ((8, 23), "処暑"),
    ((9, 8), "白露"), ((9, 23), "秋分"), ((10, 8), "寒露"), ((10, 23), "霜降"),
    ((11, 7), "立冬"), ((11, 22), "小雪"), ((12, 7), "大雪"), ((12, 22), "冬至"),
]


def sekki(date: str) -> str:
    _, m, d = (int(x) for x in date.split("-"))
    current = "冬至"  # 1/1〜1/5 は前年の冬至のうち
    for (sm, sd), name in _SEKKI:
        if (m, d) >= (sm, sd):
            current = name
    return current


# --------------------------------------------------------------------------
# 各行


def _kazai_lines(arr: Arrangement) -> list[str]:
    lines = [f"花材　{arr.name}　{arr.latin}"]
    if arr.accent:
        lines.append(f"　　　{arr.accent}")
    return lines


def _kakei_line(arr: Arrangement) -> str:
    kinds = "二種生け" if arr.accent else "一種生け"
    return f"花型　{arr.style_label}（{kinds}）"


def _kubari_lines(arr: Arrangement) -> list[str]:
    tilt = {
        "直立型": "やや後ろに立てて真とする",
        "傾斜型": "前へ深く倒して傾けを取る",
        "観水型": "低く構え、水面へ臨ませる",
    }[arr.kakei]
    lines = [
        f"配り　主枝　{arr.name}を一本、{tilt}（{arr.shushi_cm:.1f}cm）",
        f"　　　客枝　主枝の三分の一を前へ四十五度（{arr.kyakushi_cm:.1f}cm）",
    ]
    if arr.chukanshi:
        lines.append(
            f"　　　中間枝　{_kanji_num(arr.chukanshi)}本。"
            "高さは主枝を、前後は客枝を越えぬよう"
        )
    return lines


def _seki_lines(arr: Arrangement, weather: DayWeather, cfg: dict) -> list[str]:
    y, m, d = arr.date.split("-")
    return [
        f"席　　{cfg['site']['name']}　{int(y)}年{int(m)}月{int(d)}日",
        f"空　　{weather.weather_ja}　{weather.temp_min:.1f}〜{weather.temp_max:.1f}℃　"
        f"湿度{weather.humidity_mean:.0f}%　降水{weather.precipitation_mm:.1f}mm",
    ]


def _shokudoku_line(arr: Arrangement) -> str:
    note = str(arr.species.get("note") or "").strip()
    if arr.edibility == "猛毒":
        body = "猛毒。わずかでも口にしないこと。姿を見るためだけに生けた"
    elif arr.edibility == "毒":
        body = "毒。口にしないこと。姿を見るためだけに生けた"
    elif arr.edibility == "食不適":
        body = "食用には適さない"
    else:
        body = "可食"
    if note:
        body = f"{body}（{note}）"
    return f"食毒　{body}"


# --------------------------------------------------------------------------
# 本体


def build_caption(arr: Arrangement, weather: DayWeather, cfg: dict) -> str:
    ccfg = cfg["caption"]
    title = str(ccfg.get("title_template", "生茸　{kanji_date}　{sekki}")).format(
        kanji_date=kanji_date(arr.date),
        sekki=sekki(arr.date),
        date=arr.date,
        site_short=cfg["site"]["short_name"],
        name=arr.name,
    )

    tags = list(ccfg.get("hashtags", []))
    if ccfg.get("species_hashtag", True):
        tags.insert(0, f"#{arr.name}")
    disclosure = " ".join(str(ccfg.get("disclosure", "")).split())

    blocks = [
        title,
        "\n".join([*_kazai_lines(arr), f"花器　{arr.vessel}", _kakei_line(arr)]),
        "\n".join(_kubari_lines(arr)),
        "\n".join(_seki_lines(arr, weather, cfg)),
        _shokudoku_line(arr),
        disclosure,
        " ".join(tags),
    ]
    caption = "\n\n".join(b for b in blocks if b)

    if len(caption) > MAX_LEN:
        caption = caption[: MAX_LEN - 1].rstrip() + "…"
    return caption


def build_alt_text(arr: Arrangement, weather: DayWeather, cfg: dict) -> str:
    """視覚障害のある人向けの代替テキスト。見えているものだけを書く。"""
    wet = "濡れて艶がある。" if arr.wet else ""
    accent = f"{arr.accent}を添えている。" if arr.accent else ""
    # 図鑑の vessel は「〜に〜を敷く」のような一文なので、助詞で繋がない。
    return (
        f"{arr.vessel}。そこに{arr.name}を{arr.count}本生けた、"
        f"{arr.style_label}のいけばな。"
        f"{wet}{accent}"
        f"背景は薄墨色、手前は暗い拭き漆の卓。"
        f"斜め上からの柔らかな光が一本ずつの形を見せている。"
        f"AIで生成した画像。"
    )[:1000]
