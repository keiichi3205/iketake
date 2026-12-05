"""設定とパス解決。"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv は任意
    def load_dotenv(*_args, **_kwargs):  # type: ignore
        return False


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
STATE_DIR = PROJECT_ROOT / "state"
OUT_DIR = PROJECT_ROOT / "out"
ASSETS_DIR = PROJECT_ROOT / "assets"


@lru_cache(maxsize=1)
def load_config(path: str | None = None) -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env")
    target = Path(path) if path else CONFIG_PATH
    with target.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)

    # 環境変数による地点の上書き（例: SHIITAKE_SITE=suzu）
    preset_key = os.getenv("SHIITAKE_SITE")
    if preset_key:
        presets = cfg.get("site_presets", {})
        if preset_key not in presets:
            raise KeyError(
                f"SHIITAKE_SITE={preset_key} は site_presets に存在しません。"
                f" 選択肢: {', '.join(presets)}"
            )
        cfg["site"] = {**cfg["site"], **presets[preset_key]}

    return cfg


def resolve(relative: str | Path) -> Path:
    """設定ファイル内の相対パスをプロジェクトルート基準で解決する。"""
    p = Path(relative)
    return p if p.is_absolute() else PROJECT_ROOT / p


def env(name: str, default: str | None = None, required: bool = False) -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"環境変数 {name} が設定されていません（.env を確認してください）")
    return value or ""


def is_dry_run() -> bool:
    return env("DRY_RUN", "1").strip().lower() not in {"0", "false", "no", ""}
