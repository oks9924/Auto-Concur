"""AI가 비즈니스목적·코멘트를 쓸 때 참고할 내 프로젝트 목록.

프로젝트명은 Concur에 따로 칸이 없고 목적·코멘트 문장 안에 들어간다
(2026-12 사용자 확인). 출장지는 택시 코멘트의 목적지 이름으로 쓴다
(예: 택시 (집 → A사 평택 공장)). 메모에는 고객사·현장·기간처럼 AI가 경비와 프로젝트를
잇는 데 쓸 단서를 적는다. 사람마다 다르므로 프로그램 폴더의 projects.json 에 둔다.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import paths


def _path() -> Path:
    return paths.at("projects.json")


def clean(rows) -> list[dict]:
    out, seen = [], set()
    for item in rows or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        note = str(item.get("note", "")).strip()
        site = str(item.get("site", "")).strip()
        if not name:
            continue
        if len(name) > 100 or len(site) > 100 or len(note) > 500:
            raise ValueError("프로젝트명·출장지는 100자, 메모는 500자 안으로 적어 주세요.")
        if name.casefold() in seen:
            raise ValueError(f"같은 프로젝트가 두 번 있습니다: {name}")
        seen.add(name.casefold())
        out.append({"name": name, "site": site, "note": note})
    return out


def load() -> list[dict]:
    path = _path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return clean(data.get("projects") if isinstance(data, dict) else [])
    except (OSError, ValueError):
        return []


def save(rows) -> list[dict]:
    rows = clean(rows)
    path = _path()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"version": 1, "projects": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return rows
