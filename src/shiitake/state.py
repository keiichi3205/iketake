"""成長状態の永続化。

state/growth_state.json に「いま何日目で、どのステージか」を保存する。
GitHub Actions で回す場合はこのファイルをコミットして持ち回ること。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import STATE_DIR

STATE_FILE = STATE_DIR / "growth_state.json"
HISTORY_FILE = STATE_DIR / "history.jsonl"

INITIAL_STATE: dict[str, Any] = {
    "dormant": True,
    "dormant_days": 99,   # 初回は即発生させる
    "total_points": 0.0,
    "thickness": 0.35,
    "count": 0,
    "cycle": 1,
    "day_index": 0,
    "last_date": None,
}


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return dict(INITIAL_STATE)
    data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {**INITIAL_STATE, **data}


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def append_history(record: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    out = []
    for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def already_processed(date: str) -> bool:
    return any(r.get("date") == date for r in read_history())


def previous_image(before_date: str) -> Path | None:
    """直近に生成した画像のパス（連続性のリファレンスに使う）。"""
    for record in reversed(read_history()):
        if record.get("date", "") >= before_date:
            continue
        path = record.get("image_path")
        if path and Path(path).exists():
            return Path(path)
    return None


def rewind_to(date: str) -> dict[str, Any]:
    """date 以降の履歴を捨て、その直前の状態を復元して返す。

    `generate --force` で同じ日をやり直すときに使う。これがないと
    advance() が二重に適用され、成長が1日ぶん余計に進んでしまう。
    """
    records = read_history()
    keep = [r for r in records if r.get("date", "") < date]
    dropped = [r for r in records if r.get("date", "") >= date]
    if not dropped:
        return load_state()

    restored = dropped[0].get("state_before")
    if restored is None:  # 古い履歴に state_before が無い場合
        restored = keep[-1].get("state_after") if keep else None
    if restored is None:
        restored = dict(INITIAL_STATE)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("w", encoding="utf-8") as fh:
        for rec in keep:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    state = {**INITIAL_STATE, **restored}
    save_state(state)
    return state
