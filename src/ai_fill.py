"""Bedrock 의 Claude 로 작업지 빈칸(경비유형·비즈니스목적·코멘트)을 제안한다.

원칙
- 제안만 한다. 사람이 이미 적은 칸은 절대 덮지 않고, 표에 넣은 뒤에도 사람이
  보고 저장해야 Concur로 간다. Ctrl+Z 한 번으로 통째로 되돌릴 수 있다.
- 보내는 것: 거래일·시각·금액·가맹점명·매장명, 이미 적힌 유형·목적·코멘트,
  줄마다 정해진 프로젝트명(ai_plan)과 그 프로젝트 메모. 카드번호·승인번호·
  사업자번호·참석자는 보내지 않는다. 프로젝트는 AI가 정하지 않는다.
- 받은 값은 믿지 않고 다시 확인한다: 유형은 설정의 목록에 있는 것만, 목적·
  코멘트는 그 유형에서 쓰는 칸에만, 길이도 자른다.
- 택시 줄은 섞는다(taxi_route): 프로그램이 숙박 날짜·시각에서 사실을 정리해
  보내고, AI는 출발·도착만 고르고, 코멘트 문구는 프로그램이 만든다.
- 키는 사람마다 자기 것(Bedrock API 키 = bearer token)을 넣는다. AWS 서명
  도구 없이 bedrock-mantle 엔드포인트(Messages API)에 먼저 보내고, 거기서 모델을
  못 찾으면(404) bedrock-runtime(InvokeModel, 'global.' 모델 ID)으로 한 번 더 보낸다.
  같은 키라도 계정·권한에 따라 한쪽만 되는 경우가 있다(2026-12 실측: 다른 사람 키가
  mantle 에서 404, 다른 도구에서는 동작).
"""
from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel

from . import taxi_route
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
    route_from: str | None
    route_to: str | None
    reason: str


class Suggestions(BaseModel):
    rows: list[RowSuggestion]


SYSTEM = """당신은 회사 경비 정산(SAP Concur) 작업지를 채우는 보조입니다.
법인카드 거래 한 줄마다 비어 있는 칸만 제안합니다.

규칙
- "채울_칸"에 있는 칸만 제안합니다. 나머지는 null 로 둡니다.
- 경비유형은 반드시 "경비유형_목록"에 있는 문자열을 그대로 씁니다. 목록에 맞는 것이 없거나 확신이 없으면 null.
- 비즈니스목적·코멘트는 한국어로 짧게(한 줄, 40자 안팎) 씁니다. "이미_적은_예"가 있으면 그 말투와 길이를 따릅니다.
- 각 줄의 "프로젝트"는 이미 정해진 값입니다. 값이 있으면 그 이름을 글자 그대로 비즈니스목적·코멘트 문장 안에 넣습니다.
  비어 있으면 프로젝트명을 쓰지 않습니다. 프로젝트를 바꾸거나 다른 프로젝트명을 쓰지 않습니다.
- "프로젝트_설명"은 문장을 쓸 때 참고만 합니다(현장·고객사 등).
- 가맹점·시각으로 알 수 없는 사실(만난 사람, 회의 내용 등)은 지어내지 않습니다. 모르면 null 이 낫습니다.
- 사람 이름은 쓰지 않습니다.
- "택시" 정보가 붙은 줄은 택시입니다. 코멘트는 null 로 두고 route_from·route_to 에 출발·도착을 고릅니다.
  반드시 "고를_수_있는_장소" 중에서 글자 그대로 고릅니다(사무실 등 다른 곳은 쓰지 않습니다).
  기본은 "규칙대로라면"을 따릅니다. 하루에 여러 번 탄 날은 순서가 이어지게 봅니다
  (예: 첫 번째는 출장지로 가는 길, 마지막은 돌아오는 길). 판단이 안 서면 둘 다 null.
  택시가 아닌 줄은 route_from·route_to 를 null 로 둡니다.
- reason 에는 그렇게 판단한 근거를 한 줄로 씁니다(예: "가맹점이 주차장", "점심 시간 식당").
모든 입력 줄에 대해 id 를 그대로 돌려줍니다."""


