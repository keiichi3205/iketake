"""出す前にもう一度だけ見る目。

図鑑に書いてある特徴は、一度の生成ではしばしば落ちる。
エノキタケなら「柄は下へゆくほど黒褐色になり、短いビロード状の毛に覆われる」。
落ちたことを言葉にできれば直せるので、生成した一枚を図鑑の記述と照らし、
**食い違っている点だけ**を短い直し文にして返させる。

見るのは花材の形態と質感だけ。構図・器・本数・配置は直さない
（そこはマスクと役枝の配りが担っていて、触ると定点性が壊れる）。
"""

from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

import requests
from PIL import Image

from .config import env
from .species import Arrangement

CHAT_URL = "https://api.openai.com/v1/chat/completions"

SYSTEM = (
    "あなたは菌類図鑑の編集者で、写真の検品をしている。"
    "与えられた記述と写真を照らし、写真の側が記述と食い違っている点だけを挙げる。"
    "褒めない。言い訳をしない。直せることだけを書く。"
)

USER_TEMPLATE = """次の写真を検品してください。

種名: {name}（{latin}）
図鑑の記述:
{appearance}

この一作には、花材のほかに次の添えが意図して生けてあります（記述外ではありません）。
{accent}

この写真は、上の記述どおりの姿を生けて撮ったものであるべきです。
写真を見て、**記述と食い違っている点**と、**作り物に見える点**を挙げてください。

見るところ:
・記述にある特徴が写っているか（色の移り変わり、表面の毛やぬめり、ひだ、柄の質感）
・記述にない特徴が混ざっていないか
・質感が均一すぎないか。個体が揃いすぎていないか。艶が過剰でないか
・水滴や苔が作り物めいていないか

見ないところ（直せないので挙げない）:
・構図、カメラ位置、背景、卓、光の向き
・器の種類と位置、本数、配置、全体の大きさ
・添えの草木が写っていること。水、苔、朽木など器の取り合わせ
・画面の隅にある小さな日付の文字

出力は次の JSON だけ。前置きも説明も付けないこと。

{{"ok": true/false, "issues": ["直し方を書いた短い文", ...]}}

issues は多くても{max_issues}件。一件ずつ、何をどう直すかを
**写真に写る見た目の言葉**で、40〜70字で書くこと。
「もっとリアルに」のような抽象的な指示は書かない。
記述どおりで直すところが無ければ ok を true、issues を空にすること。"""


@dataclass
class Review:
    ok: bool
    issues: list[str] = field(default_factory=list)
    raw: str = ""
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        d = {"ok": self.ok, "issues": self.issues}
        if self.error:
            d["error"] = self.error
        return d


def _data_url(img: Image.Image, max_side: int = 1024) -> str:
    if max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=92)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _parse(content: str, max_issues: int) -> Review:
    text = content.strip()
    # ```json ... ``` で包まれて返ることがある
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # JSON として読めない場合、箇条書きだけでも拾う
        bullets = [
            line.strip(" ・-*0123456789.　")
            for line in text.splitlines()
            if line.strip(" ・-*0123456789.　")
        ]
        issues = bullets[:max_issues]
        return Review(ok=not issues, issues=issues, raw=content,
                      error="JSONとして読めなかったため行を拾った")
    issues = [str(x).strip() for x in (data.get("issues") or []) if str(x).strip()]
    return Review(ok=bool(data.get("ok")) and not issues,
                  issues=issues[:max_issues], raw=content)


def review_image(img: Image.Image, arr: Arrangement, cfg: dict) -> Review:
    rcfg = cfg.get("review") or {}
    max_issues = int(rcfg.get("max_issues", 4))
    appearance = " ".join(str(arr.species.get("appearance", "")).split())

    body = {
        "model": rcfg.get("model", "gpt-5"),
        "max_completion_tokens": int(rcfg.get("max_completion_tokens", 3000)),
        "reasoning_effort": rcfg.get("reasoning_effort", "low"),
        "messages": [
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": USER_TEMPLATE.format(
                            name=arr.name, latin=arr.latin,
                            appearance=appearance, max_issues=max_issues,
                            accent=arr.accent or "（添えなし。一種生け）",
                        ),
                    },
                    {"type": "image_url", "image_url": {"url": _data_url(img)}},
                ],
            },
        ],
    }

    resp = requests.post(
        CHAT_URL,
        headers={
            "Authorization": f"Bearer {env('OPENAI_API_KEY', required=True)}",
            "Content-Type": "application/json",
        },
        data=json.dumps(body),
        timeout=180,
    )
    if resp.status_code >= 400:
        return Review(ok=True, error=f"検品に失敗 {resp.status_code}: {resp.text[:300]}")

    payload = resp.json()
    choice = (payload.get("choices") or [{}])[0]
    content = (choice.get("message") or {}).get("content") or ""
    if not content.strip():
        # 推論トークンだけで予算を使い切ると本文が空で返る
        usage = payload.get("usage", {})
        return Review(ok=True, error=f"検品の応答が空（usage={usage}）")
    return _parse(content, max_issues)


def build_fix_prompt(arr: Arrangement, issues: list[str], cfg: dict) -> str:
    """検品の指摘だけを直す第3パス用のプロンプト。"""
    appearance = " ".join(str(arr.species.get("appearance", "")).split())
    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(issues, 1))
    realism = " ".join(str(cfg["image"].get("realism", "")).split())
    photographic = " ".join(str(cfg["image"].get("photographic", "")).split())
    return (
        f"これは{arr.name}（{arr.latin}）を生けて写した写真である。"
        "同じ被写体・同じ瞬間を撮り直した一枚に置き換えること。\n"
        f"この種の正しい姿: {appearance}\n"
        "絶対に変えないもの: キノコの本数・位置・大きさ・向き・傾き・全体の輪郭。"
        "器の形と位置、水際、添えの草木、背景、光の向きと影の落ち方。"
        "新しいキノコを足さない。既にあるものを消さない。\n"
        f"直すのは次の点だけ:\n{numbered}\n"
        "直しは控えめに。指摘された特徴を強く出しすぎないこと。"
        "たとえば毛やぬめりは、指摘された範囲だけに留め、全体へ広げない。"
        "直したあとも、個体ごとのばらつきと、描き込まない部分を残すこと。\n"
        f"{realism}\n{photographic} "
        "過度なシャープネス・HDR調の誇張・彩度の持ち上げを行わないこと。"
        "文字・ロゴ・ウォーターマーク・人物・手を一切入れないこと。"
    )
