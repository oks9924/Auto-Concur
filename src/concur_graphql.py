"""Concur의 GraphQL 계층을 사용자 세션으로 읽는다. 쓰기는 아직 없다.

## 왜

지금 C단계는 화면에 그려진 글자를 읽는다. 그래서 날짜 표시 서식, 로케일,
렌더링 타이밍이 전부 우리 문제가 된다. 한 계층 아래에서는 같은 값이 기계값으로
온다 - 2026-11-05 실측으로 확인했다(`docs/concur-api-20261105.md`).

## 권한

새 자격증명이 아니다. `browser.launch` 가 준 컨텍스트의 `request` 는 **그 컨텍스트의
쿠키를 공유한다.** 즉 사람이 SSO로 로그인한 그 세션으로 나간다. 실측에서 이 호출에
`authorization` 헤더가 없었다 - 인증이 `.concursolutions.com` 쿠키에 실려 있다는 뜻이다.

파이썬에서 부르는 쪽이 페이지 안에서 `fetch` 하는 것보다 간단하다. 엔드포인트가
`www-eu2.api...` 로 페이지와 다른 출처인데, CORS는 브라우저가 페이지 JS에 거는
제약이라 직접 HTTP 클라이언트에는 해당되지 않는다.

## 지금 단계

**읽기만 한다.** 목적은 같은 목록을 DOM과 둘 다 읽어서 비교하는 것이다. 어긋나면
DOM을 믿고 기록한다. 한동안 일치한 뒤에 쓰기를 생각한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

ENDPOINT = 'https://www-eu2.api.concursolutions.com/spend-graphql/graphql'

# 질의문은 실측에서 받은 것이다(2026-11-05). 지어낸 것이 아니다.
# 쓰지 않는 필드는 덜어냈다.

# userId/contextRole 이 nullable 이고 employee 가 자기 userId 를 돌려준다.
# 그래서 reportId 하나로 시작할 수 있다.
IDENTIFY = '''query GetReportIdAndKey($userId: String, $contextRole: ContextRoleType, $rptKey: String, $reportId: String) {
  employee(userId: $userId, contextRole: $contextRole) {
    userId
    contextRole
    expenseReport(reportId: $reportId, rptKey: $rptKey) { reportId rptKey }
  }
}'''

ENTRIES = '''query GetExistingExpenseEntries($userId: String!, $reportId: String!, $contextRole: ContextRoleType!) {
  reportEntriesDetails(userId: $userId, reportId: $reportId, contextRole: $contextRole) {
    reportId
    entries {
      expenseId
      summary {
        id
        parentExpenseId
        transactionDate
        transactionAmount { value currencyCode }
        vendor { description name }
        expenseType { id code name }
        receiptImageId
        eReceiptImageId
        isImageRequired
        attendeeCount
        meta { hasReceiptImage hasItemizations hasSourceCreditCard hasSourceEReceipt }
      }
    }
  }
}'''


# 해외 결제(2026-12-10 실측: THB)는 transactionAmount 가 현지 통화다. 카드 전표는 원화라
# 그대로는 맞출 수 없다. 같은 목록의 postedAmount(리포트 통화로 환산·게시된 금액, 실측 문서
# 2026-11-05 의 필드)를 함께 받아 원화일 때만 그 금액으로 맞춘다. 서버가 이 판을 거부하면
# 기본 질의로 돌아간다 - 보완 때문에 목록 읽기 전체가 멈추면 안 된다.
ENTRIES_POSTED = ENTRIES.replace(
    'transactionAmount { value currencyCode }',
    'transactionAmount { value currencyCode } postedAmount { value currencyCode }')
_POSTED = {'ok': None}  # None: 아직 모름, True: 됨, False: 거부됨(이 실행에서는 다시 안 씀)


class GraphQLError(Exception):
    """호출이 실패했거나 응답 모양이 예상과 다르다. 추측해서 메우지 않는다."""

    status: int | None = None  # HTTP 상태로 거절됐을 때만 채운다 (참석자 검색이 400 을 가린다)


def _why(res) -> str:
    """오류 응답의 본문을 짧게 붙인다. GraphQL 은 거기에 이유를 적는다.

    이걸 안 읽어서 한 번 헛걸음했다(2026-11-05 introspection 400). 본문은 오류
    메시지이지 거래 값이 아니므로 그대로 보여도 된다.
    """
    try:
        text = (res.text() or '').strip().replace('\n', ' ')
    except Exception:
        return ''
    return f' — {text[:300]}' if text else ''


def call(ctx, name: str, query: str, variables: dict) -> dict:
    """작전 하나를 부르고 `data` 를 준다.

    실패는 조용히 넘기지 않는다. 문서 없는 계층이라 응답 모양이 바뀌면 그걸
    알아야 하고, 모르는 모양을 추측으로 메우면 틀린 값을 쓰게 된다.
    """
    try:
        res = ctx.request.post(
            ENDPOINT,
            data={'operationName': name, 'query': query, 'variables': variables},
            headers={'content-type': 'application/json', 'accept': 'application/json'},
            timeout=30000)
    except Exception as exc:  # 네트워크·세션 문제
        raise GraphQLError(f'{name} 호출 실패: {type(exc).__name__}: {exc}') from exc
    if not res.ok:
        refused = GraphQLError(f'{name} 호출이 HTTP {res.status} 를 받았습니다' + _why(res))
        refused.status = res.status
        raise refused
    try:
        body = res.json()
    except Exception as exc:
        raise GraphQLError(f'{name} 응답을 JSON으로 읽지 못했습니다') from exc
    errors = body.get('errors') if isinstance(body, dict) else None
    if errors:
        first = errors[0].get('message') if isinstance(errors[0], dict) else str(errors[0])
        raise GraphQLError(f'{name} 이(가) 오류를 돌려줬습니다: {first}')
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise GraphQLError(f'{name} 응답에 data 가 없습니다')
    return data


def identify(ctx, report_id: str) -> tuple[str, str]:
    """이 세션의 userId·contextRole 을 받아온다. 리포트가 맞는지도 확인한다."""
    data = call(ctx, 'GetReportIdAndKey', IDENTIFY,
                {'userId': None, 'contextRole': None, 'rptKey': None, 'reportId': report_id})
    employee = data.get('employee') or {}
    user_id, role = employee.get('userId'), employee.get('contextRole')
    if not user_id or not role:
        raise GraphQLError('세션의 userId·contextRole 을 받지 못했습니다')
    report = employee.get('expenseReport')
    if not report or not report.get('reportId'):
        # 제일 있을 법한 실패다. 주소창의 ID가 GraphQL이 받는 reportId가 아니라
        # rptKey 쪽일 수 있다. 그러면 사람이 다음에 뭘 봐야 하는지 알아야 한다.
        raise GraphQLError(
            f'이 리포트 ID로 조회가 되지 않았습니다: {report_id}\n'
            '  주소창의 ID가 GraphQL이 받는 reportId가 아닐 수 있습니다(rptKey 쪽).\n'
            '  아무것도 바꾸지 않았습니다 - 이 출력을 그대로 전해 주세요.')
    found = report.get('reportId')
    if found != report_id:
        # 다른 리포트를 읽고 있으면 비교 자체가 무의미하다.
        raise GraphQLError(f'리포트가 다릅니다: 요청 {report_id} / 응답 {found}')
    return user_id, role


@dataclass
class Entry:
    """DOM의 attach_receipts.Row 와 비교할 수 있는 만큼만 담는다."""
    expense_id: str
    when: date | None
    amount: int | None
    vendor: str = ''
    expense_type: str = ''
    has_receipt: bool | None = None
    expense_type_code: str = ''
    has_itemizations: bool | None = None
    parent_expense_id: str | None = None
    receipt_image_id: str = ''
    attendee_count: int | None = None
    raw_date: str = ''
    raw_amount: str = ''
    note: str = ''
    foreign: str = ''   # 해외 결제면 현지 금액(예: 'THB 1,250'). amount 는 원화 환산액


def _as_date(value) -> tuple[date | None, str]:
    if not isinstance(value, str) or not value:
        return None, '날짜 없음'
    try:
        return date.fromisoformat(value), ''
    except ValueError:
        # ISO가 아니면 추측하지 않는다. 실측에서는 전부 ISO였다.
        return None, f'ISO 날짜가 아님: {value!r}'


def _as_amount(money) -> tuple[int | None, str]:
    """KRW 정수만 받는다. 저장소의 기존 정책과 같다."""
    if not isinstance(money, dict):
        return None, '금액 없음'
    value, code = money.get('value'), money.get('currencyCode')
    if code and code != 'KRW':
        return None, f'KRW가 아님: {code}'
    if isinstance(value, bool) or value is None:
        return None, '금액 없음'
    if isinstance(value, int):
        return value, ''
    if isinstance(value, float) and value.is_integer():
        return int(value), ''
    # 소수 원 단위는 반올림하지 않는다.
    return None, f'정수가 아님: {value!r}'


def entries(ctx, report_id: str, user_id: str, context_role: str) -> list[Entry]:
    variables = {'userId': user_id, 'reportId': report_id, 'contextRole': context_role}
    data = None
    if _POSTED['ok'] is not False:
        try:
            data = call(ctx, 'GetExistingExpenseEntries', ENTRIES_POSTED, variables)
            _POSTED['ok'] = True
        except GraphQLError as exc:
            _POSTED['ok'] = False
            _say_once('posted', f'  (원화 환산 금액을 받지 못해 기본 목록으로 읽습니다: {exc})')
    if data is None:
        data = call(ctx, 'GetExistingExpenseEntries', ENTRIES, variables)
    details = data.get('reportEntriesDetails') or {}
    if details.get('reportId') != report_id:
        raise GraphQLError('목록 응답의 리포트 ID가 요청과 다릅니다')
    raw = details.get('entries')
    if not isinstance(raw, list):
        raise GraphQLError('목록 응답에 entries 배열이 없습니다')
    found = []
    for item in raw:
        summary = (item or {}).get('summary') or {}
        when, why_date = _as_date(summary.get('transactionDate'))
        amount, why_amount = _as_amount(summary.get('transactionAmount'))
        foreign = ''
        if amount is None and why_amount.startswith('KRW가 아님'):
            posted, _ = _as_amount(summary.get('postedAmount'))
            if posted is not None:
                money = summary.get('transactionAmount') or {}
                foreign = f"{money.get('currencyCode')} {money.get('value')}"
                amount, why_amount = posted, ''
        meta = summary.get('meta') or {}
        found.append(Entry(
            expense_id=item.get('expenseId') or summary.get('id') or '',
            when=when, amount=amount,
            vendor=(summary.get('vendor') or {}).get('description') or '',
            expense_type=(summary.get('expenseType') or {}).get('name') or '',
            expense_type_code=str((summary.get('expenseType') or {}).get('code') or ''),
            has_receipt=meta.get('hasReceiptImage'),
            has_itemizations=meta.get('hasItemizations'),
            parent_expense_id=summary.get('parentExpenseId'),
            receipt_image_id=str(summary.get('receiptImageId') or ''),
            attendee_count=summary.get('attendeeCount') if isinstance(summary.get('attendeeCount'), int) else None,
            raw_date=str(summary.get('transactionDate') or ''),
            raw_amount=str((summary.get('transactionAmount') or {}).get('value', '')),
            note='; '.join(x for x in (why_date, why_amount) if x), foreign=foreign))
    return found


def top_level(found: list[Entry]) -> list[Entry]:
    """명세 자식 행은 뺀다. 화면 목록에는 부모만 나온다."""
    return [e for e in found if not e.parent_expense_id]


# ---------------------------------------------------------------------------
# 빈 자리 보완 (2026-11-05)
#
# 화면 읽기를 대체하지 않는다. **비어 있는 자리만** 채우고, 두 경로가 서로 다른
# 값을 말하면 어느 쪽도 고르지 않고 비운다.
#
# 왜 이렇게 하나: 경비는 한 달에 한 번이라 "표본을 쌓아 판단" 이 몇 달짜리가 된다.
# 그래서 지금 붙이는데, 대체가 아니라 **교차검증**으로 붙인다. 어긋나면 값을 비우고
# 기존 대상별 보류(`target_matching`)가 그 거래만 붙잡게 한다 - 화면 혼자 결정하는
# 지금보다 보수적이다.
#
# 비어 있는 것과 어긋나는 것은 다르다. 화면이 못 읽은 것은 모순이 아니라 공백이다.

import os
import time

_CACHE: dict[str, tuple[float, list[Entry] | None]] = {}

# 저장 직후 재조회가 묵은 값을 보지 않을 만큼 짧게. 그러면서 ready_report 의
# '3회 연속 같은 결과' 판정(500ms 간격 = 1.5초)보다 훨씬 길어야 한다 - 짧으면
# 폴링 중에 결과가 바뀌어 목록이 영원히 안정되지 않는다.
_TTL = 20.0
_TOLD: set[str] = set()


def disabled() -> bool:
    """끌 수 있어야 한다. 문서 없는 계층에 기대는 보완이다."""
    return bool(os.environ.get('AUTO_CONCUR_NO_GRAPHQL'))


def _say_once(key: str, message: str) -> None:
    if key not in _TOLD:
        _TOLD.add(key)
        print(message)


def _cached(ctx, report_id: str) -> list[Entry] | None:
    now = time.monotonic()
    hit = _CACHE.get(report_id)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    try:
        user_id, role = identify(ctx, report_id)
        found = entries(ctx, report_id, user_id, role)
    except GraphQLError as exc:
        # 진단이 본 작업을 막으면 안 된다. 화면 값으로 그냥 간다.
        _say_once('fail', f'  (GraphQL 보완을 쓰지 못했습니다: {exc})')
        _CACHE[report_id] = (now, None)
        return None
    _CACHE[report_id] = (now, found)
    return found


# 방금 쓴 경비. 쓰고 나면 두 계층이 잠깐 다르게 말한다 - 화면은 바로 바뀌는데
# 목록 질의는 따라오는 데 시간이 걸린다(2026-11-06 실측: 영수증을 붙인 직후
# 화면 True / GraphQL False). 그건 '어긋남' 이 아니라 전파 지연이다.
_JUST_WROTE: dict[str, float] = {}
_SETTLE = 90.0


def wrote(expense_id: str) -> None:
    if expense_id:
        _JUST_WROTE[expense_id] = time.monotonic()


def settling(expense_id: str) -> bool:
    at = _JUST_WROTE.get(expense_id)
    return at is not None and time.monotonic() - at < _SETTLE


def forget(report_id: str | None = None) -> None:
    """저장 뒤처럼 값이 바뀐 것을 아는 시점에 캐시를 버린다."""
    _CACHE.pop(report_id, None) if report_id else _CACHE.clear()


def _report_id_of(page) -> str | None:
    from .report_session import report_key
    from urllib.parse import urlsplit
    parts = urlsplit(page.url)
    path = parts.path.split('/expenses/')[0].rstrip('/')
    key = report_key(f'{parts.scheme}://{parts.netloc}{path}')
    return key[1] if key else None


def fill_gaps(page, rows: list) -> list:
    """화면이 못 읽은 날짜·금액·영수증만 채운다. 어긋나면 비운다.

    rows 는 `attach_receipts.Row` 목록이다. 제자리에서 고치고 그대로 돌려준다.

    **무슨 일이 있어도 예외를 올려보내지 않는다.** 이건 보완이고, 보완이 본
    작업을 막으면 지금까지 되던 것이 안 되게 된다. 그걸 '모든 접근을 다
    감쌌겠지' 로 믿지 않고 여기서 한 번 막는다.
    """
    try:
        return _fill(page, rows)
    except Exception as exc:
        _say_once('guard', f'  (GraphQL 보완을 건너뜁니다: {type(exc).__name__}: {exc})')
        return rows


def _fill(page, rows: list) -> list:
    if disabled() or not rows:
        return rows
    # 빈 자리가 있을 때만 묻지 않는다. 그러면 값이 다 찬 행의 '어긋남' 을 놓치고,
    # 교차검증이라는 목적 자체가 없어진다. 비용은 아래 캐시가 막는다 - 같은
    # 리포트를 _TTL 초 안에 다시 묻지 않으므로, 500ms 폴링 루프에서도 호출이
    # 늘지 않는다.
    report_id = _report_id_of(page)
    if not report_id:
        return rows
    found = _cached(page.context, report_id)
    if not found:
        return rows
    by_id = {e.expense_id: e for e in found if e.expense_id}
    filled, clashed, settled, either = [], [], [], []
    for row in rows:
        api = by_id.get(row.expense_id or '')
        if api is None:
            continue
        for what, attribute in (('날짜', 'when'), ('금액', 'amount'), ('영수증', 'has_receipt')):
            mine, theirs = getattr(row, attribute), getattr(api, attribute)
            if theirs is None:
                continue
            if mine is None:
                setattr(row, attribute, theirs)
                filled.append(f'{row.expense_id[:8]} {what}')
            elif mine != theirs:
                if attribute == 'has_receipt':
                    # 영수증은 한쪽이라도 '있다' 면 있는 것으로 본다 (2026-12-09 실측).
                    # 첨부 직후에는 GraphQL 이 늦고(화면 True / GraphQL False), 목록이
                    # 길어지면 화면이 이미 붙은 영수증의 썸네일을 못 그린다(화면 False /
                    # GraphQL True, 한 번에 30건). 두 경우 모두 '있다' 쪽이 맞았다.
                    # 비우면 멀쩡히 붙은 건이 전부 보류되고, '없다' 를 고르면 중복 첨부가
                    # 된다. '있다' 를 고르는 쪽의 최악은 첨부 누락이고, 다음 실행에서
                    # 사람이 볼 수 있는 상태로 남는다.
                    row.has_receipt = True
                    either.append(f'{row.expense_id[:8]}')
                    continue
                if settling(row.expense_id):
                    # 방금 쓴 경비다. 두 계층이 다른 것은 전파 지연이지 모순이
                    # 아니다. 화면이 더 최신이므로 화면 값을 둔다.
                    settled.append(f'{row.expense_id[:8]} {what}')
                    continue
                # 어느 쪽도 고르지 않는다. 비우면 대상별 보류가 받아 간다.
                setattr(row, attribute, None)
                clashed.append(f'{row.expense_id[:8]} {what}: 화면 {mine} / GraphQL {theirs}')
    # 같은 경비의 같은 칸은 한 실행에 한 번만 알린다. 목록을 읽을 때마다 같은 해외 결제(빈 금액)가
    # 되풀이돼 마일리지 한 건에 2~4줄씩 찍혔다(2026-12-10 실측).
    fresh = [x for x in filled if 'filled:' + x not in _TOLD]
    _TOLD.update('filled:' + x for x in fresh)
    if fresh:
        print(f'  (GraphQL이 화면의 빈 값 {len(fresh)}건을 채웠습니다: '
              + ', '.join(fresh[:6]) + (' ...' if len(fresh) > 6 else '') + ')')
    if settled:
        _say_once('settling', '  (방금 쓴 값이라 GraphQL이 아직 못 따라왔습니다 — 화면 값을 씁니다: '
                  + ', '.join(sorted(set(settled))[:4]) + ')')
    if either:
        _say_once('receipt-either', '  (영수증 유무를 화면과 GraphQL 중 한쪽이라도 \'있음\'이면 있음으로 봅니다 — '
                  '중복 첨부를 막기 위해서입니다)')
    if clashed:
        print(f'  (두 경로가 어긋난 {len(clashed)}건은 값을 비웠습니다 — 해당 거래만 보류됩니다)')
        for line in clashed[:6]:
            print('    ' + line)
    return rows


# ---------------------------------------------------------------------------
# 쓰기 (2026-11-05). 저장과 영수증 첨부만.
#
# ## 질의문을 직접 썼다
#
# 읽기는 실측 질의문을 그대로 썼지만 `UpdateExistingExpenseEntry` 는 기록이 4000자에서
# 잘려서 재생할 수 없다. 그래서 **관측된 필드 이름만으로 최소 문서를 만들었다.**
# 원본이 끌어오는 거대한 프래그먼트와 `CDS_addRecentExpenseTypes`(policyId 필요)는
# 우리에게 필요 없다. 고른 필드는 전부 기록된 문서 본문에 실제로 있던 것이다.
#
# 보강 근거: DOM 쪽 셀렉터가 `#businessPurpose` / `textarea#comment` 이고
# GraphQL 의 `fields` 도 `businessPurpose` / `comment` 다. 이름이 같다.
#
# ## 보내기 전에 한 번 검증한다
#
# `@skip(if: $skip)` 로 같은 문서·같은 변수를 보내면 **문서와 변수는 검증되고
# resolver 는 실행되지 않는다.** 즉 쓰지 않고 모양만 확인할 수 있다. 실행당 한 번
# 돌려서, 내가 만든 문서가 틀렸으면 아무것도 건드리기 전에 안다.
#
# ## 실패했을 때 되돌아가지 않는다
#
# 보내기 전에 막힌 것(NotSent)과 보낸 뒤 결과를 모르는 것(MaybeSent)은 다르다.
# 전자는 화면 경로로 넘어가도 안전하지만, 후자는 **재시도도 폴백도 하지 않는다** -
# 둘 다 이중 저장이 될 수 있다. `concur_ui.click_target` 이 "클릭 결과를 확인할 수
# 없으면 재클릭하지 않는다" 로 같은 판단을 이미 하고 있다.

UPLOAD_ENDPOINT = 'https://www-eu2.api.concursolutions.com/spend-graphql/upload'

UPDATE_FIELDS = '''mutation UpdateExistingExpenseEntry($reportId: ID!, $expenseId: ID!, $contextRole: ContextRoleType!, $userId: ID!, $fields: UpdateExpenseFieldsInput!, $skip: Boolean! = false) {
  updateExpense(
    dataContext: {reportId: $reportId, expenseId: $expenseId, fields: $fields, shouldCopyDownFields: false}
    userContext: {userId: $userId, contextType: $contextRole}
  ) @skip(if: $skip) {
    id
    entry { id transactionDate transactionAmount { value currencyCode } }
    entryExceptions {
      countOfExceptions
      hasBlockingExceptions
      entryExceptions { exceptionCode isBlocking message parameters { missingFields { fields fieldIds } } }
    }
  }
}'''

# 이건 실측 문서 그대로다(__typename 만 덜어냈다).
ATTACH_IMAGE = '''mutation AttachImage($userId: String!, $contextRole: ContextRoleType!, $reportId: String!, $expenseId: String!, $imageId: String!, $skip: Boolean! = false) {
  employee(userId: $userId, contextRole: $contextRole) {
    expenseReport(reportId: $reportId) {
      entry(expenseId: $expenseId) {
        attachImage(imageId: $imageId) @skip(if: $skip) { id receiptImageId }
      }
    }
  }
}'''


class NotSent(GraphQLError):
    """보내기 전에 막혔다. 아무것도 쓰이지 않았으므로 화면 경로로 넘어가도 안전하다."""


class MaybeSent(GraphQLError):
    """보냈는데 결과를 확신할 수 없다. 재시도도 폴백도 하지 않는다 - 이중 저장이 된다."""

    body = None  # 서버가 돌려준 JSON 본문(읽었을 때만). 검증 거절인지 가리는 데 쓴다


@dataclass
class Saved:
    expense_id: str
    blocking: bool
    messages: tuple[str, ...]
    missing: tuple[str, ...]


def _exceptions(node) -> Saved:
    """저장 응답에 같이 오는 예외를 읽는다. 응답이 곧 검증이다."""
    found = node or {}
    rows = found.get('entryExceptions') or []
    messages, missing = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get('message'):
            messages.append(str(row['message']))
        fields = ((row.get('parameters') or {}).get('missingFields') or {})
        for name in (fields.get('fields') or []):
            missing.append(str(name))
    return Saved('', bool(found.get('hasBlockingExceptions')),
                 tuple(messages), tuple(dict.fromkeys(missing)))


def _write(ctx, name: str, query: str, variables: dict, *, verbatim: bool = False, dry: bool) -> dict:
    """쓰기 호출. 보냈는지 못 보냈는지를 예외 종류로 가린다.

    `verbatim` 은 화면 문서를 그대로 보내는 쓰기다(마일리지 생성). 그 문서에는 `$skip` 이 없으므로
    변수를 덧붙이지 않고, 사전검증도 할 수 없다.
    """
    if verbatim and dry:
        raise NotSent(f'{name} 은(는) 화면 문서 그대로라 사전검증을 할 수 없습니다')
    payload = dict(variables) if verbatim else dict(variables, skip=dry)
    try:
        res = ctx.request.post(
            ENDPOINT, data={'operationName': name, 'query': query, 'variables': payload},
            headers={'content-type': 'application/json', 'accept': 'application/json'},
            timeout=30000)
    except Exception as exc:
        # 보냈는지 모른다. 타임아웃이 이미 서버에 닿은 뒤였을 수 있다.
        kind = NotSent if dry else MaybeSent
        raise kind(f'{name} 호출 실패: {type(exc).__name__}: {exc}') from exc
    if not res.ok:
        kind = NotSent if dry else MaybeSent
        refused = kind(f'{name} 이(가) HTTP {res.status} 를 받았습니다' + _why(res))
        refused.status = res.status
        try:
            refused.body = res.json()
        except Exception:
            refused.body = None
        raise refused
    try:
        body = res.json()
    except Exception as exc:
        kind = NotSent if dry else MaybeSent
        raise kind(f'{name} 응답을 JSON으로 읽지 못했습니다') from exc
    errors = (body or {}).get('errors')
    if errors:
        first = errors[0].get('message') if isinstance(errors[0], dict) else str(errors[0])
        kind = NotSent if dry else MaybeSent
        refused = kind(f'{name} 이(가) 오류를 돌려줬습니다: {first}')
        refused.status = res.status
        refused.body = body
        raise refused
    data = (body or {}).get('data')
    if not isinstance(data, dict):
        kind = NotSent if dry else MaybeSent
        raise kind(f'{name} 응답에 data 가 없습니다')
    return data


# (세션 주소, 리포트) -> (세션, userId, contextRole). 세션 객체도 함께 둔다 - 닫힌 세션의 주소를
# 새 세션이 물려받으면 id() 만으로는 다른 세션의 값을 꺼내게 된다(같은 프로그램에서 여러 번 실행).
_IDS: dict[tuple[int, str], tuple[object, str, str]] = {}


def ids(page) -> tuple[str, str, str]:
    """(reportId, userId, contextRole). 실패는 NotSent 다 - 아직 안 보냈다.

    같은 세션·리포트에서는 한 번만 묻는다. 경비마다 쓰기 전에 부르므로, 매번 물으면
    API로 바꾼 의미가 줄어든다. 사람은 같은 세션에서 바뀌지 않는다.
    """
    report_id = _report_id_of(page)
    if not report_id:
        raise NotSent('지금 화면에서 리포트 ID를 알 수 없습니다')
    key = (id(page.context), report_id)
    cached = _IDS.get(key)
    if cached is None or cached[0] is not page.context:
        try:
            user_id, role = identify(page.context, report_id)
        except GraphQLError as exc:
            raise NotSent(str(exc)) from exc
        cached = _IDS[key] = (page.context, user_id, role)
    return report_id, cached[1], cached[2]


def save_fields(page, expense_id: str, fields: dict) -> Saved:
    """경비의 필드를 저장한다. 보낸 필드만 바뀐다(희소 업데이트).

    `fields` 는 예: {'businessPurpose': '...', 'comment': '...'}
    """
    if not expense_id or not fields:
        raise NotSent('저장할 경비 ID나 필드가 없습니다')
    report_id, user_id, role = ids(page)
    args = {'reportId': report_id, 'expenseId': expense_id, 'userId': user_id,
            'contextRole': role, 'fields': fields}
    # 쓰기 전에 문서·변수를 검증한다. resolver 는 실행되지 않는다.
    _write(page.context, 'UpdateExistingExpenseEntry', UPDATE_FIELDS, args, dry=True)
    data = _write(page.context, 'UpdateExistingExpenseEntry', UPDATE_FIELDS, args, dry=False)
    found = data.get('updateExpense')
    if not isinstance(found, dict):
        raise MaybeSent('저장 응답에 updateExpense 가 없습니다')
    forget(report_id)  # 목록 캐시가 묵은 값을 들고 있지 않게 한다
    wrote(expense_id)
    result = _exceptions(found.get('entryExceptions'))
    result.expense_id = expense_id
    return result


def attach_receipt(page, expense_id: str, path) -> str:
    """영수증 파일을 올리고 경비에 붙인다. 붙은 이미지 ID를 돌려준다."""
    from pathlib import Path
    target = Path(path)
    if not expense_id:
        raise NotSent('붙일 경비 ID가 없습니다')
    if not target.is_file():
        raise NotSent(f'영수증 파일이 없습니다: {target}')
    report_id, user_id, role = ids(page)

    suffix = target.suffix.lower()
    mime = {'.pdf': 'application/pdf', '.png': 'image/png', '.gif': 'image/gif',
            '.tif': 'image/tiff', '.tiff': 'image/tiff'}.get(suffix, 'image/jpeg')
    try:
        res = page.context.request.post(
            UPLOAD_ENDPOINT,
            multipart={'file': {'name': target.name, 'mimeType': mime,
                                'buffer': target.read_bytes()}},
            timeout=60000)
    except Exception as exc:
        # 업로드는 경비를 건드리지 않는다. 떠 있는 이미지가 생길 뿐이라 되돌아가도 안전하다.
        raise NotSent(f'영수증 업로드 실패: {type(exc).__name__}: {exc}') from exc
    if not res.ok:
        raise NotSent(f'영수증 업로드가 HTTP {res.status} 를 받았습니다' + _why(res))
    try:
        image_id = (res.json() or {}).get('imageId')
    except Exception as exc:
        raise NotSent('영수증 업로드 응답을 읽지 못했습니다') from exc
    if not image_id:
        raise NotSent('영수증 업로드 응답에 imageId 가 없습니다')

    args = {'reportId': report_id, 'expenseId': expense_id, 'userId': user_id,
            'contextRole': role, 'imageId': image_id}
    _write(page.context, 'AttachImage', ATTACH_IMAGE, args, dry=True)
    data = _write(page.context, 'AttachImage', ATTACH_IMAGE, args, dry=False)
    entry = (((data.get('employee') or {}).get('expenseReport') or {}).get('entry') or {})
    attached = (entry.get('attachImage') or {}).get('receiptImageId')
    if not attached:
        raise MaybeSent('첨부 응답에 receiptImageId 가 없습니다')
    forget(report_id)
    wrote(expense_id)
    return attached


# 숙박 '가격 동일' 명세. 실측 문서(2026-11-05, 10599자)에서 우리가 쓰는 부분만
# 남겼다 - 원본이 끌어오는 프래그먼트 일곱 개는 필요 없다.
#
# `roomRateExpenseTypeId` 는 원본 문서에서 `String!` 로 선언되지만 **필드 인자
# 자체는 선택**이다(2026-11-05 시험에서 확인. 대조군 4건이 전부 거부된 유효한
# 판이었다). 그래서 뺐다 - 그 값의 출처를 아직 못 찾았는데, 안 보내도 된다.
CREATE_SAME_ROOM_RATE = '''mutation CreateSameRoomRateMutation($reportId: String!, $expenseId: String!, $userId: String!, $contextRole: ContextRoleType!, $roomRateObject: RoomRateAndTax!, $skip: Boolean! = false) {
  createSameRoomRateItemizations(
    reportId: $reportId
    expenseId: $expenseId
    userId: $userId
    contextRole: $contextRole
    roomRateObject: $roomRateObject
  ) @skip(if: $skip) {
    status { success }
    entry { id transactionAmount { value currencyCode } }
    entryExceptions {
      countOfExceptions
      hasBlockingExceptions
      entryExceptions { exceptionCode isBlocking message parameters { missingFields { fields fieldIds } } }
    }
  }
}'''


def itemized(page, expense_id: str) -> bool | None:
    """이 경비에 이미 명세가 있나. **모르면 None 이고, 모르면 만들지 않는다.**

    이 mutation 은 명세를 '만든다'. 이미 있는데 또 만들면 중복이 된다. 그래서
    아니라고 확신할 때만 쓴다.
    """
    try:
        report_id = _report_id_of(page)
        found = _cached(page.context, report_id) if report_id else None
    except Exception:
        return None
    for entry in found or []:
        if entry.expense_id == expense_id:
            return entry.has_itemizations
    return None


# 1박 요금이 제각각인 명세. 실측 문서(2026-11-05, 10612자)에서 쓰는 부분만 남겼다.
#
# `SameRoomRate` 와 다른 점은 `roomRateObject` 가 **리스트**라는 것 하나다.
# 20만원 3박이면 [{66667}, {66667}, {66666}] 을 보낸다 - `nightly_split` 결과
# 그대로다. 합이 경비 총액과 정확히 맞으므로 '가격 동일' 로 보낼 때처럼 1원이
# 넘치거나 모자라지 않는다.
CREATE_DIFFERENT_ROOM_RATE = '''mutation CreateDifferentRoomRateMutation($reportId: String!, $expenseId: String!, $userId: String!, $contextRole: ContextRoleType!, $roomRateObject: [RoomRateAndTax!]!, $skip: Boolean! = false) {
  createDifferentRoomRateItemizations(
    reportId: $reportId
    expenseId: $expenseId
    userId: $userId
    contextRole: $contextRole
    roomRateObject: $roomRateObject
  ) @skip(if: $skip) {
    status { success }
    entry { id transactionAmount { value currencyCode } }
    entryExceptions {
      countOfExceptions
      hasBlockingExceptions
      entryExceptions { exceptionCode isBlocking message parameters { missingFields { fields fieldIds } } }
    }
  }
}'''


def itemize(page, expense_id: str, nightly: list[int]) -> Saved:
    """숙박 명세를 만든다. 1박 요금이 같으면 Same, 다르면 Different 로 간다.

    `nightly` 는 `sheet.nightly_split` 결과다 - 합이 경비 총액과 정확히 맞는다.
    """
    if not expense_id or not nightly or any(
            not isinstance(n, int) or isinstance(n, bool) or n <= 0 for n in nightly):
        raise NotSent('명세를 만들 경비 ID나 1박 요금이 없습니다')
    report_id, user_id, role = ids(page)
    args = {'reportId': report_id, 'expenseId': expense_id, 'userId': user_id,
            'contextRole': role}
    if len(set(nightly)) == 1:
        name, query = 'CreateSameRoomRateMutation', CREATE_SAME_ROOM_RATE
        args['roomRateObject'] = {'roomRate': nightly[0]}
        root = 'createSameRoomRateItemizations'
    else:
        name, query = 'CreateDifferentRoomRateMutation', CREATE_DIFFERENT_ROOM_RATE
        args['roomRateObject'] = [{'roomRate': n} for n in nightly]
        root = 'createDifferentRoomRateItemizations'
    _write(page.context, name, query, args, dry=True)
    data = _write(page.context, name, query, args, dry=False)
    found = data.get(root)
    if not isinstance(found, dict):
        raise MaybeSent(f'명세 응답에 {root} 가 없습니다')
    if (found.get('status') or {}).get('success') is False:
        raise MaybeSent('Concur가 명세 생성을 실패로 표시했습니다')
    forget(report_id)
    result = _exceptions(found.get('entryExceptions'))
    result.expense_id = expense_id
    return result


# ---------------------------------------------------------------------------
# 참석자 (2026-11-05). 전에 실제로 데이터를 날린 자리라 가장 보수적으로 간다.
#
# 세 걸음이다.
#   1. `Attendee.GetAttendeeTypes` (구형 .NET 라우터) -> atnTypeKey 목록
#   2. `attendeesByPredictiveSearch(searchTerms, ...)` -> 후보
#   3. `SaveExpenseAttendees` -> 저장
#
# **`saveAttendeesLegacy` 는 목록을 통째로 교체한다.** 그게 전에 참석자가 다
# 지워진 사고의 메커니즘이다. 그래서 보낼 목록을 확신할 때만 보낸다 - 한 명이라도
# 유일하게 못 고르면 아무것도 보내지 않는다.

LEGACY_PATH = '/expense/expenseDotNet/Proxy/expenseRouter.ashx'

# 실측 헤더(2026-11-05). 응답 모양을 바꾸는 스위치라 값이 필요하다.
LEGACY_HEADERS = {'content-type': 'application/json',
                  'camelcase': 'Y', 'fixjson': 'Y', 'x-nui': 'Y'}

# 화면이 보내는 문서 그대로다(2026-12-10 여섯 번째 실측). 우리가 줄여 만든 문서는 실제 계정에서
# HTTP 400 이었다. 문서는 `concur_attendee_search_document` 에 해시로 고정해 둔다.
from .concur_attendee_search_document import DOCUMENT as SEARCH_ATTENDEES  # noqa: E402

# 검색에 넘길 참석자 유형 키를 손으로 정해 둘 자리. 비어 있으면 `GetAttendeeTypes` 의 키를 쓴다.
# 화면은 Business Meals (Staff Only) 에서 [2, 2001] 을 보냈다(유형 10개 중 2개). 경비유형마다
# 어떤 키를 고르는지 규칙은 아직 모른다 - 그래서 기본값으로 박아 두지 않는다.
ATTENDEE_TYPE_KEYS: tuple[int, ...] = ()

# 저장은 화면이 보내는 문서 그대로다(2026-12-10 survey11 실측). 전에는 `@skip` 을 붙인 우리 문서였다.
# 문서는 `concur_attendee_save_document` 에 해시로 고정해 둔다.
from .concur_attendee_save_document import DOCUMENT as SAVE_ATTENDEES_DOCUMENT  # noqa: E402


# 화면이 `GetAttendeeTypes` 앞에 부르는 질의(2026-12-10 실측, inspect-out/survey5-documents.json).
# 최상위 `empKey` 가 구형 라우터의 `forEmpKey` 로 간다. 먼저 `empKey` 만 묻고, 그 짧은 문서가
# 거절되면 화면이 보낸 문서를 그대로 보낸다(includeCXP·includeAttendeeTypes 는 끈다).
EMP_KEY = '''query GetExpenseProviderData {
  empKey
}'''

EXPENSE_PROVIDER_DATA = '''query GetExpenseProviderData($reportId: String!, $userId: String!, $contextRole: ContextRoleType!, $includeCXP: Boolean!, $includeAttendeeTypes: Boolean!) {
  empKey
  attendeeSettings {
    enableMyTeamFeature
    useAtnRequiredFieldCheck
    useSystemEmployeeAttendee
    showUserRating
    __typename
  }
  employee(userId: $userId, contextRole: $contextRole) {
    userId
    contextRole
    expenseReport(reportId: $reportId) {
      reportId
      rptKey
      reportDetails {
        id
        currencyCode
        policyId
        meta {
          isSubmitted
          __typename
        }
        expenseTypes {
          id
          name
          itemizationType
          text
          header
          parentName
          code
          visibilityCode
          itemizeStyle
          shouldAddUserAsDefaultAttendee
          allowEditAttendeeAmount
          allowEditAttendeeCount
          shouldDisplayAttendeeAmounts
          itemizationWizardId
          meta {
            isTravelAllowanceExpense
            canCombineExpense
            isItemizationAllowed
            isItemizationRequired
            hasItemizationWizard
            isJapanPublicTransportation
            __typename
          }
          __typename
        }
        __typename
      }
      legacyReportDetails {
        policyKey
        currencyKey
        employeeKey
        policyExpenseTypes {
          expenseTypesList {
            access
            allowEditAtnAmt
            allowEditAtnCount
            allowNoShows
            defaultAtnTypeKey
            displayAtnAmounts
            expCode
            expKey
            hasPostAmtCalc
            isCategoryHeader
            isMRU
            itcKey
            itemizationUnallowExpKeys
            itemizeFormKey
            itemizeStyle
            itemizeType
            name
            parentExpKey
            parentName
            unallowAtnTypeKeys
            vendorListKey
            visibilityCode
            __typename
          }
          __typename
        }
        __typename
      }
      __typename
    }
    __typename
  }
  cxpEnabledStatus @include(if: $includeCXP) {
    showCXPBanner
    isCXPEnabled
    app
    appCenterUrl
    __typename
  }
  attendeeTypes @include(if: $includeAttendeeTypes) {
    atnTypeKey
    atnTypeCode
    name
    isDeleted
    isPublic
    permitAdds
    allowEditAtnCount
    isTravelingEditable
    systemRecord
    __typename
  }
}'''


def legacy(page, action: str, method: str, data, *, nui: bool = True) -> dict:
    """구형 .NET 라우터를 부른다. 읽기 전용으로만 쓴다.

    `nui=False` 면 `x-nui` 헤더를 뺀다 - 화면이 `GetAttendeeTypes` 를 그렇게 부른다(2026-12-10 실측).
    """
    from urllib.parse import urlsplit
    host = urlsplit(page.url).netloc
    if not host.endswith('.concursolutions.com'):
        raise NotSent(f'예상 밖의 호스트입니다: {host}')
    headers = LEGACY_HEADERS if nui else {k: v for k, v in LEGACY_HEADERS.items() if k != 'x-nui'}
    try:
        res = page.context.request.post(
            f'https://{host}{LEGACY_PATH}',
            data={'action': action, 'method': method, 'data': data},
            headers=headers, timeout=30000)
    except Exception as exc:
        raise NotSent(f'{action}.{method} 호출 실패: {type(exc).__name__}') from exc
    if not res.ok:
        raise NotSent(f'{action}.{method} 이(가) HTTP {res.status} 를 받았습니다' + _why(res))
    try:
        return res.json() or {}
    except Exception as exc:
        raise NotSent(f'{action}.{method} 응답을 JSON으로 읽지 못했습니다') from exc


# 세션 주소 -> (세션, empKey). `_IDS` 와 같은 이유로 세션 객체도 함께 둔다.
_EMP_KEYS: dict[int, tuple[object, str]] = {}


def emp_key(page) -> str:
    """구형 라우터의 `forEmpKey` 로 넘길 값. GraphQL `GetExpenseProviderData` 의 최상위 `empKey`.

    userId 와 다른 값이다. 사람은 같은 세션에서 바뀌지 않으므로 세션마다 한 번만 묻는다.
    못 읽은 것은 기억하지 않는다 - 다음에 다시 묻는다. 실패는 NotSent 다.
    """
    ctx = getattr(page, 'context', None)
    if ctx is None:
        raise NotSent('empKey 를 물을 세션이 없습니다')
    cached = _EMP_KEYS.get(id(ctx))
    if cached is not None and cached[0] is ctx:
        return cached[1]
    try:
        found = call(ctx, 'GetExpenseProviderData', EMP_KEY, {}).get('empKey')
    except GraphQLError:
        found = None
    if not (isinstance(found, str) and found):
        report_id, user_id, role = ids(page)
        try:
            found = call(ctx, 'GetExpenseProviderData', EXPENSE_PROVIDER_DATA, {
                'reportId': report_id, 'userId': user_id, 'contextRole': role,
                'includeCXP': False, 'includeAttendeeTypes': False}).get('empKey')
        except GraphQLError as exc:
            raise NotSent(f'empKey 를 읽지 못했습니다: {exc}') from exc
        if not (isinstance(found, str) and found):
            raise NotSent('GetExpenseProviderData 응답에 empKey 가 없습니다')
    _EMP_KEYS[id(ctx)] = (ctx, found)
    return found


def attendee_type_keys(page, user_id: str) -> list[int]:
    """검색에 넘길 참석자 유형 키(`includeAtnTypeKeys`). `attendee_types` 의 키만 준다."""
    return [r['atnTypeKey'] for r in attendee_types(page, user_id)]


def attendee_types(page, user_id: str) -> list[dict]:
    """지워지지 않은 참석자 유형 레코드. 구형 라우터 `Attendee.GetAttendeeTypes`.

    화면이 부르는 대로 먼저 부른다(2026-12-10 실측): `forEmpKey` = `emp_key()`, `x-nui` 없이
    -> records 10건. empKey 를 못 읽거나 그 호출이 비면 전에 된 모양으로 물러선다.

    `forEmpKey` 가 GraphQL userId 와 같다는 추정(2026-11-05)은 틀렸다. 2026-12-10 조사
    (survey.bat, 스위치 헤더 있음) 실측:
      - `data={}`                  -> records 10건
      - `data={forEmpKey: null}`   -> records 10건
      - `data={forEmpKey: userId}` -> records null
    스위치 헤더(`camelcase`, `fixjson`)를 빼면 응답 키가 `Attendee_GetAttendeeTypes` 로 바뀌고
    records 가 null 이다. 그래서 된 순서대로 시도하고, 된 것을 로그에 남긴다.
    모두 비면 멈추고 부르는 쪽이 화면 경로로 간다 - 빈 목록으로 검색하지 않는다
    (그러면 후보가 안 나와 참석자를 못 찾는다).
    """
    tried = []
    page_way = 'forEmpKey=empKey'
    try:
        requests = [(page_way, {'forEmpKey': emp_key(page)})]
    except NotSent as exc:
        requests = []
        tried.append(f'{page_way}: {exc}')
    requests.extend(_ATTENDEE_TYPE_REQUESTS(user_id))
    for label, data in requests:
        try:
            if label == page_way:
                body = legacy(page, 'Attendee', 'GetAttendeeTypes', data, nui=False)
            else:                      # 전과 같은 호출 - 기본 헤더 그대로
                body = legacy(page, 'Attendee', 'GetAttendeeTypes', data)
        except NotSent as exc:
            tried.append(f'{label}: {exc}')
            continue
        records = ((body.get('attendee_GetAttendeeTypes') or {}).get('records')) or []
        kept = [r for r in records
                if isinstance(r, dict) and isinstance(r.get('atnTypeKey'), int)
                and str(r.get('isDeleted', 'N')).upper() != 'Y']
        if kept:
            _say_once('atn-source', f'  (참석자 유형 목록: {label} 로 {len(kept)}개를 받았습니다)')
            return kept
        tried.append(f'{label}: 0건')
    raise NotSent('참석자 유형 목록이 비어 있습니다 (' + ' / '.join(tried) + ')')


def _ATTENDEE_TYPE_REQUESTS(user_id: str):
    """시도할 요청 모양. 앞의 것이 되면 뒤는 묻지 않는다. 순서는 2026-12-10 실측에서 된 순서다."""
    yield 'forEmpKey 없이', {}
    yield 'forEmpKey=null', {'forEmpKey': None}
    yield 'forEmpKey=userId', {'forEmpKey': user_id}


def _local_part(text: str) -> str:
    head, _, _ = (text or '').partition('@')
    return head.strip().casefold()


def _int_keys(keys) -> list[int]:
    return [k for k in (keys or ()) if isinstance(k, int) and not isinstance(k, bool)]


def search_type_keys(page, user_id: str) -> list[int]:
    """검색에 넘길 유형 키. `ATTENDEE_TYPE_KEYS` 를 정해 뒀으면 그것, 아니면 `GetAttendeeTypes` 의 키."""
    return _int_keys(ATTENDEE_TYPE_KEYS) or attendee_type_keys(page, user_id)


def _off(value) -> bool:
    """레코드의 표시 값이 '아니오'인가. 구형 라우터는 'Y'/'N' 글자로도, 참/거짓으로도 준다."""
    return value is False or str(value).strip().upper() in ('N', 'FALSE', '0')


def staff_or_guest_keys(records: list[dict]) -> list[int]:
    """직원·사업상 손님으로 보이는 유형의 키. 전체 목록이 400 일 때 한 번 좁혀 보는 데만 쓴다.

    규칙: `atnTypeCode` 에 EMP(SYSEMP, EMPL, EMPLOYEE …) 나 GUEST(BUSGUEST …) 가 들어 있고,
    `isIncluded` 가 명시적으로 '아니오'가 아닌 것.
    `permitAdds`(새 참석자를 만들 수 있는가)와 `isPublic` 은 보지 않는다 - 이미 있는 사람을
    찾는 것과 무관하거나 뜻을 실측하지 못했다. 실제 레코드 값으로 확인한 규칙이 아니라 추정이다.
    좁힌 목록으로도 안 되면 멈추고 화면 경로로 간다.
    """
    keys = []
    for r in records:
        if not isinstance(r, dict) or not _int_keys([r.get('atnTypeKey')]):
            continue
        code = str(r.get('atnTypeCode') or '').upper()
        if ('EMP' in code or 'GUEST' in code) and not _off(r.get('isIncluded')):
            keys.append(r['atnTypeKey'])
    return keys


# 세션 주소 -> (세션, 400 이던 전체 키, 좁혀서 된 키). 사람마다 400 을 다시 받지 않으려고 둔다.
_NARROWED: dict[int, tuple[object, tuple, list]] = {}


def _search(ctx, query: str, keys: list[int], user_id: str) -> list[dict]:
    """화면이 보낸 변수 꼴 그대로(2026-12-10 실측). 읽기다."""
    data = call(ctx, 'GetAttendeesByPredictiveSearch', SEARCH_ATTENDEES, {
        'includeAttendeeDetails': False, 'userId': user_id, 'searchTerms': query,
        'includeInactiveEmp': False, 'includeAtnTypeKeys': list(keys), 'excludeKeys': [],
        'allowedAtnTypeKeys': list(keys)})
    found = (data.get('attendeesByPredictiveSearch') or {}).get('attendees')
    if not isinstance(found, list):
        raise GraphQLError('GetAttendeesByPredictiveSearch 응답에 attendees 목록이 없습니다')
    # 묶음(AttendeeGroup)은 atnKey 가 없다 - 사람만 남긴다
    return [a for a in found if isinstance(a, dict) and a.get('atnKey')]


def search_attendees(page, query: str, keys: list[int]) -> list[dict]:
    """참석자 후보를 찾는다. 읽기만 한다. 실패는 전부 NotSent 다 - 화면 경로가 이어받는다.

    유형 키는 `ATTENDEE_TYPE_KEYS` 를 정해 뒀으면 그것, 아니면 넘겨받은 `keys`
    (`attendee_type_keys` 의 전체 목록)다. `includeAtnTypeKeys` 와 `allowedAtnTypeKeys` 에 같은
    목록을 넣는다(화면도 두 자리에 같은 개수를 보냈다).

    전체 목록으로 **HTTP 400** 이면 `staff_or_guest_keys` 로 좁혀 한 번만 다시 묻는다. 화면은
    유형 10개 중 2개만 보냈고, 전체를 받아 주는지는 모른다. 손으로 정한 키가 400 이면 다시
    묻지 않는다 - 정한 사람이 고쳐야 한다.
    """
    _, user_id, _ = ids(page)
    ctx = page.context
    configured = _int_keys(ATTENDEE_TYPE_KEYS)
    keys = configured or _int_keys(keys)
    if not keys:
        raise NotSent('검색에 넘길 참석자 유형 키가 없습니다')
    known = _NARROWED.get(id(ctx))
    if not configured and known is not None and known[0] is ctx and known[1] == tuple(keys):
        try:                           # 이 세션에서 전체 목록이 이미 400 이었다 - 좁힌 것으로 바로 묻는다
            return _search(ctx, query, known[2], user_id)
        except GraphQLError as exc:
            raise NotSent(str(exc)) from exc
    try:
        return _search(ctx, query, keys, user_id)
    except GraphQLError as exc:
        if exc.status != 400 or configured:
            raise NotSent(str(exc)) from exc
        refused = exc
    narrowed = [k for k in staff_or_guest_keys(attendee_types(page, user_id)) if k in keys]
    if not narrowed or narrowed == keys:
        raise NotSent(f'{refused} (유형 키 {len(keys)}개를 더 좁히지 못했습니다)') from refused
    try:
        found = _search(ctx, query, narrowed, user_id)
    except GraphQLError as exc:
        raise NotSent(f'{exc} (유형 키 {len(keys)}개와 좁힌 {len(narrowed)}개 모두 안 됐습니다)') from exc
    _NARROWED[id(ctx)] = (ctx, tuple(keys), narrowed)
    _say_once('atn-narrowed', f'  (참석자 검색: 유형 키 {len(keys)}개는 HTTP 400, '
                              f'직원·손님 유형 {len(narrowed)}개로 됐습니다)')
    return found


def pick_attendee(query: str, found: list[dict]):
    """후보 중 **유일하게** 맞는 한 명. 아니면 None.

    메일 주소를 적었으면 `emailAddress` 로 정확히 맞춘다. 화면 이름을 토막 내서
    맞추던 것보다 확실하다 - 'kyungsik.oh' 가 'Oh Kyungsik' 과 안 맞던 문제가
    여기서는 생기지 않는다.

    화면 문서의 응답(2026-12-10)은 이름이 `preferredName` 에만 있거나 `firstName`/`lastName`
    에만 있을 수 있고 나머지는 null 이다. 있는 것만 본다. 메일이 맞는 사람이 여럿이거나
    이름이 맞는 사람이 여럿이면 고르지 않는다.
    """
    from .fix_expenses import name_matches

    def text(a, key):
        value = a.get(key)
        return value.strip() if isinstance(value, str) else ''
    found = [a for a in found if isinstance(a, dict)]
    want = _local_part(query)
    exact = [a for a in found if want and _local_part(text(a, 'emailAddress')) == want]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None  # 여럿이면 고르지 않는다

    def shown(a):
        full = ' '.join(x for x in (text(a, 'firstName'), text(a, 'lastName')) if x)
        return [x for x in (full, text(a, 'preferredName'), text(a, 'emailAddress')) if x]
    loose = [a for a in found if any(name_matches(query, x) for x in shown(a))]
    return loose[0] if len(loose) == 1 else None


ATTENDEE_HOLD = '참석자를 API로 저장했지만 결과가 계획과 같은지 확인하지 못했습니다 - Concur 에서 참석자를 직접 확인해 주세요'


class AttendeeMismatch(MaybeSent):
    """참석자를 보냈는데 다시 읽은 결과가 계획과 다르거나 확인되지 않았다. 다시 보내지도, 화면으로 또 하지도 않는다."""


# 저장 뒤 목록 API 의 참석자 수를 다시 읽는 간격(초). survey11 에서 0 -> 1 이 됐다(조사는 20초까지 2초 간격으로 봤다).
ATTENDEE_READBACK_WAITS = (0, 2, 2, 3, 3)
_pause = time.sleep


def attendee_amounts(amount: int, count: int) -> list[int]:
    """참석자별 금액. 경비 금액을 똑같이 나누고 원 단위 나머지는 앞사람부터 1원씩(합 = 경비 금액).

    화면이 어떤 규칙으로 정하는지는 아직 확인되지 않았다(survey11: 한 명일 때 정수 하나). 다음 조사의
    `save_amount_relation` 이 확인한다(api_survey_testdata).
    """
    from .sheet import nightly_split
    if count <= 0:
        raise NotSent('참석자가 없습니다')
    return nightly_split(amount, count)


def _attendee_record(a: dict, amount: int) -> dict:
    """검색 후보(CompactAttendee)에서 화면이 보내는 다섯 칸을 만든다. 하나라도 없으면 보내지 않는다(지어내지 않는다)."""
    key, code = a.get('atnKey'), a.get('atnTypeCode')
    version, count = a.get('versionNumber'), a.get('instanceCount')
    if not isinstance(key, str) or not key or not isinstance(code, str) or not code:
        raise NotSent('참석자 후보에 atnKey·atnTypeCode 가 없습니다')
    for name, value in (('versionNumber', version), ('instanceCount', count)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise NotSent(f'참석자 후보에 정수 {name} 가 없습니다')
    return {'atnKey': key, 'atnTypeCode': code, 'versionNumber': version,
            'instanceCount': count, 'transactionAmount': amount}


def _entry_now(page, expense_id: str, report_id: str, user_id: str, role: str) -> Entry:
    forget(report_id)
    found = [e for e in entries(page.context, report_id, user_id, role) if e.expense_id == expense_id]
    if len(found) != 1:
        raise GraphQLError(f'목록 API에서 경비 {expense_id[:8]} 를 하나로 찾지 못했습니다')
    return found[0]


def _attendee_count_after(page, expense_id: str, report_id: str, user_id: str, role: str, want: int):
    """저장 뒤 목록 API 의 참석자 수. `want` 가 되면 바로, 아니면 마지막에 읽은 값(못 읽었으면 None)."""
    count = None
    for wait in ATTENDEE_READBACK_WAITS:
        if wait:
            _pause(wait)
        try:
            count = _entry_now(page, expense_id, report_id, user_id, role).attendee_count
        except GraphQLError:
            count = None
        if count == want:
            break
    return count


def save_attendees(page, expense_id: str, chosen: list[dict]) -> Saved:
    """참석자를 화면과 같은 호출(`SaveExpenseAttendees`)로 저장한다.

    **`saveAttendeesLegacy` 는 목록을 통째로 교체한다.** 그래서 지금 참석자가 **0명이라고 읽혔을 때만**
    보낸다 - 그러면 보내는 목록이 곧 결과이고 지워질 사람이 없다. 이미 있는 참석자를 API 로 읽는
    `Attendee.GetAttendeesForProdCode` 는 자리 인자 23개 중 12번 자리(6글자)의 뜻을 아직 몰라서
    화면 없이는 부를 수 없다. 그래서 참석자가 이미 있으면 화면이 맞춘다(NotSent).

    - 보내기 전의 실패는 전부 NotSent 다(화면 경로가 이어받는다). 검증 거절로 보이는 응답도 다시 읽은
      참석자 수가 그대로 0 이면 NotSent 다.
    - 보낸 뒤의 실패는 MaybeSent, 다시 읽은 참석자 수가 보낸 인원과 다르면 AttendeeMismatch 다.
      둘 다 재시도도 화면 폴백도 하지 않는다.
    금액은 지금 경비 금액(원화)을 인원수로 똑같이 나눈다(`attendee_amounts`).
    """
    if not expense_id or not chosen:
        raise NotSent('저장할 참석자가 없습니다')
    keys = [a.get('atnKey') for a in chosen]
    if len(set(keys)) != len(keys):
        raise NotSent('같은 참석자가 두 번 들어 있습니다')
    try:
        report_id, user_id, role = ids(page)
        entry = _entry_now(page, expense_id, report_id, user_id, role)
    except NotSent:
        raise
    except GraphQLError as exc:
        raise NotSent(f'저장 전에 경비를 읽지 못했습니다: {exc}') from exc
    if entry.attendee_count is None:
        raise NotSent('지금 참석자 수를 읽지 못했습니다')
    if entry.attendee_count != 0:
        raise NotSent(f'이미 참석자 {entry.attendee_count}명이 있습니다 - 목록을 통째로 바꾸는 저장이라 화면에서 맞춥니다')
    if entry.amount is None or entry.foreign:
        raise NotSent('원화 금액을 확인하지 못한 경비라 참석자 금액을 나누지 않았습니다')
    amounts = attendee_amounts(entry.amount, len(chosen))
    attendees = [_attendee_record(a, amount) for a, amount in zip(chosen, amounts)]
    args = {'userId': user_id, 'contextRole': role,
            'params': {'reportId': report_id, 'entryId': expense_id, 'attendees': attendees}}
    try:
        data = _write(page.context, 'SaveExpenseAttendees', SAVE_ATTENDEES_DOCUMENT, args, verbatim=True, dry=False)
    except MaybeSent as exc:
        raise _judge_attendee_refusal(page, exc, expense_id, report_id, user_id, role) from exc
    forget(report_id)
    wrote(expense_id)
    saved = ((data.get('employee') or {}).get('saveAttendeesLegacy') if isinstance(data.get('employee'), dict)
             else None)
    status = saved.get('status') if isinstance(saved, dict) else None
    if not isinstance(status, str) or not status:
        raise AttendeeMismatch(f'{ATTENDEE_HOLD} (경비 {expense_id[:8]}: 저장 응답에 status 가 없습니다)')
    count = _attendee_count_after(page, expense_id, report_id, user_id, role, len(attendees))
    if count != len(attendees):
        shown = '읽지 못함' if count is None else f'{count}명'
        raise AttendeeMismatch(f'{ATTENDEE_HOLD} (경비 {expense_id[:8]}: 보낸 {len(attendees)}명 / '
                               f'다시 읽은 참석자 수 {shown}, 응답 status {status})')
    return Saved(expense_id, False, (), ())


def _judge_attendee_refusal(page, exc: MaybeSent, expense_id: str, report_id: str,
                            user_id: str, role: str) -> GraphQLError:
    """참석자 저장 실패를 NotSent(화면으로 가도 됨) 또는 MaybeSent(멈춤)로 가른다.

    검증 거절로 보여도 다시 읽은 참석자 수가 저장 전과 같은 0 일 때만 NotSent 다.
    """
    if not is_validation_refusal(exc):
        return exc
    try:
        count = _entry_now(page, expense_id, report_id, user_id, role).attendee_count
    except GraphQLError as again:
        return MaybeSent(f'{exc} (검증 거절로 보이지만 참석자 수를 다시 읽지 못했습니다: {again})')
    if count != 0:
        return MaybeSent(f'{exc} (검증 거절로 보이지만 참석자 수가 0 -> {count} 로 읽혔습니다)')
    return NotSent(f'참석자 저장 문서·변수를 Concur 가 실행 전에 거절했습니다 - 참석자 수 변화 없음 ({exc})')


# ---------------------------------------------------------------------------
# 자동차 마일리지 생성 (2026-12-10, survey9 실측 문서로 바꿈).
#
# **이건 '고치기' 가 아니라 '만들기' 다.** 틀리면 없던 재무 기록이 생기고 사람이
# 찾아 지워야 한다. 그래서 더 조인다 - 보낼 값 하나라도 폼에서 **유일하게** 정하지 못하면
# 아무것도 보내지 않고(NotSent) 화면 경로로 간다.
#
# 화면이 하는 방식 그대로다(survey9 `mileage.test`):
#   1. GetExpenseTypesForReport  -> 마일리지 경비유형 이름 -> id
#   2. GetNewExpenseEntry(그 id) -> 폼 칸(현재값·기본값·차량 선택지) + backendMileageConfigs(차량별 누적거리)
#                                   + reportDetails.policy(policyId·expenseListDetailFormId)
#   3. 폼의 값에 우리 값(차량·날짜·출발/도착지·거리·탑승자·설명·금액)만 덮는다
#   4. SaveNewExpenseEntry - 화면 문서 그대로, 변수 이름도 화면 그대로
#   5. 새 경비를 GetExistingExpenseEntry(숙박 확인과 같은 고정 문서)로 다시 읽어 계획과 맞는지 본다
#
# 문서 둘은 `concur_new_entry_document` / `concur_mileage_save_document` 에 해시로 고정해 둔다.
# 화면이 저장 뒤에 보내는 AddMultipleRecentLists·FindMatchingAvailableExpenses 는 보내지 않는다.
#
# 저장 문서에는 `@skip(if: $skip)` 가 없다. 그래서 이 쓰기만은 사전검증을 못 한다 - 보낸 뒤의 실패는
# 전부 MaybeSent 이고, 화면으로 다시 만들지 않는다.

from .concur_new_entry_document import DOCUMENT as NEW_ENTRY_DOCUMENT  # noqa: E402
from .concur_mileage_save_document import DOCUMENT as MILEAGE_SAVE_DOCUMENT  # noqa: E402

REPORT_POLICY = '''query GetReportIdAndKey($userId: String, $contextRole: ContextRoleType, $reportId: String) {
  employee(userId: $userId, contextRole: $contextRole) {
    expenseReport(reportId: $reportId) {
      reportId
      reportDetails { id policy { id } }
    }
  }
}'''

EXPENSE_TYPES = '''query GetExpenseTypesForReport($userId: ID!, $contextRole: ContextRoleType!, $policyId: ID!, $reportId: ID!, $reportOwnerUserId: ID!) {
  expenseTypesForReport(
    userId: $userId
    contextRole: $contextRole
    policyId: $policyId
    reportId: $reportId
    reportOwnerUserId: $reportOwnerUserId
  ) { id code name text }
}'''

# 화면 언어에 따라 유형 이름이 다르다(2026-12-10: API 의 이름은 'Personal Car Mileage', 한글 화면은
# '자동차 마일리지'). 정확히 맞는 것을 먼저 찾고, 서로 다른 유형이 걸리면 고르지 않는다.
MILEAGE_TYPE_NAMES = ('Personal Car Mileage', '자동차 마일리지', '개인 차량 마일리지')

# 새 폼의 칸 ID -> 저장 `fields` 의 입력 키. 이름이 다르다(survey9: 폼 `carKey`, 저장 `vehicleId`).
VEHICLE_FIELD = 'carKey'
LIST_DEFAULTS = {                  # 목록 칸: 폼 현재값(없으면 기본값)의 선택지 id 를 보낸다
    'ctryCode': 'countryCode',
    'foreignOrDomestic': 'taxRateLocation',
    'paymentType': 'paymentTypeId',
    'receiptType': 'receiptTypeId',
}
BOOLEAN_DEFAULTS = {               # 체크 칸: 폼 값이 참/거짓이면 그대로, 비어 있으면 거짓(체크 안 됨)
    'isPartOfTravelAllowance': 'isExpensePartOfTravelAllowance',
    'HIGHER_RATE': 'isMarkedAsHigherRate',
    'TRAILER': 'hasTrailerAttached',
    'CARAVAN': 'hasCaravanAttached',
    'PUBLIC_CHARGING': 'hasPublicCharging',
    'CANTEEN_OR_HEAVY_LOAD': 'hasMobileCanteenOrHeavyLoadAttached',
    'MACHINERY': 'hasMachinery',
    'DOG': 'hasDogIncluded',
    'FOREST_OR_CONSTRUCTION_SITE_ROAD': 'hasForestOrConstructionSiteRoadInRoute',
    'FOREST_ROAD': 'hasForestRoadInRoute',
}

# survey9 의 화면 저장 요청 `fields` 키 전부. 보낼 키가 이것과 하나라도 다르면 보내지 않는다.
MILEAGE_FIELD_KEYS = frozenset({
    'expenseTypeId', 'transactionDate', 'countryCode', 'startLocation', 'endLocation',
    'taxRateLocation', 'paymentTypeId', 'exchangeRate', 'isExpensePartOfTravelAllowance',
    'receiptTypeId', 'comment', 'custom13', 'custom14', 'isMarkedAsHigherRate', 'routeId',
    'vehicleId', 'odometerStart', 'odometerEnd', 'personalDistance', 'totalDistance',
    'passengerCount', 'hasTrailerAttached', 'hasCaravanAttached', 'hasPublicCharging',
    'hasMobileCanteenOrHeavyLoadAttached', 'hasMachinery', 'hasDogIncluded',
    'hasForestOrConstructionSiteRoadInRoute', 'hasForestRoadInRoute', 'transactionAmount',
    'receiptImageId',
})

HOLD_MESSAGE = 'API로 만든 마일리지 경비 값이 계획과 다릅니다 - 직접 확인해 주세요'


class MileageMismatch(MaybeSent):
    """만들었지만 다시 읽은 값이 계획과 다르거나 확인하지 못했다. 화면으로 또 만들지 않는다."""

    def __init__(self, message: str, expense_id: str):
        super().__init__(message)
        self.expense_id = expense_id


def mileage_form_variables(report_id: str, user_id: str, role: str, type_id: str) -> dict:
    """화면이 GetNewExpenseEntry 에 보낸 변수 이름 그대로(survey9)."""
    return {'reportId': report_id, 'userId': user_id, 'reportIdAsID': report_id,
            'userIdAsID': user_id, 'expenseTypeId': type_id, 'contextRole': role,
            'shouldFetchExpenseForm': True, 'showAttendeeField': False,
            'expenseTypeChangeContext': None}


def policy_id(page, report_id: str, user_id: str, role: str) -> str:
    data = call(page.context, 'GetReportIdAndKey', REPORT_POLICY,
                {'userId': user_id, 'contextRole': role, 'reportId': report_id})
    found = (((data.get('employee') or {}).get('expenseReport') or {})
             .get('reportDetails') or {}).get('policy') or {}
    if not found.get('id'):
        raise NotSent('리포트의 정책 ID를 받지 못했습니다')
    return found['id']


def _type_names(t) -> list[str]:
    return [str(t.get(k) or '').strip() for k in ('name', 'text', 'code')]


def expense_type_id(page, name, report_id: str, user_id: str, role: str) -> str:
    """경비유형 표시 이름(하나 또는 여럿) -> id. **유일하게 맞을 때만** 준다.

    이름을 여럿 주면 정확히 맞는 것을 모두 모은다. 서로 다른 유형이 걸리면 고르지 않는다.
    정확히 맞는 것이 없으면 이름마다 포함으로 넓히되, 역시 유일할 때만 받는다.
    """
    names = [name] if isinstance(name, str) else list(name)
    pid = policy_id(page, report_id, user_id, role)
    data = call(page.context, 'GetExpenseTypesForReport', EXPENSE_TYPES,
                {'userId': user_id, 'contextRole': role, 'policyId': pid,
                 'reportId': report_id, 'reportOwnerUserId': user_id})
    types = [t for t in (data.get('expenseTypesForReport') or []) if isinstance(t, dict) and t.get('id')]
    wants = [(n or '').strip().casefold() for n in names if (n or '').strip()]

    exact = {t['id']: t for t in types
             if any(w in {x.casefold() for x in _type_names(t)} for w in wants)}
    hit = list(exact.values())
    if not hit:
        # 화면에 보이는 이름과 저장소가 들고 있는 이름이 조금 다를 수 있다
        # (2026-11-06 실측: '자동차 마일리지' 가 40개 중 정확히 맞는 것이 없었다).
        for w in wants:
            loose = [t for t in types if any(w in x.casefold() for x in _type_names(t))]
            if loose:
                hit = loose
                break
    if len(hit) != 1:
        near = [x for t in (hit or types) for x in _type_names(t) if x][:8]
        raise NotSent(f'경비유형 {" / ".join(names)!r} 를 {len(types)}개 중 유일하게 고르지 못했습니다'
                      + (f' (후보: {", ".join(near)})' if near else ''))
    return hit[0]['id']


def new_expense_form(page, type_id: str, report_id: str, user_id: str, role: str) -> dict:
    """화면의 GetNewExpenseEntry 응답에서 쓰는 부분. 실패는 전부 NotSent 다 - 아직 안 보냈다."""
    try:
        data = call(page.context, 'GetNewExpenseEntry', NEW_ENTRY_DOCUMENT,
                    mileage_form_variables(report_id, user_id, role, type_id))
    except NotSent:
        raise
    except GraphQLError as exc:
        raise NotSent(f'새 경비 폼을 읽지 못했습니다: {exc}') from exc
    form = data.get('newExpenseForm')
    fields = ((form or {}).get('mainForm') or {}).get('fields') if isinstance(form, dict) else None
    if not isinstance(fields, list) or not fields:
        raise NotSent('새 경비 폼의 입력 칸을 받지 못했습니다')
    details = (((data.get('employee') or {}).get('expenseReport') or {}).get('reportDetails') or {})
    policy = details.get('policy') if isinstance(details.get('policy'), dict) else {}
    return {'fields': [f for f in fields if isinstance(f, dict)],
            'cars': form.get('backendMileageConfigs'),
            'policy': policy}


def _form_field(fields: list[dict], field_id: str):
    hit = [f for f in fields if f.get('id') == field_id]
    if len(hit) > 1:
        raise NotSent(f'폼에 {field_id} 칸이 둘 이상입니다')
    return hit[0] if hit else None


def _value(one) -> dict:
    value = (one or {}).get('value')
    return value if isinstance(value, dict) else {}


def _list_id(one):
    """목록 칸의 선택지 id. 현재값 -> 기본값(listItemId) 순서. 없으면 None."""
    listed = _value(one).get('listValue')
    if isinstance(listed, dict) and listed.get('id') not in (None, ''):
        return str(listed['id'])
    default = (one or {}).get('defaultValue')
    if isinstance(default, dict) and default.get('listItemId') not in (None, ''):
        return str(default['listItemId'])
    return None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bool_of(one, field_id: str) -> bool:
    if one is None:
        return False                    # 폼에 없는 체크 칸은 체크되지 않은 것이다(화면도 false 를 보냈다)
    got = _value(one).get('booleanValue')
    if got is None:
        default = (one.get('defaultValue') or {}).get('value') if isinstance(one.get('defaultValue'), dict) else None
        if default in (None, ''):
            return False
        text = str(default).strip().upper()
        if text in ('Y', 'TRUE', '1'):
            return True
        if text in ('N', 'FALSE', '0'):
            return False
        raise NotSent(f'{field_id} 칸의 기본값을 참/거짓으로 읽지 못했습니다: {default!r}')
    if not isinstance(got, bool):
        raise NotSent(f'{field_id} 칸의 값이 참/거짓이 아닙니다')
    return got


def _as_records(value):
    """구형 XML->JSON 은 하나면 dict, 여럿이면 list 로 준다. 둘 다 list 로."""
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return [value] if isinstance(value, dict) else []


def car_details(configs) -> list[dict]:
    """backendMileageConfigs.Car_GetCarConfigs.CarConfigs.CarConfig[].CarDetails.CarDetail[]."""
    if isinstance(configs, str):
        try:
            import json
            configs = json.loads(configs)
        except ValueError:
            return []
    found = []
    root = ((configs or {}).get('Car_GetCarConfigs') or {}) if isinstance(configs, dict) else {}
    for config in _as_records((root.get('CarConfigs') or {}).get('CarConfig') if isinstance(root.get('CarConfigs'), dict) else None):
        details = config.get('CarDetails')
        found.extend(_as_records(details.get('CarDetail') if isinstance(details, dict) else None))
    return [c for c in found if str(c.get('IsDeleted') or 'N').strip().upper() != 'Y']


class MileageRateMismatch(NotSent):
    """보내기 전에 막혔다 - Concur 의 차량 환급률이 계획과 다르다. 아무것도 만들지 않았다.

    다른 NotSent 와 달리 **화면 경로로 넘기면 안 된다**. 화면도 같은 차량을 고르고 Concur 는 그 차량의
    요율로 금액을 다시 계산하므로, 똑같이 틀린 경비가 생긴다(2026-12-10 실측: 계획 470원/km, Concur 280원/km).
    """


# CarDetail[].CarRateTypes 안의 요율 기록. 모양을 실측하지 못했다(survey 에 '(깊음)' 으로만 남았다).
# 그래서 **키 이름이 정확히 Rate** 인 숫자만 요율로 보고, 기간 칸이 있으면 거래 날짜로 거른다.
# 날짜·숫자를 하나라도 못 읽으면 '모름'(None) 이다 - 그때는 만든 뒤 다시 읽은 금액으로만 막는다.
RATE_KEYS = frozenset({'rate'})
RATE_START_KEYS = frozenset({'startdate', 'fromdate', 'effectivedate', 'begindate', 'effectivefromdate'})
RATE_END_KEYS = frozenset({'enddate', 'todate', 'expirationdate', 'effectivetodate'})


def _rate_key(record: dict):
    hit = [k for k in record if str(k).casefold() in RATE_KEYS
           and isinstance(record[k], (str, int, float)) and not isinstance(record[k], bool)]
    return hit[0] if len(hit) == 1 else None


def _rate_records(value, depth: int = 0):
    if depth > 12:
        raise ValueError('too deep')
    if isinstance(value, list):
        for item in value:
            yield from _rate_records(item, depth + 1)
    elif isinstance(value, dict):
        if _rate_key(value) is not None:
            yield value
        for inner in value.values():
            if isinstance(inner, (dict, list)):
                yield from _rate_records(inner, depth + 1)


def car_rates(car, day=None):
    """고른 차량(CarDetail)의 Concur 요율 후보(서로 다른 값, 오름차순). 읽을 수 없으면 None."""
    from decimal import Decimal, InvalidOperation
    types = car.get('CarRateTypes') if isinstance(car, dict) else None
    if isinstance(types, str):
        try:
            import json
            types = json.loads(types)
        except ValueError:
            return None
    if not isinstance(types, (dict, list)):
        return None
    found = set()
    try:
        records = list(_rate_records(types))
    except ValueError:
        return None
    for record in records:
        if str(record.get('IsDeleted') or 'N').strip().upper() == 'Y':
            continue
        start = end = None
        for key, value in record.items():
            name = str(key).casefold()
            if name not in RATE_START_KEYS and name not in RATE_END_KEYS:
                continue
            if value in (None, ''):
                continue
            when = _iso_day(value)
            if when is None:
                return None
            if name in RATE_START_KEYS:
                start = when
            else:
                end = when
        if day is not None and ((start and day < start) or (end and day > end)):
            continue
        try:
            rate = Decimal(str(record[_rate_key(record)]).strip())
        except (InvalidOperation, ValueError):
            return None
        if not rate.is_finite() or rate <= 0:
            return None
        found.add(rate)
    return sorted(found) or None


def _won(value) -> str:
    return format(value.normalize(), 'f')


def check_car_rate(car, day, planned) -> str:
    """계획 요율과 Concur 차량 요율을 보내기 **전에** 맞춰 본다.

    'match'(하나뿐이고 같다) / 'unknown'(읽지 못함) / 'ambiguous'(여럿인데 계획이 그 가운데 있다).
    계획이 후보 어디에도 없으면 MileageRateMismatch - 보내면 틀린 금액의 경비가 생긴다.
    """
    rates = car_rates(car, day)
    if rates is None:
        return 'unknown'
    if planned in rates:
        return 'match' if len(rates) == 1 else 'ambiguous'
    shown = '/'.join(_won(r) for r in rates)
    raise MileageRateMismatch(
        f'Concur 차량 환급률({shown}원/km)이 계획({_won(planned)}원/km)과 다릅니다 - '
        '차량 이름/종류(long/short)를 확인해 주세요. Concur 에는 아무것도 만들지 않았습니다')


def _whole(value, what: str) -> int:
    from decimal import Decimal, InvalidOperation
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise NotSent(f'{what} 를 숫자로 읽지 못했습니다: {value!r}') from None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise NotSent(f'{what} 가 0 이상의 정수가 아닙니다: {value!r} (API 는 정수만 받습니다)')
    return int(number)


def mileage_fields(form: dict, *, type_id: str, vehicle: str, when, origin: str, destination: str,
                   distance, passengers, description: str, rate) -> tuple[dict, dict]:
    """저장에 보낼 `fields` 와 다시 읽어 맞춰 볼 계획. 하나라도 못 정하면 NotSent.

    값의 출처(2026-12-10 survey9 의 화면 저장 요청과 같은 키·모양):
      - 우리 값: transactionDate(행의 날짜), startLocation/endLocation, totalDistance, passengerCount,
        comment, vehicleId(차량 이름이 `carKey` 선택지 하나와 맞을 때 그 id),
        transactionAmount(거리 x 행의 차량 요율, KRW 정수)
      - 폼 값: countryCode<-ctryCode, taxRateLocation<-foreignOrDomestic, paymentTypeId<-paymentType,
        receiptTypeId<-receiptType (선택지 id), exchangeRate<-exchangeRate{operation, value=1},
        custom13{value}<-custom13 선택지 id, custom14 는 폼이 비어 있을 때만 {null, null},
        통화<-transactionCurrencyName (KRW 여야 한다), 체크 칸들<-같은 뜻의 폼 체크 칸
      - 차량 설정: odometerStart<-고른 차량(CarKey == 선택지 id)의 DistanceToDate
      - 고정: personalDistance 0, odometerEnd/routeId/receiptImageId null (화면과 같다)
    """
    fields = form['fields']
    missing = []

    def need(field_id):
        one = _form_field(fields, field_id)
        if one is None:
            missing.append(field_id)
        return one

    # --- 차량 -----------------------------------------------------------
    car_field = need(VEHICLE_FIELD)
    if car_field is None:
        raise NotSent(f'폼에 {VEHICLE_FIELD} 칸이 없습니다')
    vehicle_option = list_choice(fields, VEHICLE_FIELD, vehicle)  # 보낼 때는 폼이 준 그대로
    vehicle_id = str(vehicle_option)
    cars = [c for c in car_details(form.get('cars')) if str(c.get('CarKey')) == vehicle_id]
    if len(cars) != 1:
        raise NotSent(f'차량 설정(backendMileageConfigs)에서 고른 차량을 하나로 찾지 못했습니다 ({len(cars)}개)')
    odometer = cars[0].get('DistanceToDate')
    if not _is_int(odometer):
        raise NotSent('고른 차량의 누적 거리(DistanceToDate)가 정수가 아닙니다')
    shown = _form_field(fields, 'distanceToDate')
    shown_value = _value(shown).get('integerValue')
    if _list_id(car_field) == vehicle_id and _is_int(shown_value) and shown_value != odometer:
        raise NotSent('폼의 누적 거리와 차량 설정의 누적 거리가 다릅니다')

    # --- 우리 값 ---------------------------------------------------------
    if passengers in (None, ''):
        raise NotSent('탑승자 수가 없습니다')
    if rate in (None, ''):
        raise NotSent('차량 요율이 없습니다')
    km = _whole(distance, '거리')
    if km <= 0:
        raise NotSent('거리가 0 입니다')
    people = _whole(passengers, '탑승자 수')
    from decimal import Decimal, InvalidOperation
    try:
        amount = Decimal(str(km)) * Decimal(str(rate).strip())
    except (InvalidOperation, ValueError):
        raise NotSent(f'차량 요율을 숫자로 읽지 못했습니다: {rate!r}') from None
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        raise NotSent(f'금액(거리 x 요율)이 양의 정수 원이 아닙니다: {amount}')
    if not (origin or '').strip() or not (destination or '').strip():
        raise NotSent('출발지·도착지가 없습니다')
    day = when.isoformat() if hasattr(when, 'isoformat') else str(when or '')
    if _iso_day(day) is None or len(day) != 10:
        raise NotSent(f'거래 날짜가 ISO 날짜가 아닙니다: {day!r}')
    # Concur 는 보낸 금액 대신 차량 요율로 다시 계산한다. 다르면 보내기 전에 멈춘다.
    check_car_rate(cars[0], _iso_day(day), Decimal(str(rate).strip()))

    # --- 폼 값 -----------------------------------------------------------
    ours = {}
    for field_id, key in LIST_DEFAULTS.items():
        got = _list_id(need(field_id))
        if got is None and field_id not in missing:
            missing.append(field_id)
        ours[key] = got
    country = _value(_form_field(fields, 'ctryCode')).get('listValue') or {}
    if country.get('code') not in (None, '') and str(country.get('code')) != ours.get('countryCode'):
        raise NotSent('국가 칸의 id 와 code 가 달라 어느 것을 보낼지 모릅니다')

    rate_field = need('exchangeRate')
    rate_value = _value(rate_field)
    operation, factor = rate_value.get('operation'), rate_value.get('value')
    if rate_field is not None and (not operation or factor is None):
        missing.append('exchangeRate')
    elif rate_field is not None and (isinstance(factor, bool) or not isinstance(factor, (int, float)) or factor != 1):
        raise NotSent(f'환율이 1 이 아닙니다: {factor!r} (원화 경비만 만듭니다)')

    currency = _list_id(need('transactionCurrencyName'))
    if currency is None and 'transactionCurrencyName' not in missing:
        missing.append('transactionCurrencyName')
    elif currency is not None and currency != 'KRW':
        raise NotSent(f'경비 통화가 KRW 가 아닙니다: {currency}')

    project = _list_id(need('custom13'))
    if project is None and 'custom13' not in missing:
        missing.append('custom13')
    other = _form_field(fields, 'custom14')
    if _list_id(other) is not None or any(
            v not in (None, '') for k, v in _value(other).items() if k not in ('__typename', 'isValid')):
        raise NotSent('custom14 칸에 값이 있습니다 - 화면이 보내는 모양을 아직 모릅니다')

    if missing:
        raise NotSent('새 경비 폼에서 값을 정하지 못했습니다: ' + ', '.join(missing[:8]))

    flags = {key: _bool_of(_form_field(fields, field_id), field_id)
             for field_id, key in BOOLEAN_DEFAULTS.items()}

    sent = {
        'expenseTypeId': type_id,
        'transactionDate': day,
        'countryCode': ours['countryCode'],
        'startLocation': origin,
        'endLocation': destination,
        'taxRateLocation': ours['taxRateLocation'],
        'paymentTypeId': ours['paymentTypeId'],
        'exchangeRate': {'operation': operation, 'value': factor},
        'isExpensePartOfTravelAllowance': flags['isExpensePartOfTravelAllowance'],
        'receiptTypeId': ours['receiptTypeId'],
        'comment': description or '',
        'custom13': {'value': project},
        'custom14': {'listItemId': None, 'value': None},
        'isMarkedAsHigherRate': flags['isMarkedAsHigherRate'],
        'routeId': None,
        'vehicleId': vehicle_option,
        'odometerStart': odometer,
        'odometerEnd': None,
        'personalDistance': 0,
        'totalDistance': km,
        'passengerCount': people,
        **{k: v for k, v in flags.items()
           if k not in ('isExpensePartOfTravelAllowance', 'isMarkedAsHigherRate')},
        'transactionAmount': {'value': int(amount), 'currencyCode': currency},
        'receiptImageId': None,
    }
    if set(sent) != MILEAGE_FIELD_KEYS:
        raise NotSent('보낼 입력 키가 화면 저장 요청과 다릅니다: '
                      + ', '.join(sorted(set(sent) ^ MILEAGE_FIELD_KEYS)))
    plan = {'date': day, 'origin': origin, 'destination': destination, 'vehicle': vehicle_id,
            'distance': km, 'passengers': people, 'amount': int(amount)}
    return sent, plan


def _readback(page, expense_id: str, report_id: str, user_id: str, role: str) -> dict:
    """만든 경비를 화면 문서로 다시 읽는다. 읽은 값만 담는다 - 못 읽은 것은 None."""
    from .concur_entry_document import DOCUMENT
    variables = dict(lodging_variables(expense_id, report_id, user_id, role), shouldFetchExpenseForm=True)
    data = call(page.context, 'GetExistingExpenseEntry', DOCUMENT, variables)
    form = data.get('existingExpenseForm') or {}
    if str(form.get('expenseId') or expense_id) != expense_id:
        raise GraphQLError('다시 읽은 경비 ID가 다릅니다')
    fields = [f for f in ((form.get('mainForm') or {}).get('fields') or []) if isinstance(f, dict)]
    by_id = {f.get('id'): f for f in fields}

    def get(field_id, key):
        return _value(by_id.get(field_id)).get(key)
    entry = ((data.get('employee') or {}).get('expenseReport') or {}).get('entry') or {}
    money = _value(by_id.get('transactionAmount')).get('amountValue') or entry.get('transactionAmount') or {}
    amount, _ = _as_amount(money)
    day = _iso_day(get('transactionDate', 'dateValue') or entry.get('transactionDate'))
    return {'date': day.isoformat() if day else None,
            'origin': get('fromLocation', 'stringValue'),
            'destination': get('toLocation', 'stringValue'),
            'vehicle': _list_id(by_id.get(VEHICLE_FIELD)),
            'distance': get('totalDistance', 'integerValue'),
            'passengers': get('passengerCount', 'integerValue'),
            'amount': amount}


def mileage_state(page, expense_id: str) -> dict:
    """이미 있는 마일리지 경비의 날짜·출발지·도착지·거리·금액(읽은 것만). 중복 생성 확인에 쓴다. 읽기만 한다."""
    report_id, user_id, role = ids(page)
    return _readback(page, expense_id, report_id, user_id, role)


def is_mileage(entry: Entry) -> bool:
    """목록의 경비가 자동차 마일리지인가(유형 코드 PCARMILE 또는 마일리지 유형 이름)."""
    return entry.expense_type_code == 'PCARMILE' or (entry.expense_type or '').strip() in MILEAGE_TYPE_NAMES


# 서버가 문서·변수를 실행 전에 거절했다는 표시(Apollo 계열). 이때는 mutation 이 실행되지 않는다.
VALIDATION_CODES = frozenset({'GRAPHQL_VALIDATION_FAILED', 'GRAPHQL_PARSE_FAILED', 'BAD_USER_INPUT'})
VALIDATION_MESSAGES = ('got invalid value', 'Syntax Error', 'Cannot query field', 'Unknown argument',
                       'Unknown type', 'was not provided', 'is never used', 'is not defined by operation')


def _validation_error(error) -> bool:
    if not isinstance(error, dict):
        return False
    code = str(((error.get('extensions') or {}) if isinstance(error.get('extensions'), dict) else {})
               .get('code') or '')
    if code in VALIDATION_CODES:
        return True
    message = str(error.get('message') or '')
    return any(m in message for m in VALIDATION_MESSAGES)


def is_validation_refusal(exc: MaybeSent) -> bool:
    """저장 호출의 실패가 '실행 전 검증 거절' 인가. **확실할 때만** True.

    - HTTP 400 이고 본문에 createExpense id 가 없다 (본문을 못 읽어도 400 이면 실행 전 거절이다)
    - 또는 errors 가 있고, data(또는 data.createExpense)가 비었고, 오류가 **전부** 검증·파싱 오류다
    타임아웃·네트워크·5xx·id 가 온 응답·애매한 오류는 False(MaybeSent 그대로)다.
    """
    body = exc.body if isinstance(exc.body, dict) else {}
    data = body.get('data')
    made = data.get('createExpense') if isinstance(data, dict) else None
    if isinstance(made, dict) and made.get('id'):
        return False
    status = exc.status
    if status == 400:
        return True
    if status is None or not (200 <= status < 300):
        return False
    errors = body.get('errors')
    return isinstance(errors, list) and bool(errors) and all(_validation_error(e) for e in errors)


def _entry_ids(page, report_id: str, user_id: str, role: str) -> frozenset:
    return frozenset(e.expense_id for e in entries(page.context, report_id, user_id, role))


def _judge_refusal(page, exc: MaybeSent, before: frozenset, report_id: str,
                   user_id: str, role: str) -> GraphQLError:
    """저장 실패를 NotSent(화면으로 가도 됨) 또는 MaybeSent(멈춤)로 가른다.

    검증 거절로 보여도 경비 목록을 다시 읽어 저장 전과 **똑같을 때만** NotSent 다.
    """
    if not is_validation_refusal(exc):
        return exc
    try:
        forget(report_id)
        after = _entry_ids(page, report_id, user_id, role)
    except GraphQLError as again:
        return MaybeSent(f'{exc} (검증 거절로 보이지만 경비 목록을 다시 읽지 못했습니다: {again})')
    if after != before:
        return MaybeSent(f'{exc} (검증 거절로 보이지만 경비 목록이 {len(before)}건 -> {len(after)}건으로 바뀌었습니다)')
    return NotSent(f'저장 문서·변수를 Concur 가 실행 전에 거절했습니다 - 경비 목록 변화 없음 ({exc})')


LABELS = {'date': '날짜', 'origin': '출발지', 'destination': '도착지', 'vehicle': '차량',
          'distance': '거리', 'passengers': '탑승자 수', 'amount': '금액'}


def create_mileage(page, type_name, vehicle: str, when, origin: str,
                   destination: str, distance, passengers=None,
                   description: str = '', rate=None) -> Saved:
    """마일리지 경비를 화면과 같은 호출로 만든다.

    - 보내기 전의 실패는 전부 NotSent 다(아무것도 안 만들었다 -> 화면 경로가 이어받는다).
    - 보낸 뒤의 실패는 MaybeSent, 만들었는데 다시 읽은 값이 계획과 다르면 MileageMismatch 다.
      둘 다 화면으로 또 만들면 경비가 둘이 된다.
    금액은 거리 x 행의 차량 요율(`mileage.RATES`)이다. 다시 읽은 금액이 다르면 멈춘다 - Concur 가 다른
    요율을 적용했다는 뜻이다.
    """
    try:
        report_id, user_id, role = ids(page)
        type_id = expense_type_id(page, type_name, report_id, user_id, role)
        form = new_expense_form(page, type_id, report_id, user_id, role)
        fields, plan = mileage_fields(
            form, type_id=type_id, vehicle=vehicle, when=when, origin=origin,
            destination=destination, distance=distance, passengers=passengers,
            description=description, rate=rate)
        pid = form['policy'].get('id')
        if not pid:
            raise NotSent('새 경비 폼에 정책 ID가 없습니다')
        args = {'attendees': None, 'contextRole': role,
                'expenseListDetailFormId': form['policy'].get('expenseListDetailFormId'),
                'expenseTypeId': type_id, 'fields': fields, 'policyId': pid,
                'reportId': report_id, 'shouldIncludeRpeKey': False, 'showAttendeeField': False,
                'taxFields': None, 'userId': user_id}
    except NotSent:
        raise
    except Exception as exc:
        # 아직 아무것도 보내지 않았다. 무엇이 터졌든 화면 경로로 넘어가도 안전하다.
        raise NotSent(f'마일리지 값을 준비하지 못했습니다: {type(exc).__name__}: {exc}') from exc

    try:
        before = _entry_ids(page, report_id, user_id, role)
    except GraphQLError as exc:
        # 보낸 뒤 '검증 거절' 을 확인할 기준이 없으면 그 판정을 못 한다. 아직 안 보냈으니 화면으로 간다.
        raise NotSent(f'저장 전에 경비 목록을 읽지 못했습니다: {exc}') from exc
    try:
        data = _write(page.context, 'SaveNewExpenseEntry', MILEAGE_SAVE_DOCUMENT, args, verbatim=True, dry=False)
    except MaybeSent as exc:
        raise _judge_refusal(page, exc, before, report_id, user_id, role) from exc
    try:
        made = data.get('createExpense')
        expense_id = str(made.get('id') or '') if isinstance(made, dict) else ''
    except Exception as exc:
        raise MaybeSent(f'생성 응답을 읽지 못했습니다: {exc}') from exc
    if not expense_id:
        raise MaybeSent('생성 응답에 createExpense.id 가 없습니다')
    forget(report_id)
    wrote(expense_id)

    try:
        result = _exceptions(made.get('entryExceptions'))
        result.expense_id = expense_id
        found = _readback(page, expense_id, report_id, user_id, role)
    except Exception as exc:
        raise MileageMismatch(f'{HOLD_MESSAGE} (경비 {expense_id}: 다시 읽지 못했습니다 - {exc})',
                              expense_id) from exc
    wrong = [f'{LABELS[k]} 계획 {plan[k]!r} / Concur {found.get(k)!r}'
             for k in plan if found.get(k) != plan[k]]
    if wrong:
        raise MileageMismatch(f'{HOLD_MESSAGE} (경비 {expense_id}: ' + '; '.join(wrong) + ')', expense_id)
    return result


# ---------------------------------------------------------------------------
# 숙박 상세 (2026-11-05). 날짜·숙박위치·Booking channel.
#
# 숙박위치(`custom10`)와 Booking channel(`custom16`)은 둘 다 목록 칸이고, 선택지가
# 폼 안에 `options {id, code, value}` 로 들어 있다. 차량 때와 같다 - 목록을 따로
# 받아올 필요가 없다.
#
# 날짜는 `hotelCheckinDate`/`hotelCheckoutDate` 로 ISO 문자열이다. 화면의 날짜 범위
# 입력칸(과 "날짜 범위 닫기" 로 죽던 길)이 통째로 사라진다.

EXISTING_FORM = '''query GetExistingExpenseEntry($expenseIdAsID: ID!, $reportIdAsID: ID!, $userIdAsID: ID!, $contextRole: ContextRoleType!, $showAttendeeField: Boolean! = false) {
  existingExpenseForm(
    dataContext: {expenseId: $expenseIdAsID, reportId: $reportIdAsID}
    userContext: {userId: $userIdAsID, contextType: $contextRole}
  ) {
    expenseId
    mainForm(showAttendeeField: $showAttendeeField) {
      fields {
        id
        label
        control
        dataType
        isRequired
        requiredForSave
        options { id code value }
        value {
          ... on ListValue { listValue: value { code id value } }
          ... on ListItemValue { code id listItemValue: value }
          ... on DateValue { dateValue: value }
          ... on StringValue { stringValue: value }
        }
      }
    }
  }
}'''


# 참석자를 넣을 수 있는 유형인가는 **폼에 `attendees` 칸이 있는가**로 가른다(2026-12-10 네 번째 실측).
# Business Meals (Staff Only) 폼에는 {id: attendees, label: Attendees, TEXT_AREA, 필수} 가 있고,
# Individual Meals·Parking·Public Transport·Hotel·Personal Car Mileage 폼에는 없다.
# `mainForm.attendeesLinkAccessMode` 는 쓰지 않는다 - 참석자가 2명 든 경비에서도 "HIDDEN" 이었다.
ATTENDEES_FIELD = 'attendees'


def has_attendee_field(fields) -> bool:
    return any(isinstance(f, dict) and f.get('id') == ATTENDEES_FIELD for f in (fields or []))


def existing_form_fields(page, expense_id: str) -> list[dict]:
    report_id, user_id, role = ids(page)
    data = call(page.context, 'GetExistingExpenseEntry', EXISTING_FORM,
                {'expenseIdAsID': expense_id, 'reportIdAsID': report_id,
                 'userIdAsID': user_id, 'contextRole': role})
    form = ((data.get('existingExpenseForm') or {}).get('mainForm') or {})
    fields = form.get('fields')
    if not isinstance(fields, list) or not fields:
        raise NotSent('경비 상세 폼의 입력 칸을 받지 못했습니다')
    return fields


def list_choice(fields: list[dict], field_id: str, label: str) -> str:
    """목록 칸에서 표시 이름으로 고른다. 유일할 때만. 없으면 멈춘다."""
    one = next((f for f in fields if f.get('id') == field_id), None)
    if one is None:
        raise NotSent(f'폼에 {field_id} 칸이 없습니다')
    want = (label or '').strip().casefold()
    hit = [o for o in (one.get('options') or [])
           if want in {str(o.get(k) or '').strip().casefold() for k in ('value', 'code')}]
    if len(hit) != 1:
        count = len(one.get('options') or [])
        raise NotSent(f"{one.get('label') or field_id} 에서 {label!r} 를 "
                      f'{count}개 중 유일하게 고르지 못했습니다')
    return hit[0]['id']


LOCATION_ALIASES = {'국내': 'Domestic', '해외': 'International',
                    'domestic': '국내', 'international': '해외'}


def lodging_fields(page, expense_id: str, checkin, checkout,
                   location: str = '', channel: str = '') -> dict:
    """숙박 상세에 넣을 `fields`. 하나라도 못 고르면 멈춘다 - 반만 넣지 않는다."""
    wanted = {}
    if checkin and checkout:
        wanted['hotelCheckinDate'] = checkin.isoformat()
        wanted['hotelCheckoutDate'] = checkout.isoformat()
    if location or channel:
        fields = existing_form_fields(page, expense_id)
        # 목록 칸은 {listItemId, value} 로 받는다(실측). 둘 다 선택지의 id 다.
        for field_id, label in (('custom10', location), ('custom16', channel)):
            if not label:
                continue
            try:
                chosen = list_choice(fields, field_id, label)
            except NotSent:
                # 영어 화면에서는 숙박 위치 선택지가 Domestic/International 로 온다(2026-12-10 실측).
                # 설정의 기본 목록은 국내/해외라서 이름이 안 맞았다. 같은 뜻의 이름으로 한 번 더 찾는다.
                other = LOCATION_ALIASES.get(label.strip().casefold()) if field_id == 'custom10' else None
                if not other:
                    raise
                chosen = list_choice(fields, field_id, other)
            wanted[field_id] = {'listItemId': chosen, 'value': chosen}
    if not wanted:
        raise NotSent('숙박 상세에 넣을 값이 없습니다')
    return wanted


# ---------------------------------------------------------------------------
# 숙박 결과 읽기 (2026-12-10 다섯 번째 실측). 명세 자식 행과 입실·퇴실일.
#
# 목록 질의는 명세 자식 행을 주지 않는다(`children 0`). 화면은 `GetExistingExpenseEntry` 의
# `entry.itemizations[]` 와 `entry.travel` 로 읽는다. 우리가 줄여 만든 선택은 전부 HTTP 400
# 이었고 **화면의 문서를 변수와 함께 그대로 다시 보낸 것만 됐다** - 그래서 문서는 그대로 쓴다
# (`concur_entry_document.DOCUMENT`). 변수 12개도 화면이 보낸 이름 그대로다.
# `shouldFetchExpenseForm` 은 문서가 `Boolean!` 로 선언하고 `@include` 에만 쓰므로 False 로
# 보내 폼을 덜 받는다(폼은 `existing_form_fields` 가 따로 읽는다).

def lodging_variables(expense_id: str, report_id: str, user_id: str, role: str) -> dict:
    return {'expenseId': expense_id, 'reportId': report_id, 'userId': user_id, 'contextRole': role,
            'expenseIdAsID': expense_id, 'reportIdAsID': report_id, 'userIdAsID': user_id,
            'shouldFetchExpenseForm': False, 'shouldFetchReportExceptions': False,
            'expenseTypeChangeContext': None, 'isBondUser': False, 'showAttendeeField': False}


def _iso_day(value) -> date | None:
    """'2026-11-12' 또는 '2026-11-12T00:00:00...' 의 날짜. 다른 꼴이면 None - 추측하지 않는다."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def lodging_state(page, expense_id: str) -> dict | None:
    """저장된 숙박의 `{checkin, checkout, items: [{amount, date, type_code}]}`. **못 읽으면 None.**

    None 은 '명세가 없다' 가 아니라 '모른다' 다. 명세가 없으면 `items` 가 빈 목록이다.
    읽지 못한 낱값(KRW 가 아닌 금액, ISO 가 아닌 날짜, 숙박이 아니라 travel 이 없음)은 그 자리만
    None 으로 둔다 - 부르는 쪽이 '확인 못 함' 으로 다룬다. 읽기만 한다.
    """
    from .concur_entry_document import DOCUMENT
    if not expense_id:
        return None
    try:
        report_id, user_id, role = ids(page)
        data = call(page.context, 'GetExistingExpenseEntry', DOCUMENT,
                    lodging_variables(expense_id, report_id, user_id, role))
    except GraphQLError as exc:
        _say_once('lodging-state', f'  (숙박 명세를 API로 읽지 못했습니다: {exc})')
        return None
    report = (data.get('employee') or {}).get('expenseReport')
    entry = report.get('entry') if isinstance(report, dict) else None
    if not isinstance(entry, dict) or report.get('reportId') != report_id:
        return None  # 다른 리포트의 답이면 쓰지 않는다 (entry.id 가 expenseId 와 같은지는 실측이 없어 안 본다)
    raw = entry.get('itemizations')
    if raw is None:
        raw = []     # 명세가 없는 경비
    if not isinstance(raw, list) or any(not isinstance(one, dict) for one in raw):
        return None
    travel = entry.get('travel') if isinstance(entry.get('travel'), dict) else {}
    return {'checkin': _iso_day(travel.get('hotelCheckinDate')),
            'checkout': _iso_day(travel.get('hotelCheckoutDate')),
            'items': [{'amount': _as_amount(one.get('transactionAmount'))[0],
                       'date': _iso_day(one.get('transactionDate')),
                       'type_code': str((one.get('expenseType') or {}).get('code') or '')}
                      for one in raw]}
