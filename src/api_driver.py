"""C단계 한 건씩 처리를 API(Concur GraphQL) 우선으로 한다. 화면은 API가 안 될 때만 쓴다.

화면을 경비마다 6~7번 새로 여는 것이 느렸고, 저장할 때 뜨는 '업데이트하시겠습니까?' 같은
창이 예상과 다르면 오류가 됐다. API로 쓰면 창이 없고, Concur의 안내·오류는 문구가 아니라
구조화된 응답으로 온다. 로그인과 리포트 선택은 지금처럼 브라우저에서 사람이 한다 - 그 세션의
쿠키로 호출한다(concur_graphql 참고).

지키는 것(DetailDriver 와 같다):
- 쓰기 직전에 이 경비의 날짜·금액·가맹점이 처음 읽은 것과 같은지 다시 본다.
- 보내기 전에 막힌 것(NotSent)만 화면으로 넘어간다. 보낸 뒤 결과를 모르면(MaybeSent)
  다시 보내지도, 화면으로 또 하지도 않는다 - 이중 저장이 된다.
- 첨부는 '방금 올린 이미지 ID가 그 경비에 붙었나' 로 확인한다.
- 결과 확인에서 API로 읽을 수 없는 것(참석자 명단, 숙박 명세 금액)은 화면으로 확인한다.

끄려면 AUTO_CONCUR_NO_GRAPHQL=1 (다른 GraphQL 보완과 같은 스위치) - 그러면 DetailDriver.
"""
from __future__ import annotations

import time
from dataclasses import replace

from . import attach_receipts as ar
from . import concur_graphql as gq
from .concur_detail import DetailDriver, same_identity
from .concur_driver import Driver
from .concur_values import same_text

# 상세 폼에서 결과를 대조할 칸. 저장에 쓰는 필드 이름과 같다(실측 문서 2026-11-05).
FORM_IDS = {'purpose': ('businessPurpose',), 'comment': ('comment',),
            'type': ('expenseType', 'expenseTypeId')}


def _form_value(field: dict) -> tuple[str, set[str]]:
    """(보이는 글자, 비교에 쓸 코드·ID·글자 모음). 모양을 모르면 빈 값."""
    value = field.get('value') or {}
    if not isinstance(value, dict):
        return '', set()
    if 'stringValue' in value:
        text = str(value.get('stringValue') or '')
        return text, {text}
    if 'dateValue' in value:
        text = str(value.get('dateValue') or '')
        return text, {text}
    item = value.get('listValue') if isinstance(value.get('listValue'), dict) else value
    codes = {str(item.get(k)) for k in ('code', 'id', 'value', 'listItemValue') if item.get(k)}
    text = str(item.get('value') or item.get('listItemValue') or item.get('code') or '')
    return text, codes


