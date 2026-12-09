"""Bedrock 의 Claude 로 작업지 빈칸(경비유형·비즈니스목적·코멘트)을 제안한다.

원칙
- 제안만 한다. 사람이 이미 적은 칸은 절대 덮지 않고, 표에 넣은 뒤에도 사람이
  보고 저장해야 Concur로 간다. Ctrl+Z 한 번으로 통째로 되돌릴 수 있다.
- 보내는 것: 거래일·시각·금액·가맹점명·매장명, 이미 적힌 유형·목적·코멘트,
  프로젝트 목록과 이번 달 메모. 카드번호·승인번호·사업자번호·참석자는 보내지 않는다.
- 받은 값은 믿지 않고 다시 확인한다: 유형은 설정의 목록에 있는 것만, 목적·
  코멘트는 그 유형에서 쓰는 칸에만, 길이도 자른다.
- 키는 사람마다 자기 것(Bedrock API 키 = bearer token)을 넣는다. AWS 서명
  도구 없이 표준 클라이언트로 bedrock-mantle 엔드포인트에 보낸다
  (Anthropic 문서의 Bedrock bearer-token 경로).
"""
from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel

from .expense_policy import input_guide

TEXT_FIELDS = ("비즈니스목적", "코멘트")
FIELDS = ("경비유형", *TEXT_FIELDS)
DEFAULT_REGION = "ap-northeast-2"
MODELS = [
    ("anthropic.claude-opus-5-5", "Claude Opus 5.5 (기본)"),
    ("anthropic.claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("anthropic.claude-haiku-5-5", "Claude Haiku 5.5"),
]
DEFAULT_MODEL = MODELS[0][0]
# 모델이 요청을 거절(refusal)하면 한 번만 이 모델로 다시 보낸다. Bedrock 에는
# 서버 쪽 fallbacks 가 없어서 손으로 한다. Opus 4.8 은 Bedrock 에서 누구나 쓸 수 있다.
FALLBACK_MODEL = "anthropic.claude-opus-4-8"
MAX_TEXT = 120
WEEKDAYS = "월화수목금토일"


class AIError(Exception):
    """사람에게 그대로 보여 줄 수 있는 실패."""


class RowSuggestion(BaseModel):
    id: int
    expense_type: str | None
    purpose: str | None
    comment: str | None
    reason: str


class Suggestions(BaseModel):
    rows: list[RowSuggestion]


SYSTEM = """당신은 회사 경비 정산(SAP Concur) 작업지를 채우는 보조입니다.
법인카드 거래 한 줄마다 비어 있는 칸만 제안합니다.

규칙
- "채울_칸"에 있는 칸만 제안합니다. 나머지는 null 로 둡니다.
- 경비유형은 반드시 "경비유형_목록"에 있는 문자열을 그대로 씁니다. 목록에 맞는 것이 없거나 확신이 없으면 null.
- 비즈니스목적·코멘트는 한국어로 짧게(한 줄, 40자 안팎) 씁니다. "이미_적은_예"가 있으면 그 말투와 길이를 따릅니다.
- 날짜가 "이번_달_메모"의 일정과 맞으면 그 프로젝트명을 목적·코멘트 문장 안에 넣습니다. 프로젝트 목록에 없는 이름을 지어내지 않습니다.
- 메모나 가맹점으로 알 수 없는 사실(만난 사람, 회의 내용 등)은 지어내지 않습니다. 모르면 null 이 낫습니다.
- 사람 이름은 쓰지 않습니다.
- reason 에는 그렇게 판단한 근거를 한 줄로 씁니다(예: "가맹점이 주차장", "11/3~5 A사 출장 메모").
모든 입력 줄에 대해 id 를 그대로 돌려줍니다."""


def _row_payload(index, row, targets):
    when = str(row.get("거래일", ""))[:10]
    try:
        weekday = WEEKDAYS[date.fromisoformat(when).weekday()]
    except ValueError:
        weekday = ""
    return {
        "id": index,
        "날짜": when, "요일": weekday, "시각": str(row.get("거래시각", ""))[:5],
        "금액": row.get("금액") or row.get("합계") or "",
        "가맹점": row.get("가맹점명", ""), "매장명": row.get("매장명", ""),
        "현재_경비유형": row.get("경비유형", ""),
        "채울_칸": targets,
    }


def targets_for(row: dict) -> list[str]:
    """그 줄에서 비어 있어 AI가 채워도 되는 칸."""
    return [f for f in FIELDS if not str(row.get(f, "")).strip()]


def build_request(rows: list[dict], indexes, types, projects, memo) -> str:
    todo = []
    for i in indexes:
        targets = targets_for(rows[i])
        if targets:
            todo.append(_row_payload(i, rows[i], targets))
    examples = [{"가맹점": r.get("가맹점명", ""), "경비유형": r.get("경비유형", ""),
                 "비즈니스목적": r.get("비즈니스목적", ""), "코멘트": r.get("코멘트", "")}
                for r in rows if r.get("경비유형") and (r.get("비즈니스목적") or r.get("코멘트"))][:15]
    body = {
        "경비유형_목록": list(types),
        "프로젝트": [{"이름": p["name"], "메모": p.get("note", "")} for p in projects],
        "이번_달_메모": memo.strip(),
        "이미_적은_예": examples,
        "채울_거래": todo,
    }
    return json.dumps(body, ensure_ascii=False, indent=1), len(todo)


def check(rows: list[dict], result: Suggestions, types, codes) -> tuple[dict, list[str]]:
    """받은 제안을 확인해 {행: {칸: 값}} 과 버린 이유 목록을 낸다."""
    allowed_types = set(types)
    out, dropped = {}, []
    for item in result.rows:
        if not (0 <= item.id < len(rows)):
            continue
        row = rows[item.id]
        empty = set(targets_for(row))
        values = {}
        kind = str(row.get("경비유형", "")).strip()
        if "경비유형" in empty and item.expense_type:
            if item.expense_type in allowed_types:
                values["경비유형"] = item.expense_type
                kind = item.expense_type
            else:
                dropped.append(f"{row.get('거래일', '')} {row.get('가맹점명', '')}: 목록에 없는 유형 '{item.expense_type}'")
        fields, known = input_guide(kind, codes.get(kind)) if kind else ([], False)
        usable = set(fields) if known else set(TEXT_FIELDS)
        for name, value in (("비즈니스목적", item.purpose), ("코멘트", item.comment)):
            value = " ".join(str(value or "").split())[:MAX_TEXT]
            if value and name in empty and name in usable:
                values[name] = value
        if values:
            out[item.id] = values
    return out, dropped


def client(key: str, region: str):
    import anthropic
    if not key:
        raise AIError("Bedrock API 키가 없습니다. [AI 설정]에서 넣어 주세요.")
    return anthropic.Anthropic(
        base_url=f"https://bedrock-mantle.{region}.api.aws/anthropic",
        api_key=key, timeout=180.0, max_retries=2,
    )


def _friendly(exc) -> AIError:
    import anthropic
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return AIError("Bedrock 이 키를 받지 않았습니다. API 키가 맞는지, 그 키에 "
                       "bedrock-mantle:CallWithBearerToken·CreateInference 권한이 있는지, "
                       "키를 만든 리전과 [AI 설정]의 리전이 같은지 확인해 주세요.")
    if isinstance(exc, anthropic.NotFoundError):
        return AIError("이 리전에서 고른 모델을 쓸 수 없습니다. [AI 설정]에서 모델이나 리전을 바꿔 보세요.")
    if isinstance(exc, anthropic.RateLimitError):
        return AIError("Bedrock 사용량 한도에 걸렸습니다. 잠시 뒤 다시 해 주세요.")
    if isinstance(exc, anthropic.BadRequestError):
        return AIError(f"Bedrock 이 요청을 받지 않았습니다: {exc.message}")
    if isinstance(exc, anthropic.APIStatusError):
        return AIError(f"Bedrock 오류 ({exc.status_code}). 잠시 뒤 다시 해 주세요.")
    if isinstance(exc, anthropic.APIConnectionError):
        return AIError("Bedrock 에 연결하지 못했습니다. 인터넷·회사 프록시 설정을 확인해 주세요.")
    return AIError(str(exc))


def ask(api, model: str, request: str) -> tuple[Suggestions, str]:
    """한 번 묻는다. 거절되면 FALLBACK_MODEL 로 한 번만 다시 묻는다."""
    import anthropic
    for name in dict.fromkeys([model, FALLBACK_MODEL]):
        try:
            response = api.messages.parse(
                model=name, max_tokens=16000,
                system=SYSTEM,
                messages=[{"role": "user", "content": request}],
                output_config={"effort": "low"},
                output_format=Suggestions,
            )
        except anthropic.APIError as exc:
            raise _friendly(exc) from exc
        if response.stop_reason == "refusal":
            continue
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise AIError("AI 응답이 잘렸습니다. 줄을 나눠(선택한 줄만) 다시 해 주세요.")
        return response.parsed_output, name
    raise AIError("AI가 이 요청을 거절했습니다. 메모에 민감한 내용이 있으면 빼고 다시 해 주세요.")


def suggest(rows, indexes, cfg, projects, memo, key, region, model):
    """{행: {칸: 값}}, 버린 제안 설명, 실제로 답한 모델, 보낸 줄 수."""
    codes = cfg.get("expense_type_codes", {}) or {}
    types = list(codes)
    request, count = build_request(rows, indexes, types, projects, memo)
    if not count:
        return {}, [], model, 0
    result, used = ask(client(key, region), model, request)
    values, dropped = check(rows, result, types, codes)
    return values, dropped, used, count


def test(key, region, model) -> str:
    """연결 확인. 짧게 한 번 부른다."""
    import anthropic
    try:
        response = client(key, region).messages.create(
            model=model, max_tokens=64, output_config={"effort": "low"},
            messages=[{"role": "user", "content": "연결 확인입니다. OK 라고만 답하세요."}])
    except anthropic.APIError as exc:
        raise _friendly(exc) from exc
    return response.model
