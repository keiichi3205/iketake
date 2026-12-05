"""画像の公開URL化と Instagram への投稿。

経路について
------------
**Instagram API with Unified Login**（統合ログイン）を使う。

2026年末の時点で、新しく作った Meta アプリでは
「Instagram ログインによるAPI設定」が選べなくなっており、管理画面にも

    InstagramログインによるAPI設定は、新しいアプリでは利用できません。
    代わりに、アプリは統合ログインを使用したAPI設定を使用します。

と出る。統合ログインは Facebook ログイン（ビジネス向け）の上に作られていて、
Instagram ログイン経路とは次の点が違う。

  * 通信先が graph.instagram.com ではなく **graph.facebook.com**
  * 認可が www.facebook.com/dialog/oauth で、**config_id**（ログイン設定ID）が要る
  * 受け取るのが **システムユーザーアクセストークン（SUAT）**。
    期限は設定しだいで、既定のテンプレートでは「期限切れになりません」
  * ビジネスポートフォリオが必須。Facebook ページは不要
  * 権限の名前が instagram_business_* ではなく **instagram_basic /
    instagram_content_publish**

トークン交換に使うのは **Meta アプリIDとアプリシークレット**であって、
Instagram アプリIDとシークレットではない。公式文書が明記している。

Instagram は「公開到達可能なJPEGのURL」しか受け付けない
（Meta 側が画像をcURLで取りにくる）ため、投稿前に画像をどこかへ置く必要がある。

  github_raw : リポジトリにコミットし raw.githubusercontent.com で配信（公開リポジトリ必須）
  s3         : S3 バケットへ put し public_base_url で配信
  none       : アップロードしない（ドライラン・手動投稿向け）
"""

from __future__ import annotations

import base64
import json
import secrets
import time
from pathlib import Path
from typing import Any

import requests

from .config import env, is_dry_run, write_env

API_VERSION = "v27.0"
GRAPH = f"https://graph.facebook.com/{API_VERSION}"
OAUTH_DIALOG = "https://www.facebook.com/dialog/oauth"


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
    key = f"{scfg.get('prefix', 'iketake')}/{date}.jpg"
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
# 認証（統合ログイン）


def authorize_url() -> str:
    """ブラウザで開く認可URL。戻ってきたURLの code= を控える。

    管理画面の「ログインURL」と同じものを組み立てている。
    """
    app_id = env("IG_APP_ID", required=True)
    config_id = env("IG_CONFIG_ID", required=True)
    redirect = env("IG_REDIRECT_URI", required=True)
    state = secrets.token_urlsafe(12)
    return (
        f"{OAUTH_DIALOG}?client_id={app_id}"
        f"&config_id={config_id}"
        f"&redirect_uri={requests.utils.quote(redirect, safe='')}"
        f"&response_type=code"
        f"&override_default_response_type=true"
        f"&state={state}"
        f"&prompt=login"
    )


def _clean_code(code: str) -> str:
    """リダイレクト先のURLをそのまま貼られても code を拾えるようにする。"""
    if "code=" in code:
        code = code.split("code=", 1)[1].split("&", 1)[0]
    return code.rstrip("#_").strip()


def exchange_code(code: str, save: bool = False) -> dict[str, Any]:
    """認可コード → システムユーザーアクセストークン。

    交換に使うのは Meta アプリIDとアプリシークレット
    （アプリの設定 → ベーシック）。Instagram アプリIDではない。
    """
    app_id = env("IG_APP_ID", required=True)
    secret = env("IG_APP_SECRET", required=True)

    resp = requests.get(
        f"{GRAPH}/oauth/access_token",
        params={
            "client_id": app_id,
            "client_secret": secret,
            "code": _clean_code(code),
        },
        timeout=60,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"トークンの取得に失敗: {resp.status_code} {resp.text[:400]}")
    data = resp.json()
    token = data["access_token"]

    accounts = assigned_accounts(token)
    if not accounts:
        raise RuntimeError(
            "トークンは取れましたが、割り当てられた Instagram アカウントがありません。"
            "管理画面の『2. アクセストークンを生成する』でアカウントを追加し、"
            "役割タブで Instagram テスターの役割を割り当ててください。"
        )
    account = accounts[0]

    result = {
        "access_token": token,
        "user_id": str(account["id"]),
        "username": account.get("username", ""),
        "accounts": accounts,
        "expires_in": data.get("expires_in"),
    }
    if save:
        path = write_env({"IG_ACCESS_TOKEN": token, "IG_USER_ID": result["user_id"]})
        result["saved_to"] = str(path)
    return result


def assigned_accounts(token: str | None = None) -> list[dict[str, Any]]:
    """このトークンで扱える Instagram プロアカウントの一覧。

    統合ログインでは /me は「ビジネス統合システムユーザー」を指すので、
    投稿先のIDは /me/assigned_instagram_accounts から取る。
    """
    token = token or env("IG_ACCESS_TOKEN", required=True)
    resp = requests.get(
        f"{GRAPH}/me/assigned_instagram_accounts",
        params={"fields": "id,username", "access_token": token},
        timeout=60,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"アカウントの取得に失敗: {resp.status_code} {resp.text[:400]}")
    return list(resp.json().get("data") or [])


def whoami() -> dict[str, Any]:
    """トークンが生きているか、どのアカウントを扱えるかを確かめる。"""
    token = env("IG_ACCESS_TOKEN", required=True)
    me = requests.get(
        f"{GRAPH}/me",
        params={"fields": "client_business_id", "access_token": token},
        timeout=60,
    )
    out: dict[str, Any] = {"accounts": assigned_accounts(token)}
    if me.status_code < 400:
        out["business"] = me.json()
    return out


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
