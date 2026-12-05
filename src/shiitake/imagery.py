"""OpenAI Images API を使った「生ける」画像の生成と合成。

構図を変えないということ
------------------------
生茸は成長日記ではないので、日ごとに変わるのは生けたものだけでよい。
変わらないのは次の二層で担保する。

1. **マスク編集**  舞台の写真とマスクを `/v1/images/edits` に渡し、
   マスクの白い領域（＝器と花材が据わる範囲）だけを描き替えさせる。
2. **ローカル再合成**  返ってきた画像を、マスク境界をぼかしたうえで
   舞台写真に貼り戻す。マスク外は元写真の画素がそのまま残るので、
   背景・卓・光の当たり方が日によってブレない。

器は種に合わせて替わる。替わってよいのはマスクの内側だけである。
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
from .species import Arrangement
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
# プロンプト組み立て


def _flat(cfg: dict, key: str) -> str:
    return " ".join(str(cfg["image"].get(key, "")).split())


_KAKEI_PHRASE = {
    "直立型": (
        "主枝はほぼ垂直に立ち、器の口の中央より少し後ろに据わる。"
        "全体は上へ伸びる姿にまとめる"
    ),
    "傾斜型": (
        "主枝は大きく手前へ傾き、器の口から斜めに出る。"
        "重心を低く、流れのある姿にまとめる"
    ),
    "観水型": (
        "全体を低く構え、花材は水面に臨むように伏せる。"
        "水面を広く見せ、器の水際と映り込みが画の一部になる"
    ),
}


def _yakueda_phrase(arr: Arrangement) -> str:
    """いけばなの役枝（主枝・客枝・中間枝）として本数と寸法を指示する。"""
    lines = [
        f"全部で{arr.count}本を生ける。",
        f"主枝は最も高い一本で、立ち上がりの高さはおよそ{arr.shushi_cm:.0f}cm。",
        f"客枝は主枝の三分の一ほど（およそ{arr.kyakushi_cm:.0f}cm）の小さな一本で、"
        "前へ四十五度ほど倒して低く手前に置く。",
    ]
    if arr.chukanshi:
        lines.append(
            f"残りの{arr.chukanshi}本が中間枝で、左右へ主枝の半ばを越えず、"
            "高さは主枝を、前後は客枝を越えない。"
        )
    lines.append(
        "三者の高さ・傾き・向きはすべて異なり、互いに重ならない。"
        "一列に並べたり、等間隔に置いたりしないこと。"
    )
    return "".join(lines)


def _wet_phrase(arr: Arrangement, weather: DayWeather) -> str:
    if arr.wet:
        return (
            "採ってきたばかりで濡れている。表面に水の膜と細かな水滴が残り、"
            "濡れた部分だけが光を返して色が濃い。水際にも水滴がひとつ落ちている"
        )
    if weather.humidity_mean < 55:
        return "乾いた日の姿。表面はつや消しで、縁がわずかに締まっている"
    return "うっすら湿っているが、濡れてはいない"


def _light_phrase(weather: DayWeather) -> str:
    if weather.is_snowy:
        return "外は雪で、光は青白く硬さを失っている"
    if weather.is_frost:
        return "冷えた朝の、澄んで張りつめた光"
    if weather.is_rainy:
        return "雨の日の、湿って重い拡散光。影はほとんど出ない"
    if weather.sunshine_hours >= 5:
        return "斜めから差す明るい光で、影の輪郭がやや締まっている"
    return "曇天の、ごく柔らかい拡散光"


def build_prompt(arr: Arrangement, weather: DayWeather, cfg: dict) -> str:
    stage = _flat(cfg, "stage")
    arranging = _flat(cfg, "arranging")
    realism = _flat(cfg, "realism")
    photographic = _flat(cfg, "photographic")
    style = _flat(cfg, "style")

    appearance = " ".join(str(arr.species.get("appearance", "")).split())
    habitat = str(arr.species.get("habitat", ""))

    body = (
        f"{stage}\n"
        f"器: {arr.vessel}。この器に替えること。\n"
        f"花材: {arr.name}（{arr.latin}）。{habitat}のキノコ。\n"
        f"姿: {appearance}\n"
        f"{arr.style_label}として生ける。{_KAKEI_PHRASE[arr.kakei]}。\n"
        f"{_yakueda_phrase(arr)}\n"
        f"{_wet_phrase(arr, weather)}。\n"
    )
    if arr.accent:
        body += (
            f"添え: {arr.accent}。添えはこれだけで、他の草木を足さないこと。"
            "主役はキノコで、添えは脇に静かに控える。\n"
        )

    return (
        f"{body}{arranging}\n"
        f"{realism}\n"
        f"{_light_phrase(weather)}。{style} {photographic}\n"
        "絶対に変えないもの: 元画像のカメラ位置・画角・焦点距離・背景のグラデーション・"
        "卓の木目と水平線・光の向きと影の落ちる方向・画面全体の余白の取り方。"
        "替えてよいのは、卓に置かれた器と、そこに生けられた花材だけ。\n"
        "文字・ロゴ・ウォーターマーク・人物・手・札・イラスト調の表現を一切入れないこと。"
        "栽培のための菌床・ビニール袋・栽培キット・プランター・鉢植えの土を写さないこと。"
    )


def build_refine_prompt(arr: Arrangement, weather: DayWeather, cfg: dict) -> str:
    """第2パス用。

    「描き直す」と指示すると造形まで作り変えてしまうので、
    「同じ被写体を、より高解像度のカメラで撮り直した一枚」と枠を与える。
    足すのは前の解像度で潰れていた微細構造だけ、と範囲を限る。
    """
    appearance = " ".join(str(arr.species.get("appearance", "")).split())
    wet = "表面に残る水の膜と水滴、" if arr.wet else ""
    return (
        f"これは{arr.name}（{arr.latin}）を生けて写した写真である。"
        "同じ被写体・同じ瞬間を、より高解像度のカメラで撮り直した一枚に置き換えること。\n"
        f"この種の姿: {appearance}\n"
        "絶対に変えないもの: キノコの本数・位置・大きさ・向き・傾き・輪郭と全体の色調。"
        "器の形と位置、水際、添えの草木、背景、光の向きと影の落ち方。"
        "新しいキノコを足さない。既にあるものを消さない。\n"
        "足すのは、前の解像度では潰れていた微細構造だけ:\n"
        "・傘や子実体の表面の、つや消しでなめらかな質感。"
        "粒が揃って並ぶフェルト状の質感にはしないこと\n"
        "・ひだ・管孔・しわは一枚ずつ独立した稜を持ち、柄のきわでわずかに湾曲して付く\n"
        "・柄の縦に走る繊維筋と、基部に絡む菌糸・土・落葉の屑\n"
        f"・{wet}縁の欠け、虫が入った小さな穴、乗った土粒などの小さな不完全さ\n"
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
            f"舞台のベース画像が見つかりません: {path}\n"
            "`python scripts/make_stage.py` で作れます。"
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
    arr: Arrangement,
    weather: DayWeather,
    cfg: dict,
    out_dir: Path,
) -> Image.Image:
    """生けた花材の部分だけを拡大して描き直し、細部の密度を上げる。

    いけばな構図では花材が画面の2割ほどしか占めないため、1024px の生成では
    花材に割り当たる画素が足りず、造形がのっぺりする。切り出して等倍に近い
    解像度で描き直してから戻すことで、拡大に耐える質感になる。
    """
    rcfg = cfg["image"].get("refine") or {}
    if not rcfg.get("enabled"):
        return img

    gen_px = int(cfg["image"]["size"].split("x")[0])
    box = _refine_box(img, base, mask, rcfg)
    side = box[2] - box[0]
    print(f"[image] 第2パス: 切り出し {side}px を {gen_px}px へ（拡大 {gen_px / side:.2f}倍）")

    crop = img.crop(box).resize((gen_px, gen_px), Image.LANCZOS)
    prompt = build_refine_prompt(arr, weather, cfg)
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
    arr: Arrangement,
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
    prompt = build_prompt(arr, weather, cfg)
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
        refined = refine_detail(final, base, mask, arr, weather, cfg, out_dir)
        if refined is not final:
            final = refined
            note += " + 拡大第2パス"

    out_size = int(icfg.get("output_size", 1080))
    final = final.resize((out_size, out_size), Image.LANCZOS)
    if icfg.get("date_stamp", True):
        final = stamp_date(final, arr.date)

    image_path = out_dir / "post.jpg"
    final.save(image_path, format="JPEG", quality=92, subsampling=0)

    meta = {
        "prompt": prompt,
        "image_path": str(image_path),
        "note": note,
        "arrangement": arr.as_dict(),
    }
    (out_dir / "image_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta
