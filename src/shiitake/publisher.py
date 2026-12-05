"""画像の公開URL化と Instagram への投稿。

Instagram Graph API は「公開到達可能な画像URL」しか受け付けないため、
投稿の前に画像をどこかへ置く必要がある。ここでは3方式を用意する。

  github_raw : リポジトリにコミットし raw.githubusercontent.com で配信（公開リポジトリ必須）
  s3         : S3 バケットへ put し public_base_url で配信
  none       : アップロードしない（ドライラン・手動投稿向け）
"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import requests

from .config import env, is_dry_run

GRAPH_VERSION = "v21.0"
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"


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
# Instagram Graph API


def _wait_for_container(creation_id: str, token: str, attempts: int = 30) -> None:
    url = f"{GRAPH_BASE}/{creation_id}"
    for i in range(attempts):
        resp = requests.get(
            url, params={"fields": "status_code,status", "access_token": token}, timeout=30
        )
        resp.raise_for_status()
        status = resp.json().get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise RuntimeError(f"メディアコンテナの作成に失敗: {resp.json()}")
        time.sleep(min(2 + i, 10))
    raise TimeoutError("メディアコンテナが FINISHED になりませんでした")


def post_to_instagram(image_url: str, caption: str) -> dict:
    """画像1枚のフィード投稿。DRY_RUN=1 のあいだは送信しない。"""
    if is_dry_run():
        print("[publish] DRY_RUN のため Instagram へは送信しません")
        return {"dry_run": True, "image_url": image_url}

    ig_user_id = env("IG_USER_ID", required=True)
    token = env("IG_ACCESS_TOKEN", required=True)

    create = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media",
        data={"image_url": image_url, "caption": caption, "access_token": token},
        timeout=120,
    )
    if create.status_code >= 400:
        raise RuntimeError(f"メディア作成に失敗: {create.status_code} {create.text[:600]}")
    creation_id = create.json()["id"]

    _wait_for_container(creation_id, token)

    publish = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=120,
    )
    if publish.status_code >= 400:
        raise RuntimeError(f"公開に失敗: {publish.status_code} {publish.text[:600]}")

    result = publish.json()
    print(f"[publish] 投稿しました: media_id={result.get('id')}")
    return result


def token_days_left() -> int | None:
    """長期トークンの残り日数を調べる（期限切れの事故を防ぐため）。"""
    token = env("IG_ACCESS_TOKEN")
    if not token:
        return None
    try:
        resp = requests.get(
            f"{GRAPH_BASE}/debug_token",
            params={"input_token": token, "access_token": token},
            timeout=30,
        )
        expires = resp.json()["data"]["expires_at"]
        if not expires:
            return 9999  # 無期限
        return max(0, int((expires - time.time()) // 86400))
    except Exception:  # noqa: BLE001
        return None
