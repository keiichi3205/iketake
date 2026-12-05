"""OpenAI Images API を使った定点観測画像の生成と合成。

定点性の担保
------------
毎日まったく同じ構図にするため、次の二段構えを取る。

1. **マスク編集**  ベース写真とマスクを `/v1/images/edits` に渡し、
   マスクの白い領域（＝しいたけが出る範囲）だけを描き替えさせる。
2. **ローカル再合成**  返ってきた画像を、マスク境界をぼかしたうえで
   ベース写真に貼り戻す。マスク外は元写真のピクセルがそのまま残るので、
   袋のしわ・背景・光の当たり方が日によってブレない。

これにより「同じ菌床を毎日同じ位置から撮っている」感触が出る。
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .config import env, resolve
from .growth import DayResult
from .weather import DayWeather

API_URL = "https://api.openai.com/v1/images/edits"

FONT_CANDIDATES = [
    "/System/Library/Fonts/ヒラギノ角ゴシック W5.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


# --------------------------------------------------------------------------
# プロンプト組み立て（生茸＝いけばなとしてのしいたけ）


def _season_accent(date: str, cfg: dict) -> str:
    """その月に生けられている添え。月のあいだは同じものが据えられている。"""
    year, month = int(date[:4]), int(date[5:7])
    for group in cfg.get("season_accents", []):
        if month in group.get("months", []):
            items = group.get("items") or []
            if items:
                return items[(year * 12 + month) % len(items)]
    return ""


def _size_phrase(result: DayResult) -> str:
    if result.dormant:
        return "きのこはまだ一本も出ていない"
    return (
        f"傘の直径はおよそ{result.cap_diameter_mm:.0f}mm、"
        f"軸の長さはおよそ{result.stem_length_mm:.0f}mm、全部で{result.count}本"
    )


def _arrangement_phrase(result: DayResult) -> str:
    """いけばなの骨格（真・副・体）で子実体の配置を指示する。"""
    n = result.count
    if n <= 2:
        return "一本が高く立ち、もう一本が低く手前に伏せる。二本は決して並ばない"
    if n <= 4:
        return (
            "最も高い一本が全体の軸となり、それを受けるように中くらいの一本が斜めに出て、"
            "低い一本が手前に伏せる。三本の高さと向きはすべて異なる"
        )
    return (
        "最も高い一本を頂点に、高さの違う数本が木口と樹皮から放射状に出ている。"
        "互いに重ならず、それぞれの傘が独立して見える。全体の輪郭は左右非対称"
    )


def _opening_phrase(result: DayResult) -> str:
    o = result.cap_opening
    if o <= 0.02:
        return "傘は完全に内側へ巻き込まれ、まだ膜が張っている"
    if o < 0.35:
        return "傘の縁がわずかにほどけはじめ、内巻きが緩んでいる"
    if o < 0.75:
        return "傘が半分ほど開き、ひだが斜めから見える"
    return "傘がほぼ水平に開き、白いひだがはっきり見えている"


def _thickness_phrase(result: DayResult) -> str:
    t = result.thickness
    if t > 0.7:
        return (
            "低温でゆっくり育ったため傘は厚く半球状に盛り上がり、"
            "濃い焦茶の地に、中心寄りだけ白い亀裂が不規則に入っている"
        )
    if t > 0.4:
        return "傘はやや肉厚で、濃い茶褐色の地に白い鱗片がまばらに点在している"
    return "傘は薄めで、表面はなめらかな明るい褐色"


def _weather_phrase(weather: DayWeather, result: DayResult) -> str:
    bits = []
    if weather.is_rainy:
        bits.append("木口と樹皮がしっとり濡れ、水盤の水面がわずかに揺れている")
    elif weather.humidity_mean < 55:
        bits.append("木口が乾き気味で、苔の色がやや褪せている")
    else:
        bits.append("木口がうっすら湿っている")

    if weather.is_snowy:
        bits.append("外は雪で、光は青白く硬さを失っている")
    elif weather.is_frost:
        bits.append("冷えた朝の、澄んで張りつめた光")
    elif weather.sunshine_hours >= 5:
        bits.append("斜めから差す明るい光で、影の輪郭がやや締まっている")
    else:
        bits.append("曇天の、ごく柔らかい拡散光")
    return "。".join(bits)


def _flat(cfg: dict, key: str) -> str:
    return " ".join(str(cfg["image"].get(key, "")).split())


def build_prompt(result: DayResult, weather: DayWeather, cfg: dict) -> str:
    icfg = cfg["image"]
    scene = " ".join(str(icfg.get("scene", "")).split())
    style = " ".join(str(icfg.get("style", "")).split())
    realism = _flat(cfg, "realism")
    photographic = _flat(cfg, "photographic")
    accent = _season_accent(result.date, cfg)
    cultivar = cfg["cultivar"]["name"]

    if result.dormant:
        body = f"{scene} 原木からはきのこが一本も出ていない。木口の年輪と樹皮の質感だけが見える。"
    else:
        body = (
            f"{scene} 品種は{cultivar}のしいたけ。原木の木口と樹皮から子実体が出ている。"
            f"{_size_phrase(result)}。{_arrangement_phrase(result)}。"
            f"{_opening_phrase(result)}。{_thickness_phrase(result)}。\n"
            "しいたけの色: 傘の表面は茶色〜濃い茶褐色（白いきのこではない）。"
            "幼菌ほど色が濃く球形に近い。傘の裏のひだは白〜クリーム色。軸は白く太い。\n"
            f"{realism}"
        )

    if accent:
        body += (
            f"\n添え: 水盤の脇に生けられているのは{accent}だけ。"
            "前の季節の草花はすでに取り除かれており、他の草木を足さないこと。"
            "主役はあくまできのこで、添えは脇に静かに控える。"
        )

    return (
        f"{body}\n{_weather_phrase(weather, result)}。\n"
        "重要: 元画像の構図・カメラ位置・焦点距離・背景・水盤の形と位置・光の向きを"
        "一切変えないこと。原木の位置と傾き、木口の年輪、樹皮の割れ方もそのまま保つこと。"
        "変更してよいのは、原木から出るきのこの有無・大きさ・開き具合、添えの草木、"
        "そして濡れ具合だけ。\n"
        f"{style} {photographic} "
        "文字・ロゴ・ウォーターマーク・人物・手・イラスト調の表現を一切入れないこと。"
    )


def build_refine_prompt(result: DayResult, weather: DayWeather, cfg: dict) -> str:
    """第2パス用。

    「描き直す」と指示すると造形まで作り変えてしまうので、
    「同じ被写体を、より高解像度のカメラで撮り直した一枚」と枠を与える。
    足すのは前の解像度で潰れていた微細構造だけ、と範囲を限る。
    """
    cultivar = cfg["cultivar"]["name"]
    wet = "表面と亀裂の内側に水滴が残り、" if weather.is_rainy else ""
    return (
        f"これは{cultivar}のしいたけを写した写真である。"
        "同じ被写体・同じ瞬間を、より高解像度のカメラで撮り直した一枚に置き換えること。\n"
        "絶対に変えないもの: きのこの本数・位置・大きさ・向き・傾き・傘の輪郭と全体の色調。"
        "原木の位置と傾き、木口の年輪、樹皮の割れ、水盤、苔、添えの草木、背景、"
        "光の向きと影の落ち方。新しいきのこを足さない。既にあるものを消さない。\n"
        "足すのは、前の解像度では潰れていた微細構造だけ:\n"
        "・傘表面の、つや消しで乾いた革のようななめらかさ。"
        "粒が揃って並ぶフェルト状の質感にはしないこと\n"
        "・亀裂は線ではなく裂け目として。幅と深さがあり、隙間から淡いクリーム色の肉が覗き、"
        "縁は毛羽立ち、底にはわずかな影が落ちる\n"
        "・ひだは一枚ずつ独立したエッジを持ち、柄のきわでわずかに湾曲して付く\n"
        "・柄の縦に走る繊維筋と、基部に絡む菌糸・樹皮の屑\n"
        f"・{wet}傘の縁の欠け、虫が入った小さな穴、乗った木屑などの小さな不完全さ\n"
        f"{_flat(cfg, 'realism')}\n"
        f"{_flat(cfg, 'photographic')} "
        "過度なシャープネス・HDR調の誇張・彩度の持ち上げを行わないこと。"
        "画面全体を均一に細かくせず、手前の一本に精細さを集めること。"
        "文字・ロゴ・ウォーターマーク・人物・手を一切入れないこと。"
    )


# --------------------------------------------------------------------------
# 画像ユーティリティ


def _square(img: Image.Image, size: int) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    return img.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)


def load_base(cfg: dict) -> Image.Image:
    path = resolve(cfg["image"]["base_image"])
    if not path.exists():
        raise FileNotFoundError(
            f"ベース画像が見つかりません: {path}\n"
            "菌床ブロックの写真を assets/base/bed.png に置いてください。"
        )
    size = int(cfg["image"]["size"].split("x")[0])
    return _square(Image.open(path).convert("RGB"), size)


def load_mask(cfg: dict, size: int) -> Image.Image:
    """白＝描き替える領域 のグレースケールマスクを読み込む。"""
    path = resolve(cfg["image"]["mask_image"])
    if not path.exists():
        raise FileNotFoundError(
            f"マスク画像が見つかりません: {path}\n"
            "`python scripts/make_mask.py` で雛形を作れます。"
        )
    return _square(Image.open(path).convert("L"), size)


def _mask_to_api_alpha(mask: Image.Image) -> bytes:
    """OpenAI 仕様（透明部分＝編集対象）の RGBA PNG に変換する。"""
    alpha = Image.eval(mask, lambda v: 255 - v)  # 白(編集)→alpha 0
    rgba = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    rgba.putalpha(alpha)
    buf = io.BytesIO()
    rgba.save(buf, format="PNG")
    return buf.getvalue()


def _to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------
# API 呼び出し


# モデルによって受け付けないことがある任意パラメータ。
# 400 が返ったら、この順に外して再試行する。
OPTIONAL_PARAMS = ["input_fidelity", "quality"]


def call_openai_edit(
    base: Image.Image,
    mask: Image.Image | None,
    prompt: str,
    cfg: dict,
    references: list[Path] | None = None,
    _drop: tuple[str, ...] = (),
) -> Image.Image:
    api_key = env("OPENAI_API_KEY", required=True)
    icfg = cfg["image"]

    data = {
        "model": icfg["model"],
        "prompt": prompt,
        "size": icfg["size"],
        "n": "1",
    }
    if icfg.get("quality") and "quality" not in _drop:
        data["quality"] = icfg["quality"]
    if icfg.get("input_fidelity") and "input_fidelity" not in _drop:
        data["input_fidelity"] = icfg["input_fidelity"]

    files: list[tuple[str, tuple[str, bytes, str]]] = [
        ("image[]", ("base.png", _to_png_bytes(base), "image/png"))
    ]
    for idx, ref in enumerate(references or []):
        ref_img = _square(Image.open(ref).convert("RGB"), base.size[0])
        files.append((f"image[]", (f"ref{idx}.png", _to_png_bytes(ref_img), "image/png")))
    if mask is not None:
        files.append(("mask", ("mask.png", _mask_to_api_alpha(mask), "image/png")))

    resp = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        data=data,
        files=files,
        timeout=300,
    )
    if resp.status_code >= 400:
        detail = resp.text
        # 非対応の任意パラメータが原因なら、それを外して再試行
        for param in OPTIONAL_PARAMS:
            if param not in _drop and param in detail:
                print(f"[image] {param} が非対応のため外して再試行します")
                return call_openai_edit(
                    base, mask, prompt, cfg, references, _drop + (param,)
                )
        # 参照画像つきが拒否された場合はベース1枚で再試行
        if references:
            print("[image] 参照画像つきが拒否されたためベース1枚で再試行します")
            return call_openai_edit(base, mask, prompt, cfg, None, _drop)
        raise RuntimeError(f"OpenAI Images API エラー {resp.status_code}: {detail[:600]}")

    payload = resp.json()
    b64 = payload["data"][0]["b64_json"]
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


# --------------------------------------------------------------------------
# ローカル再合成


def composite(base: Image.Image, generated: Image.Image, mask: Image.Image, cfg: dict) -> Image.Image:
    """マスク外をベース画像のピクセルで固定する（定点性の担保）。"""
    if not cfg["image"].get("lock_outside_mask", True):
        return generated
    generated = generated.resize(base.size, Image.LANCZOS)
    feather = int(cfg["image"].get("feather_px", 24))
    blend = mask.filter(ImageFilter.GaussianBlur(feather)) if feather > 0 else mask
    return Image.composite(generated, base, blend)


def _squarify(
    x0: float, y0: float, x1: float, y1: float, size: tuple[int, int], min_side: float
) -> tuple[int, int, int, int]:
    """矩形を正方形に補正し、最小辺を満たしつつ画像内に収める。"""
    w, h = size
    side = max(x1 - x0, y1 - y0, min_side, 1.0)
    side = min(side, w, h)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    # 先に整数へ丸めてから辺を足す。順序を逆にすると縦横が1pxずれる。
    side_i = int(side)
    left = int(max(0.0, min(w - side_i, cx - side_i / 2)))
    top = int(max(0.0, min(h - side_i, cy - side_i / 2)))
    return left, top, left + side_i, top + side_i


def _refine_box(
    img: Image.Image, base: Image.Image, mask: Image.Image, rcfg: dict
) -> tuple[int, int, int, int]:
    """ベース画像との差分から、椎茸が実際に写っている範囲を割り出す。

    固定の切り出しだと、幼菌の日は余白ばかりで拡大が効かず、
    よく育った日は背の高い個体が切れてしまう。差分を見れば両方を避けられる。
    """
    w, h = img.size
    min_side = float(rcfg.get("min_side", 0.34)) * min(w, h)

    diff = ImageChops.difference(img.convert("L"), base.convert("L"))
    # マスクの外（器や背景）の差分は拾わない
    diff = ImageChops.multiply(diff, mask)
    th = int(rcfg.get("threshold", 30))
    spots = diff.point(lambda v: 255 if v > th else 0)
    # 収縮→膨張（オープニング）。背景のわずかな揺らぎを落とし、椎茸だけを残す。
    spots = spots.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(11))
    bbox = spots.getbbox()

    if bbox is None:
        region = rcfg.get("region", [0.14, 0.30, 0.78, 0.96])
        return _squarify(region[0] * w, region[1] * h, region[2] * w, region[3] * h,
                         img.size, min_side)

    x0, y0, x1, y1 = bbox
    pad = float(rcfg.get("margin", 0.20)) * max(x1 - x0, y1 - y0)
    return _squarify(x0 - pad, y0 - pad, x1 + pad, y1 + pad, img.size, min_side)


def refine_detail(
    img: Image.Image,
    base: Image.Image,
    mask: Image.Image,
    result: DayResult,
    weather: DayWeather,
    cfg: dict,
    out_dir: Path,
) -> Image.Image:
    """椎茸の部分だけを拡大して描き直し、細部の密度を上げる。

    いけばな構図では椎茸が画面の2割ほどしか占めないため、1024px の生成では
    椎茸に割り当たる画素が足りず、造形がのっぺりする。切り出して等倍に近い
    解像度で描き直してから戻すことで、拡大に耐える質感になる。
    """
    rcfg = cfg["image"].get("refine") or {}
    if not rcfg.get("enabled") or result.dormant:
        return img

    # 原基やピンヘッドの日は椎茸がほとんど写らない。拡大して描き直させると
    # 「無いものを足す」方向に働きやすいので、ある程度育ってから走らせる。
    if result.cap_diameter_mm < float(rcfg.get("min_cap_mm", 8.0)):
        print(f"[image] 第2パスは見送り（傘 {result.cap_diameter_mm:.0f}mm）")
        return img

    gen_px = int(cfg["image"]["size"].split("x")[0])
    box = _refine_box(img, base, mask, rcfg)
    side = box[2] - box[0]
    print(f"[image] 第2パス: 切り出し {side}px を {gen_px}px へ（拡大 {gen_px / side:.2f}倍）")

    crop = img.crop(box).resize((gen_px, gen_px), Image.LANCZOS)
    prompt = build_refine_prompt(result, weather, cfg)
    (out_dir / "refine_prompt.txt").write_text(prompt, encoding="utf-8")

    try:
        refined = call_openai_edit(crop, None, prompt, cfg)
        refined = refined.resize((side, side), Image.LANCZOS)
        refined.save(out_dir / "raw_refined.png")
        return merge_refined(img, base, mask, refined, box, cfg)
    except Exception as exc:  # noqa: BLE001 - 第2パスの失敗で1日を落とさない
        print(f"[image] 第2パスに失敗したため1枚目を使います: {exc}")
        return img


def merge_refined(
    img: Image.Image,
    base: Image.Image,
    mask: Image.Image,
    refined: Image.Image,
    box: tuple[int, int, int, int],
    cfg: dict,
) -> Image.Image:
    """描き直した切り出しを、境界をぼかして元の一枚に戻す。"""
    side = box[2] - box[0]
    feather = int((cfg["image"].get("refine") or {}).get("feather_px", 30))
    blend = Image.new("L", (side, side), 0)
    ImageDraw.Draw(blend).rectangle([feather, feather, side - feather, side - feather], fill=255)
    blend = blend.filter(ImageFilter.GaussianBlur(feather))

    merged = img.copy()
    merged.paste(refined, box, blend)
    # 第2パスが器や背景に触れていても、マスク外はベース画像へ戻す
    return composite(base, merged, mask, cfg)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def stamp_date(img: Image.Image, text: str) -> Image.Image:
    """落款のように、ごく控えめに日付を入れる。

    生花の設えに白フチの太字は馴染まないので、小さく・淡く・余白を広めに置く。
    """
    text = text.replace("-", ".")
    size = max(14, img.size[0] // 58)
    font = _font(size)
    margin = int(size * 2.2)

    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    bbox = draw.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x, y = img.size[0] - w - margin, img.size[1] - h - margin

    # 背景が明るくても暗くても沈むよう、淡い墨色を半透明で置く
    draw.text((x, y), text, font=font, fill=(60, 58, 55, 150))
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


# --------------------------------------------------------------------------
# エントリポイント


def render_day(
    result: DayResult,
    weather: DayWeather,
    cfg: dict,
    out_dir: Path,
    reference: Path | None = None,
    skip_api: bool = False,
) -> dict[str, Any]:
    """その日の投稿画像を生成して out_dir に保存する。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    icfg = cfg["image"]
    base = load_base(cfg)
    mask = load_mask(cfg, base.size[0])
    prompt = build_prompt(result, weather, cfg)
    (out_dir / "prompt.txt").write_text(prompt, encoding="utf-8")

    if skip_api:
        final = base.copy()
        note = "skip_api: ベース画像をそのまま使用"
    else:
        refs = [reference] if reference and reference.exists() else None
        generated = call_openai_edit(base, mask, prompt, cfg, references=refs)
        generated.save(out_dir / "raw_generated.png")
        final = composite(base, generated, mask, cfg)
        note = "openai images.edits + ローカル再合成"
        refined = refine_detail(final, base, mask, result, weather, cfg, out_dir)
        if refined is not final:
            final = refined
            note += " + 拡大第2パス"

    out_size = int(icfg.get("output_size", 1080))
    final = final.resize((out_size, out_size), Image.LANCZOS)
    if icfg.get("date_stamp", True):
        final = stamp_date(final, result.date)

    image_path = out_dir / "post.jpg"
    final.save(image_path, format="JPEG", quality=92, subsampling=0)

    meta = {"prompt": prompt, "image_path": str(image_path), "note": note}
    (out_dir / "image_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta
