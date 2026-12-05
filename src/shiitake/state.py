"""履歴の永続化。

state/history.jsonl に「どの日に、どの種を、どの器に生けたか」を1行ずつ残す。
成長を持ち回る必要はもう無いので、状態ファイルはこれだけ。
GitHub Actions で回す場合はこのファイルをコミットして持ち回ること。

履歴は二つの役に立つ。

  * 同じ日を二重に処理しないための記録
  * 直近に生けた種を避けるための記録（species.select が参照する）
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import STATE_DIR

HISTORY_FILE = STATE_DIR / "history.jsonl"


def append_history(record: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def already_processed(date: str) -> bool:
    return any(r.get("date") == date for r in read_history())


def history_before(date: str) -> list[dict[str, Any]]:
    """その日より前の履歴だけ。`--force` でやり直すとき、自分自身を除くのに使う。"""
    return [r for r in read_history() if str(r.get("date", "")) < date]


def drop_from(date: str) -> int:
    """date 以降の履歴を捨てる。`generate --force` で同じ日をやり直すときに使う。"""
    records = read_history()
    keep = [r for r in records if str(r.get("date", "")) < date]
    dropped = len(records) - len(keep)
    if dropped:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with HISTORY_FILE.open("w", encoding="utf-8") as fh:
            for rec in keep:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return dropped


def previous_image(before_date: str) -> Path | None:
    """直近に生成した画像のパス（並べて見るときに使う）。"""
    for record in reversed(read_history()):
        if str(record.get("date", "")) >= before_date:
            continue
        path = record.get("image_path")
        if path and Path(path).exists():
            return Path(path)
    return None