def _row_payload(index, row, targets, project=""):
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
        "프로젝트": project,
        "채울_칸": targets,
    }


def targets_for(row: dict, codes=None) -> list[str]:
    """그 줄에서 비어 있어 AI가 채워도 되는 칸.

    codes(설정의 경비유형 목록)를 주면, 유형이 이미 정해진 줄은 그 유형에서 쓰는
    칸만 센다 - 주차비의 빈 비즈니스목적은 채울 칸이 아니다.
    """
    empty = [f for f in FIELDS if not str(row.get(f, "")).strip()]
    kind = str(row.get("경비유형", "")).strip()
    if kind and codes is not None:
        fields, known = input_guide(kind, codes.get(kind))
        if known:
            empty = [f for f in empty if f in fields]
    return empty


def site_of(row: dict, projects, plan) -> str:
    """그 줄의 프로젝트에 적어 둔 출장지. 없으면 빈 문자열(→ '출장지')."""
    name = plan.project_for(row)[0] if plan is not None else ""
    return next((p.get("site", "") for p in projects if name and p["name"] == name), "")


def build_request(rows: list[dict], indexes, types, projects, plan, codes=None) -> str:
    """plan: ai_plan.Plan - 줄마다 프로젝트를 정한다. AI는 그 이름으로 문장만 쓴다."""
    todo, used = [], set()
    stayed = taxi_route.stays(rows)
    for i in indexes:
        targets = targets_for(rows[i], codes)
        if targets:
            project = plan.project_for(rows[i])[0] if plan is not None else ""
            used.add(project)
            payload = _row_payload(i, rows[i], targets, project)
            if "코멘트" in targets and taxi_route.is_taxi(rows[i]):
                payload["택시"] = taxi_route.facts(rows, i, stayed, site_of(rows[i], projects, plan))
            todo.append(payload)
    examples = [{"가맹점": r.get("가맹점명", ""), "경비유형": r.get("경비유형", ""),
                 "비즈니스목적": r.get("비즈니스목적", ""), "코멘트": r.get("코멘트", "")}
                for r in rows if r.get("경비유형") and (r.get("비즈니스목적") or r.get("코멘트"))][:15]
    body = {
        "경비유형_목록": list(types),
        "프로젝트_설명": [{"이름": p["name"], "메모": p.get("note", "")} for p in projects if p["name"] in used],
        "이미_적은_예": examples,
        "채울_거래": todo,
    }
    return json.dumps(body, ensure_ascii=False, indent=1), len(todo)


def check(rows: list[dict], result: Suggestions, types, codes, plan=None, names=(),
          projects=()) -> tuple[dict, list[str]]:
    """받은 제안을 확인해 {행: {칸: 값}} 과 버린 이유 목록을 낸다.

    names: 등록된 프로젝트명. 문장에 그 줄의 프로젝트가 아닌 다른 프로젝트명이
    들어 있으면 버린다 - 프로젝트는 AI가 바꾸지 못한다.
    택시 줄의 코멘트는 AI 글이 아니라 고른 출발·도착으로 프로그램이 쓴다.
    """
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
        own = plan.project_for(row)[0] if plan is not None else ""
        others = [n for n in names if n and n != own and n not in own]
        comment = item.comment
        if taxi_route.is_taxi({**row, "경비유형": kind}):
            comment = taxi_route.check(item.route_from, item.route_to, site_of(row, projects, plan))
            if comment is None and (item.route_from or item.route_to):
                dropped.append(f"{row.get('거래일', '')} {row.get('가맹점명', '')}: "
                               f"택시 구간 '{item.route_from} → {item.route_to}' 은 집·호텔·출장지가 아님")
        for name, value in (("비즈니스목적", item.purpose), ("코멘트", comment)):
            value = " ".join(str(value or "").split())[:MAX_TEXT]
            if value and any(n in value for n in others):
                dropped.append(f"{row.get('거래일', '')} {row.get('가맹점명', '')}: 다른 프로젝트명이 든 {name}")
                continue
            if value and name in empty and name in usable:
                values[name] = value
        if values:
            out[item.id] = values
    return out, dropped


ENDPOINTS = ("mantle", "runtime")


