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

import random
import re
from unicodedata import east_asian_width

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
# 折り返し
#
# Instagram は本文を勝手に折り返す。こちらで行の長さを決めておかないと、
# ぶら下げインデントの途中で折れて「（8.0cm）」だけが行頭に落ちる。
# 全角換算で幅を測り、句読点の切れ目で自分から折る。

WRAP_WIDTH = 21        # 全角換算。携帯の本文幅に収まる目安
LABEL_COLUMN = 3       # ラベル欄の幅（全角3文字ぶん）
_BREAK_AFTER = "、。）」・"


_JA_GAP = re.compile(r"(?<=[^\x00-\x7F])\s+(?=[^\x00-\x7F])")


def _ja(text: str) -> str:
    """YAML の折りたたみで入った空白を落とす。和文に空白は要らない。"""
    return _JA_GAP.sub("", " ".join(str(text).split()))


def _width(text: str) -> float:
    return sum(1.0 if east_asian_width(c) in "WFA" else 0.5 for c in text)


def _wrap(text: str, width: float, indent: str = "") -> list[str]:
    """全角換算で折り返す。句読点の直後を優先して折る。"""
    text = text.strip()
    if not text:
        return []
    body = width - _width(indent)
    lines: list[str] = []
    first = True
    while text:
        if _width(text) <= (width if first else body):
            lines.append(("" if first else indent) + text)
            break
        limit = width if first else body
        cut, acc = 0, 0.0
        for i, c in enumerate(text):
            acc += _width(c)
            if acc > limit:
                break
            cut = i + 1
        # 句読点の直後まで戻れるなら、行が多少短くなってもそこで折る。
        # 語の途中で折れるほうが読みにくい。
        nice = max((text.rfind(c, 0, cut) for c in _BREAK_AFTER), default=-1)
        if nice >= cut * 0.3:
            cut = nice + 1
        lines.append(("" if first else indent) + text[:cut].rstrip())
        text = text[cut:].lstrip("　 ")
        first = False
    return lines


def _field(label: str, value: str) -> list[str]:
    """「花材　○○○」の一項目。続きは3文字ぶん下げて揃える。"""
    pad = "　" * max(LABEL_COLUMN - len(label), 1)
    indent = "　" * LABEL_COLUMN
    head = f"{label}{pad}"
    wrapped = _wrap(value, WRAP_WIDTH - LABEL_COLUMN)
    if not wrapped:
        return []
    out = [head + wrapped[0]]
    out += [indent + line for line in wrapped[1:]]
    return out


def _bullet(text: str) -> list[str]:
    """「・主枝　8.0cm　…」の一行。続きは中黒ぶん下げて揃える。"""
    wrapped = _wrap(text, WRAP_WIDTH - 1)
    if not wrapped:
        return []
    return ["・" + wrapped[0]] + ["　" + line for line in wrapped[1:]]


# --------------------------------------------------------------------------
# 各行


def _kazai_lines(arr: Arrangement) -> list[str]:
    lines = _field("花材", arr.name)
    lines += [("　" * LABEL_COLUMN) + arr.latin]
    if arr.accent:
        lines += [("　" * LABEL_COLUMN) + line for line in
                  _wrap(_ja(arr.accent), WRAP_WIDTH - LABEL_COLUMN)]
    return lines


def _kaki_lines(arr: Arrangement) -> list[str]:
    return _field("花器", _ja(arr.vessel))


def _kakei_lines(arr: Arrangement) -> list[str]:
    kinds = "二種生け" if arr.accent else "一種生け"
    return _field("花型", f"{arr.style_label}　{kinds}")


def _yakueda_lines(arr: Arrangement) -> list[str]:
    """役枝は中黒の箇条書きにする。寸法を先に出すと折り返しても読める。"""
    tilt = {
        "直立型": "やや後ろに立てて真とする",
        "傾斜型": "前へ深く倒して傾けを取る",
        "観水型": "低く構え、水面へ臨ませる",
    }[arr.kakei]
    lines = ["役枝"]
    lines += _bullet(f"主枝　{arr.shushi_cm:.1f}cm　{tilt}")
    lines += _bullet(f"客枝　{arr.kyakushi_cm:.1f}cm　前へ四十五度に倒す")
    if arr.chukanshi:
        lines += _bullet(
            f"中間枝　{_kanji_num(arr.chukanshi)}本　主枝と客枝を越えぬよう"
        )
    return lines


def _seki_lines(arr: Arrangement, weather: DayWeather, cfg: dict) -> list[str]:
    # 日付は2行目に漢数字で出ているので、ここでは繰り返さない。
    # 西暦は画像の隅に落款として焼き込んである。
    lines = _field("席", cfg["site"]["name"])
    lines += _field("空", f"{weather.weather_ja}　"
                          f"{weather.temp_min:.1f}〜{weather.temp_max:.1f}℃")
    lines += [("　" * LABEL_COLUMN) +
              f"湿度{weather.humidity_mean:.0f}%　降水{weather.precipitation_mm:.1f}mm"]
    return lines


def _shokudoku_lines(arr: Arrangement) -> list[str]:
    note = str(arr.species.get("note") or "").strip()
    if arr.edibility == "猛毒":
        body = "猛毒。わずかでも口にしないこと"
    elif arr.edibility == "毒":
        body = "毒。口にしないこと"
    elif arr.edibility == "食不適":
        body = "食用には適さない"
    else:
        body = "可食"
    lines = _field("食毒", body)
    if note:
        lines += [("　" * LABEL_COLUMN) + line for line in
                  _wrap(_ja(note), WRAP_WIDTH - LABEL_COLUMN)]
    return lines


# --------------------------------------------------------------------------
# 題（だい）
#
# 一作に付ける名。生花では席の掛物や作品札に短い題を添える。
# ここでは作り手の気分ではなく、その日その土地に実際に起きた天候から取る。
# 季語として成り立つ語だけを並べ、月で使える範囲を限っている。

# (題, 使える月。空なら通年)
_DAI_SNOW = [("雪明り", ()), ("六花", ()), ("深雪", (1, 2, 3)), ("雪の声", ())]
_DAI_WIND_SNOW = [("風花", (12, 1, 2, 3))]
_DAI_FROST = [("霜の朝", ()), ("霜柱", ()), ("朝霜", ())]
_DAI_FOG = [("朝霧", ()), ("霧の底", ()), ("霧籠め", ())]
_DAI_DOWNPOUR = [("雨脚", ()), ("驟雨", (6, 7, 8, 9)), ("氷雨", (11, 12, 1, 2))]
_DAI_RAIN = [
    ("雨後", ()),
    ("村雨", ()),
    ("雨音", ()),
    ("通り雨", ()),
    ("時雨", (10, 11, 12)),
    ("小夜時雨", (10, 11, 12)),
    ("片時雨", (10, 11, 12)),
    ("春雨", (3, 4, 5)),
    ("五月雨", (6, 7)),
    ("秋霖", (9, 10)),
]
_DAI_WIND = [("空風", (11, 12, 1, 2)), ("野分", (8, 9)), ("風の日", ())]
_DAI_CLEAR_COLD = [("寒晴", (12, 1, 2)), ("冬晴", (11, 12, 1, 2)), ("日和", ())]
_DAI_CLEAR = [("晴間", ()), ("日和", ()), ("照り", ())]
_DAI_DAMP = [("湿り", ()), ("露けし", (8, 9, 10)), ("曇り日", ())]
_DAI_PLAIN = [("薄曇", ()), ("鈍色", ()), ("曇り日", ())]


def _dai_pool(weather: DayWeather) -> list[tuple[str, tuple[int, ...]]]:
    """その日の空模様に合う題の候補を返す。上から順に強い条件。"""
    if weather.is_snowy:
        return (_DAI_WIND_SNOW if weather.wind_max_ms >= 7.0 else []) + _DAI_SNOW
    if weather.is_frost:
        return _DAI_FROST
    if weather.weather_code in (45, 48):
        return _DAI_FOG
    if weather.precipitation_mm >= 20.0:
        # 一日で20mmを越える日に「通り雨」では嘘になる。強い雨の題だけ。
        return _DAI_DOWNPOUR
    if weather.is_rainy:
        return _DAI_RAIN
    if weather.wind_max_ms >= 9.0:
        return _DAI_WIND
    if weather.weather_code in (0, 1):
        return _DAI_CLEAR_COLD if weather.temp_max <= 8.0 else _DAI_CLEAR
    if weather.humidity_mean >= 85.0:
        return _DAI_DAMP
    return _DAI_PLAIN


def dai(date: str, weather: DayWeather, avoid: tuple[str, ...] = ()) -> str:
    """その日の題を決める。

    奥能登の冬は雨が続くので、同じ空模様が何日も並ぶ。候補をそのまま
    引くと「時雨」が週に三度出る。直近に使った題は候補から外す。
    外した結果が空になったら、そのときは重なるに任せる。
    """
    month = int(date.split("-")[1])
    pool = [d for d, months in _dai_pool(weather) if not months or month in months]
    fresh = [d for d in pool if d not in avoid]
    pool = fresh or pool or [sekki(date)]
    return random.Random(f"{date}:dai").choice(pool)


# --------------------------------------------------------------------------
# 本体


def build_caption(
    arr: Arrangement,
    weather: DayWeather,
    cfg: dict,
    recent_dai: tuple[str, ...] = (),
) -> str:
    ccfg = cfg["caption"]
    title = str(ccfg.get("title_template", "「{dai}」　{sekki}")).format(
        kanji_date=kanji_date(arr.date),
        sekki=sekki(arr.date),
        dai=dai(arr.date, weather, avoid=recent_dai),
        date=arr.date,
        site_short=cfg["site"]["short_name"],
        name=arr.name,
    )

    tags = list(ccfg.get("hashtags", []))
    if ccfg.get("site_hashtag", True):
        # short_name は「奥能登・輪島」のかたち。後ろの地名だけを拾う。
        place = str(cfg["site"]["short_name"]).split("・")[-1]
        if place and f"#{place}" not in tags:
            # 「#奥能登」の隣に置く。末尾に足すと地名だけ離れて落ち着かない。
            at = tags.index("#奥能登") + 1 if "#奥能登" in tags else len(tags)
            tags.insert(at, f"#{place}")
    if ccfg.get("species_hashtag", True):
        tags.insert(0, f"#{arr.name}")
    # 但し書きは地の文なので自前で折らない。語の途中で折れるより、
    # Instagram の流し込みに任せたほうが読める。
    disclosure = _ja(ccfg.get("disclosure", ""))

    blocks = [
        # 題は節気の名を鉤括弧で括ったもの一行だけ。日付は書かず、
        # 何日の作かは画像の隅の落款に譲る。
        title,
        "\n".join([*_kazai_lines(arr), *_kaki_lines(arr), *_kakei_lines(arr)]),
        "\n".join(_yakueda_lines(arr)),
        "\n".join(_seki_lines(arr, weather, cfg)),
        "\n".join(_shokudoku_lines(arr)),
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
