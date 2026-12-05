"""画像の公開URL化と Instagram への投稿。

経路について
------------
Instagram には投稿用のAPIが二系統ある。ここでは
**Instagram API with Instagram Login**（host: graph.instagram.com）を使う。

  * Facebook ページを作らなくてよい
  * 自分が持っているアカウントに投稿するだけなら App Review が不要
    （App Dashboard にそのアカウントを追加すれば Standard Access で足りる）

もう一方の Facebook Login 経路（graph.facebook.com）は、Facebook ページの
作成・連携と Page 権限が必要になるぶん手順が長い。

Instagram Graph API は「公開到達可能なJPEGのURL」しか受け付けない
（Meta 側が画像をcURLで取りにくる）ため、投稿前に画像をどこかへ置く必要がある。

  github_raw : リポジトリにコミットし raw.githubusercontent.com で配信（公開リポジトリ必須）
  s3         : S3 バケットへ put し public_base_url で配信
  none       : アップロードしない（ドライラン・手動投稿向け）
"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import requests

from .config import env, is_dry_run

API_VERSION = "v27.0"
GRAPH = f"https://graph.instagram.com/{API_VERSION}"
GRAPH_ROOT = "https://graph.instagram.com"
OAUTH_AUTHORIZE = "https://www.instagram.com/oauth/authorize"
OAUTH_TOKEN = "https://api.instagram.com/oauth/access_token"

SCOPES = "instagram_business_basic,instagram_business_content_publish"


# --------------------------------------------------------------------------
# アップローダ


def upload_github_raw(image_path: Path, date: str, cfg: dict) -> str:
    gcfg = cfg["publish"]["github_raw"]
    repo = env("GITHUB_REPO", required=True)
    token = env("GITHUB_TOKEN", required=True)
    branch = gcfg.get("branch", "main")
    remote_path = f"{gcfg.get('path_prefix', 'posts')}/{date}.jpg"

    api = f"https://api.github.com/repos/{repo}/contents/{remote_path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    sha = None
    probe = requests.get(api, headers=headers, params={"ref": branch}, timeout=30)
    if probe.status_code == 200:
        sha = probe.json().get("sha")

    payload = {
        "message": f"post image {date}",
        "content": base64.b64encode(image_path.read_bytes()).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    resp = requests.put(api, headers=headers, data=json.dumps(payload), timeout=120)
    if resp.status_code >= 400:
        raise RuntimeError(f"GitHub へのアップロードに失敗: {resp.status_code} {resp.text[:400]}")

    return f"https://raw.githubusercontent.com/{repo}/{branch}/{remote_path}"


def upload_s3(image_path: Path, date: str, cfg: dict) -> str:
    import boto3  # 遅延 import（s3 を使うときだけ必要）

    scfg = cfg["publish"]["s3"]
    bucket = scfg.get("bucket") or env("S3_BUCKET", required=True)
    key = f"{scfg.get('prefix', 'shiitake')}/{date}.jpg"
    boto3.client("s3").upload_file(
        str(image_path), bucket, key, ExtraArgs={"ContentType": "image/jpeg"}
    )
    base = (scfg.get("public_base_url") or env("S3_PUBLIC_BASE_URL", required=True)).rstrip("/")
    return f"{base}/{key}"


def upload(image_path: Path, date: str, cfg: dict) -> str | None:
    kind = cfg["publish"].get("uploader", "none")
    if kind == "github_raw":
        return upload_github_raw(image_path, date, cfg)
    if kind == "s3":
        return upload_s3(image_path, date, cfg)
    return None


# --------------------------------------------------------------------------
# 認証（Business Login for Instagram）


def authorize_url() -> str:
    """ブラウザで開く認可URL。戻ってきたURLの code= を控える。"""
    app_id = env("IG_APP_ID", required=True)
    redirect = env("IG_REDIRECT_URI", "https://localhost/")
    return (
        f"{OAUTH_AUTHORIZE}?client_id={app_id}"
        f"&redirect_uri={redirect}"
        f"&response_type=code&scope={SCOPES}"
    )


def exchange_code(code: str) -> dict[str, Any]:
    """認可コード → 短期トークン → 長期トークン（60日）。"""
    app_id = env("IG_APP_ID", required=True)
    secret = env("IG_APP_SECRET", required=True)
    redirect = env("IG_REDIRECT_URI", "https://localhost/")

    # リダイレクト先のURLをそのまま貼られることが多いので、code を拾えるようにする
    if "code=" in code:
        code = code.split("code=", 1)[1].split("&", 1)[0]
    code = code.rstrip("#_").strip()

    short = requests.post(
        OAUTH_TOKEN,
        data={
            "client_id": app_id,
            "client_secret": secret,
            "grant_type": "authorization_code",
            "redirect_uri": redirect,
            "code": code,
        },
        timeout=60,
    )
    if short.status_code >= 400:
        raise RuntimeError(f"短期トークンの取得に失敗: {short.status_code} {short.text[:400]}")
    payload = short.json()
    # 返り値は {"data": [{...}]} 形式のことも、平坦なこともある
    entry = (payload.get("data") or [payload])[0]
    short_token = entry["access_token"]
    user_id = str(entry.get("user_id", ""))

    long = requests.get(
        f"{GRAPH_ROOT}/access_token",
        params={
            "grant_type": "ig_exchange_token",
            "client_secret": secret,
            "access_token": short_token,
        },
        timeout=60,
    )
    if long.status_code >= 400:
        raise RuntimeError(f"長期トークンへの交換に失敗: {long.status_code} {long.text[:400]}")
    data = long.json()
    return {
        "access_token": data["access_token"],
        "expires_in_days": int(data.get("expires_in", 0)) // 86400,
        "user_id": user_id,
    }


def refresh_token(token: str | None = None) -> dict[str, Any]:
    """長期トークンを更新する。発行から24時間以上・60日以内であること。"""
    token = token or env("IG_ACCESS_TOKEN", required=True)
    resp = requests.get(
        f"{GRAPH_ROOT}/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": token},
        timeout=60,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"トークンの更新に失敗: {resp.status_code} {resp.text[:400]}")
    data = resp.json()
    return {
        "access_token": data["access_token"],
        "expires_in_days": int(data.get("expires_in", 0)) // 86400,
    }


def whoami() -> dict[str, Any]:
    """トークンが生きているか、どのアカウントかを確かめる。"""
    token = env("IG_ACCESS_TOKEN", required=True)
    resp = requests.get(
        f"{GRAPH}/me",
        params={"fields": "user_id,username,account_type", "access_token": token},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


# --------------------------------------------------------------------------
# 投稿


def _wait_for_container(creation_id: str, token: str, attempts: int = 10) -> None:
    """Meta の推奨は「1分おきに、最長5分まで」。"""
    url = f"{GRAPH}/{creation_id}"
    for i in range(attempts):
        resp = requests.get(
            url, params={"fields": "status_code", "access_token": token}, timeout=30
        )
        resp.raise_for_status()
        status = resp.json().get("status_code")
        if status == "FINISHED":
            return
        if status in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"メディアコンテナが {status} になりました: {resp.json()}")
        time.sleep(min(5 + i * 5, 30))
    raise TimeoutError("メディアコンテナが FINISHED になりませんでした")


def post_to_instagram(image_url: str, caption: str, alt_text: str | None = None) -> dict:
    """画像1枚のフィード投稿。DRY_RUN=1 のあいだは送信しない。

    is_ai_generated を立てて、AIで作った画像であることをプラットフォームにも伝える。
    """
    if is_dry_run():
        print("[publish] DRY_RUN のため Instagram へは送信しません")
        return {"dry_run": True, "image_url": image_url}

    ig_id = env("IG_USER_ID", required=True)
    token = env("IG_ACCESS_TOKEN", required=True)

    payload: dict[str, Any] = {
        "image_url": image_url,
        "caption": caption,
        "is_ai_generated": "true",
        "access_token": token,
    }
    if alt_text:
        payload["alt_text"] = alt_text[:1000]

    create = requests.post(f"{GRAPH}/{ig_id}/media", data=payload, timeout=120)
    if create.status_code >= 400:
        raise RuntimeError(f"メディア作成に失敗: {create.status_code} {create.text[:600]}")
    creation_id = create.json()["id"]

    _wait_for_container(creation_id, token)

    publish = requests.post(
        f"{GRAPH}/{ig_id}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=120,
    )
    if publish.status_code >= 400:
        raise RuntimeError(f"公開に失敗: {publish.status_code} {publish.text[:600]}")

    result = publish.json()
    print(f"[publish] 投稿しました: media_id={result.get('id')}")
    return result


def publishing_limit() -> dict[str, Any] | None:
    """24時間あたりの投稿枠の残りを調べる。"""
    try:
        ig_id = env("IG_USER_ID", required=True)
        token = env("IG_ACCESS_TOKEN", required=True)
        resp = requests.get(
            f"{GRAPH}/{ig_id}/content_publishing_limit",
            params={"fields": "config,quota_usage", "access_token": token},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception:  # noqa: BLE001
        return None