def client(key: str, region: str, endpoint: str = "mantle"):
    import anthropic
    if not key:
        raise AIError("Bedrock API 키가 없습니다. [AI 설정]에서 넣어 주세요.")
    if endpoint == "runtime":
        return anthropic.AnthropicBedrock(api_key=key, aws_region=region, timeout=180.0, max_retries=2)
    return anthropic.Anthropic(
        base_url=f"https://bedrock-mantle.{region}.api.aws/anthropic",
        api_key=key, timeout=180.0, max_retries=2,
    )


def model_prefix(endpoint: str) -> str:
    """bedrock-runtime 은 추론 프로필 ID(접두사.모델)가 필요하다. 서울은 global 만 된다."""
    return "global." if endpoint == "runtime" else ""


def on_any_endpoint(key, region, model, call):
    """mantle 에서 모델을 못 찾으면 runtime 으로. 둘 다 못 찾으면 Bedrock 의 말을 그대로 보여 준다.

    call(api, prefix) -> 결과. NotFoundError 만 다음 엔드포인트로 넘기고, 나머지 오류는 그대로 낸다.
    """
    import anthropic
    said = []
    for endpoint in ENDPOINTS:
        try:
            return call(client(key, region, endpoint), model_prefix(endpoint))
        except anthropic.NotFoundError as exc:
            said.append(f"{endpoint}: {exc.message}")
    raise AIError("이 리전에서 고른 모델을 쓸 수 없습니다. [AI 설정]에서 모델이나 리전을 바꿔 보세요. "
                  "다른 곳에서 이 키로 쓰는 모델·리전이 있으면 그것과 맞춰 주세요.\n"
                  "Bedrock 응답 - " + " / ".join(said))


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


def ask(api, model: str, request: str, prefix: str = "") -> tuple[Suggestions, str]:
    """한 번 묻는다. 거절되면 FALLBACK_MODEL 로 한 번만 다시 묻는다. 모델을 못 찾으면 NotFoundError 그대로."""
    import anthropic
    for name in dict.fromkeys([model, FALLBACK_MODEL]):
        try:
            response = api.messages.parse(
                model=prefix + name, max_tokens=16000,
                system=SYSTEM,
                messages=[{"role": "user", "content": request}],
                output_config={"effort": "low"},
                output_format=Suggestions,
            )
        except anthropic.NotFoundError:
            if name == model:
                raise                 # 다른 엔드포인트에서 다시 (on_any_endpoint)
            break                     # 대체 모델만 없으면 거절로 본다
        except anthropic.APIError as exc:
            raise _friendly(exc) from exc
        if response.stop_reason == "refusal":
            continue
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise AIError("AI 응답이 잘렸습니다. 줄을 나눠(선택한 줄만) 다시 해 주세요.")
        return response.parsed_output, name
    raise AIError("AI가 이 요청을 거절했습니다. 메모에 민감한 내용이 있으면 빼고 다시 해 주세요.")


def suggest(rows, indexes, cfg, projects, plan, key, region, model):
    """{행: {칸: 값}}, 버린 제안 설명, 실제로 답한 모델, 보낸 줄 수."""
    codes = cfg.get("expense_type_codes", {}) or {}
    types = list(codes)
    request, count = build_request(rows, indexes, types, projects, plan, codes)
    if not count:
        return {}, [], model, 0
    result, used = on_any_endpoint(key, region, model, lambda api, prefix: ask(api, model, request, prefix))
    values, dropped = check(rows, result, types, codes, plan, [p["name"] for p in projects], projects)
    return values, dropped, used, count


def test(key, region, model) -> str:
    """연결 확인. 짧게 한 번 부른다."""
    import anthropic

    def call(api, prefix):
        try:
            response = api.messages.create(
                model=prefix + model, max_tokens=64, output_config={"effort": "low"},
                messages=[{"role": "user", "content": "연결 확인입니다. OK 라고만 답하세요."}])
        except anthropic.NotFoundError:
            raise
        except anthropic.APIError as exc:
            raise _friendly(exc) from exc
        return response.model + (" (bedrock-runtime)" if prefix else "")
    return on_any_endpoint(key, region, model, call)