class ApiDetailDriver(DetailDriver):
    """DetailDriver 와 같은 약속(inspect·receipt_row·receipt_present·attach·apply_edit·
    verify_edit)을 API로 지킨다. 이 경로에서 실패하면 부모(화면) 방법으로 넘어간다."""

    def __init__(self, page, report_url, folder):
        super().__init__(page, report_url, folder)
        self._attached: dict[str, str] = {}   # 경비 ID -> 이번 실행에서 붙인 이미지 ID
        self.fallbacks = 0                    # 화면으로 넘어간 횟수 (로그용)

    # --- 읽기 -----------------------------------------------------------------
    def _report_id(self) -> str:
        report_id = gq._report_id_of(self.page)
        if not report_id:
            raise gq.NotSent('리포트 ID를 알 수 없습니다')
        return report_id

    def _entry(self, expense_id: str) -> gq.Entry:
        """이 경비의 지금 값. 캐시를 버리고 새로 읽는다(쓰기 전후 판단에 쓰므로)."""
        report_id = self._report_id()
        gq.forget(report_id)
        report_id_, user_id, role = gq.ids(self.page)
        found = gq.entries(self.page.context, report_id_, user_id, role)
        matches = [e for e in found if e.expense_id == expense_id]
        if len(matches) != 1:
            raise gq.NotSent(f'목록 API에서 경비 {expense_id[:8]} 를 하나로 찾지 못했습니다')
        return matches[0]

    def _fallback(self, why) -> None:
        self.fallbacks += 1
        print(f'        → 화면으로 확인합니다 (API: {why})')

    def inspect(self, row, reuse=False):
        try:
            entry = self._entry(row.expense_id)
        except gq.GraphQLError as why:
            self._fallback(why)
            return super().inspect(row, reuse)
        if entry.amount is None or entry.when is None:
            # KRW가 아니거나(해외 결제) 값이 비었다. 화면도 같은 이유로 못 읽는다 - 추측하지 않는다.
            raise ar.AttachError('상세 금액 또는 통화 미확인 (API: ' + (entry.note or '값 없음') + ')')
        return replace(row, when=entry.when, amount=entry.amount,
                       vendor=entry.vendor or row.vendor, expense_type=entry.expense_type or row.expense_type,
                       raw_date=entry.raw_date, raw_amount=entry.raw_amount, read_problem='')

    def receipt_row(self, row, tries=30):
        try:
            entry = self._entry(row.expense_id)
        except gq.GraphQLError as why:
            self._fallback(why)
            return super().receipt_row(row, tries)
        if entry.has_receipt is None:
            raise ar.AttachError('해당 경비의 현재 영수증 상태를 확인하지 못했습니다.')
        found = replace(row, has_receipt=entry.has_receipt, receipt_file='')
        self._receipt_seen = (row.expense_id, entry.has_receipt, time.monotonic())
        return found

    def receipt_present(self, row, slip, again=False):
        if self._fresh_receipt(row) is False:
            return False  # 몇 초 전에 이 경비의 '영수증 없음' 을 읽었다
        try:
            entry = self._entry(row.expense_id)
        except gq.GraphQLError as why:
            self._fallback(why)
            return super().receipt_present(row, slip, again)
        if entry.has_receipt is not True:
            return entry.has_receipt
        mine = self._attached.get(row.expense_id)
        # 우리가 붙인 그 이미지면 완료. 다른 영수증이면 유지하되 '이번 파일' 완료로 세지 않는다.
        return True if mine and entry.receipt_image_id == mine else None

    # --- 쓰기 -----------------------------------------------------------------
    def _same_expense(self, row) -> None:
        """쓰기 직전 동일성 확인. 다르면 아무것도 보내지 않는다."""
        current = self.inspect(row)
        if not same_identity(row, current):
            raise ar.AttachError('상세 날짜·금액·가맹점이 변경되어 이 경비를 보류합니다.')

    def attach(self, slip, row):
        self.guard()
        if self._fresh_receipt(row) is not False:
            found = self.receipt_row(row)
            if found.has_receipt is not False:
                raise ar.AttachError('영수증이 이미 있거나 상태가 불명확해 추가 업로드하지 않았습니다.')
        self._wrote()
        try:
            self._same_expense(row)
            image_id = gq.attach_receipt(self.page, row.expense_id, slip.path)
        except gq.NotSent as why:
            self._fallback(why)
            return super().attach(slip, row)
        self._attached[row.expense_id] = image_id
        print('        → API 첨부')

    def apply_edit(self, plan):
        reason = plan.hold_reason()
        if reason:
            raise ar.AttachError(reason)
        self._wrote()
        try:
            self._same_expense(plan.row)
        except gq.NotSent as why:
            self._fallback(why)
            return super().apply_edit(plan)
        # 유형·목적·코멘트·참석자는 API, 숙박은 기존 경로(숙박 API + 필요한 곳만 화면).
        return Driver.apply_edit(self, plan)

    # --- 결과 확인 --------------------------------------------------------------
    def _form_checks(self, plan) -> list[bool | None] | None:
        """API로 읽은 상세 폼과 계획을 비교. 칸을 못 찾으면 None(→ 화면으로 확인)."""
        fields = {f.get('id'): f for f in gq.existing_form_fields(self.page, plan.row.expense_id)
                  if isinstance(f, dict)}

        def field(kind):
            return next((fields[i] for i in FORM_IDS[kind] if i in fields), None)
        checks = []
        for kind, expected in (('purpose', plan.purpose), ('comment', plan.comment)):
            if expected:
                one = field(kind)
                if one is None:
                    return None
                checks.append(same_text(_form_value(one)[0], expected))
        if plan.type_code:
            one = field('type')
            if one is None:
                return None
            checks.append(plan.type_code in _form_value(one)[1])
        return checks

    def verify_edit(self, plan):
        self._read_only_on = None
        try:
            self._same_expense(plan.row)
            checks = self._form_checks(plan)
        except gq.GraphQLError as why:
            self._fallback(why)
            return super().verify_edit(plan)
        if checks is None:
            self._fallback('상세 폼에서 대조할 칸을 찾지 못했습니다')
            return super().verify_edit(plan)
        if any(value is False for value in checks):
            return False  # 아직 반영 전이다. 참석자·명세를 더 볼 필요가 없다
        if plan.attendee or plan.lodging:
            # 참석자 명단·숙박 명세 금액은 읽는 API가 아직 없다. 그 부분만 화면으로 본다.
            return super().verify_edit(plan)
        return None if any(value is None for value in checks) else True
