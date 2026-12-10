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
- 결과 확인도 API다. 참석자는 목록 API의 참석자 수가 이번에 API로 저장한 인원과 같은지,
  숙박은 상세 질의(gq.lodging_state)로 명세 자식 행의 수 = 박 수, 금액 = 1박 분할,
  입실·퇴실일 = 계획인지 본다. 못 읽으면 맞다고 하지 않고 목록의 '명세 있음' 과 화면으로 본다.
  이미 있는 명세가 계획과 다르면 반영 전에 보류한다(있는 명세는 고쳐 쓰지 않는다).
  숙박비는 유형·코멘트 → 날짜·위치·채널 → 명세를 모두 API로 저장한다.
- 화면은 API가 보내기 전에 거부할 때의 예비 경로로만 남는다.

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


def planned_attendees(plan) -> int:
    """작업지가 정한 참석자 인원(같은 이름은 한 번)."""
    from . import fix_expenses as fx
    return len(dict.fromkeys(fx.parse_attendees(plan.attendee)))


class ApiDetailDriver(DetailDriver):
    """DetailDriver 와 같은 약속(inspect·receipt_row·receipt_present·attach·apply_edit·
    verify_edit)을 API로 지킨다. 이 경로에서 실패하면 부모(화면) 방법으로 넘어간다."""

    def __init__(self, page, report_url, folder):
        super().__init__(page, report_url, folder)
        self._attached: dict[str, str] = {}   # 경비 ID -> 이번 실행에서 붙인 이미지 ID
        self._attendees: dict[str, int] = {}  # 경비 ID -> 이번 실행에서 API로 저장한 참석자 수
        self._screen_attendees: set[str] = set()  # 참석자를 화면 경로로 넣은 경비
        self._uncertain_attendees: set[str] = set()  # 이번 실행에서 보냈는데 결과를 모르는 경비 - 인원으로 완료 처리하지 않는다
        self.saved_attendees = None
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
        self._last_entry = matches[0]  # 바로 뒤의 판단(참석자 수 등)이 같은 읽기를 쓴다 - 다시 묻지 않는다
        return matches[0]

    def _fresh_entry(self, expense_id: str) -> gq.Entry:
        """방금(_same_expense 에서) 읽은 이 경비의 목록 값. 없으면 새로 읽는다."""
        last = getattr(self, '_last_entry', None)
        if last is not None and last.expense_id == expense_id:
            return last
        return self._entry(expense_id)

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
        if entry.foreign and getattr(self, '_told_foreign', None) != row.expense_id:
            self._told_foreign = row.expense_id
            print(f'   ├ 해외 결제 · {entry.foreign} → 원화 {entry.amount:,}원(Concur 환산 금액)으로 전표와 맞춥니다')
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

    def _no_attendee_field(self, expense_id: str) -> bool:
        """이 경비의 폼을 **읽었고** 거기에 참석자 칸(`attendees`)이 없다. 못 읽으면 False - 막지 않는다.

        2026-12-10 실측: 참석자를 넣을 수 있는 유형(Business Meals)의 폼에는 `attendees` 칸이 있고,
        없는 유형(Individual Meals·Parking·Hotel …)에는 없다. 넣을 자리가 없으면 쓰기 전에 보류한다.
        유형을 함께 바꾸는 계획은 보지 않는다 - 바꾼 뒤의 폼은 아직 읽을 수 없다.
        (전에는 attendeesLinkAccessMode == HIDDEN 으로 막았는데, 그 값은 참석자가 든 경비에서도
        HIDDEN 이라 Business Meals 의 참석자 입력을 막았다. 그 판단은 버렸다.)
        """
        try:
            fields = gq.existing_form_fields(self.page, expense_id)
        except Exception:
            return False
        if not isinstance(fields, list) or not fields:
            return False
        return not gq.has_attendee_field(fields)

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
        if plan.attendee and not plan.type_code and self._no_attendee_field(plan.row.expense_id):
            raise ar.AttachError('이 경비 유형은 참석자 입력란이 없습니다')
        if plan.lodging:
            return self._apply_lodging(plan)
        if plan.attendee:
            kept = self._keep_existing_attendees(plan)
            if kept is not None:
                return kept
        # 유형·목적·코멘트·참석자는 API. 보내기 전에 막히면 Driver 가 화면으로 넘긴다.
        self.saved_attendees = None
        try:
            done = Driver.apply_edit(self, plan)
        except gq.MaybeSent:
            if plan.attendee:
                # 보냈는지·맞게 됐는지 모른다. 이번 실행의 확인은 '아직 안 됨' 으로 두어 확인 필요로 남긴다.
                self._attendees.pop(plan.row.expense_id, None)
                self._screen_attendees.discard(plan.row.expense_id)
                self._uncertain_attendees.add(plan.row.expense_id)
            raise
        if plan.attendee:
            if self.saved_attendees is None:
                self._screen_attendees.add(plan.row.expense_id)  # 화면으로 넣었다 → 확인도 화면
            else:
                self._attendees[plan.row.expense_id] = self.saved_attendees
                self._screen_attendees.discard(plan.row.expense_id)
        return done

    def _keep_existing_attendees(self, plan):
        """이미 참석자가 있는 경비. 참석자는 다시 저장하지 않는다. 처리했으면 알림 문구, 아니면 None.

        `saveAttendeesLegacy` 는 명단을 통째로 바꾸고, 지금 명단의 이름은 API 로 읽을 수 없다
        (`Attendee.GetAttendeesForProdCode` 는 화면 없이 못 부른다). 그래서 전에는 참석자가 1명이라도
        있으면 화면으로 넘어가 경비마다 상세·참석자 창을 열었다(2026-12-10 재실행: 14건 × 36초,
        저장 뒤 화면 확인은 '유형 확인' 을 못 눌러 전부 보류).

        - 지금 인원 = 작업지 인원: 참석자는 그대로 둔다(이름은 대조하지 못했다). 유형·목적·코멘트만
          API 로 맞춘다. 결과 확인은 그 인원으로 한다.
        - 지금 인원 ≠ 작업지 인원(0명 아님): 화면에서 지우고 넣지 않는다. 유형·목적·코멘트만 맞추고
          참석자는 사람이 보도록 보류한다.
        - 0명이거나 못 읽었으면 None - 지금처럼 API 로 저장한다(0명일 때만 보낸다).
        """
        eid = plan.row.expense_id
        count = self._fresh_entry(eid).attendee_count
        if not count:
            return None
        wanted = planned_attendees(plan)
        rest = replace(plan, attendee='')
        done = ''
        if Driver._fields_only(rest):
            try:
                same = self._form_checks(rest)
            except gq.GraphQLError:
                same = None
            if not (same and all(value is True for value in same)):  # 이미 같은 값은 다시 보내지 않는다
                done = Driver.apply_edit(self, rest)
        if count == wanted:
            self._attendees[eid] = count
            self._screen_attendees.discard(eid)
            return ', '.join(x for x in (done, f'참석자 {count}명 유지') if x)
        raise ar.AttachError(
            f'이미 참석자 {count}명이 있고 작업지는 {wanted}명입니다 - 참석자 명단은 통째로 바뀌는 저장이라 '
            '자동으로 맞추지 않았습니다. Concur에서 참석자를 직접 확인해 주세요'
            + (f' (나머지는 반영: {done})' if done else ''))

    def _apply_lodging(self, plan):
        """숙박비를 API로: ① 유형·코멘트 ② 날짜·숙박위치·채널 ③ 항목별 명세(없을 때만).

        ①을 먼저 저장해야 상세 폼에 숙박 칸(custom10·custom16)이 생겨 이름으로 고를 수 있다.
        아무것도 보내기 전에 막히면 기존 경로로 넘어간다. 보낸 뒤에 막히면 넘어가지 않는다 -
        같은 값을 두 길로 보내지 않는다.
        """
        from .sheet import nightly_split
        eid, lodging = plan.row.expense_id, plan.lodging
        self._hold_other_itemization(plan)
        done, sent = [], False
        try:
            first = {}
            if plan.type_code:
                first['expenseTypeId'] = plan.type_code
            if plan.comment:
                first['comment'] = plan.comment
            if first:
                gq.save_fields(self.page, eid, first)
                sent = True
                done.append(f'유형->{plan.type_label}' if plan.type_code else '코멘트')
                if plan.type_code and plan.comment:
                    done.append('코멘트')
            if (lodging.checkin and lodging.checkout) or lodging.location or lodging.channel:
                gq.save_fields(self.page, eid, gq.lodging_fields(
                    self.page, eid, lodging.checkin, lodging.checkout, lodging.location, lodging.channel))
                sent = True
                if lodging.nights:
                    done.append(f'숙박 {lodging.checkin:%m/%d}~{lodging.checkout:%m/%d} ({lodging.nights}박)')
                done += [n for n, v in (('숙박 위치', lodging.location), ('Booking channel', lodging.channel)) if v]
            if lodging.nights:
                gq.forget(self._report_id())
                state = gq.itemized(self.page, eid)
                if state is None:
                    raise ar.AttachError('항목별 명세가 이미 있는지 확인하지 못해 만들지 않았습니다.')
                if state is False:
                    amounts = nightly_split(plan.row.amount or 0, lodging.nights)
                    gq.itemize(self.page, eid, amounts)
                    sent = True
                    done.append(f'항목별 명세 {len(amounts)}건')
                else:
                    done.append('기존 항목별 명세 유지')
        except gq.NotSent as why:
            if sent:
                raise ar.AttachError(f'숙박 정보 일부만 저장했습니다 ({", ".join(done)}). 나머지: {why}') from None
            self._fallback(why)
            return super().apply_edit(plan)
        print('        → API 저장 · ' + ', '.join(done))
        return ', '.join(done)

    # --- 결과 확인 --------------------------------------------------------------
    def _form_checks(self, plan) -> list[bool | None] | None:
        """API로 읽은 상세 폼과 계획을 비교. 칸을 못 찾으면 None(→ 화면으로 확인)."""
        fields = {f.get('id'): f for f in gq.existing_form_fields(self.page, plan.row.expense_id)
                  if isinstance(f, dict)}

        def field(*ids):
            return next((fields[i] for i in ids if i in fields), None)
        checks = []
        if plan.type_code:
            # 유형부터 본다. 아직 안 바뀌었으면 그 유형의 칸(숙박 날짜 등)은 폼에 없을 수 있다.
            one = field(*FORM_IDS['type'])
            if one is None:
                return None
            if plan.type_code not in _form_value(one)[1]:
                return [False]
            checks.append(True)
        texts = [('purpose', plan.purpose), ('comment', plan.comment)]
        if plan.lodging is not None or plan.is_lodging:
            texts = [('comment', plan.comment)]  # 숙박비 상세에는 비즈니스 목적 칸이 없다
        for kind, expected in texts:
            if expected:
                one = field(*FORM_IDS[kind])
                if one is None:
                    return None
                checks.append(same_text(_form_value(one)[0], expected))
        lodging = plan.lodging
        if lodging is not None:
            if lodging.nights:
                for field_id, day in (('hotelCheckinDate', lodging.checkin), ('hotelCheckoutDate', lodging.checkout)):
                    one = field(field_id)
                    if one is None:
                        return None
                    checks.append(_form_value(one)[0][:10] == day.isoformat())
            for field_id, label in (('custom10', lodging.location), ('custom16', lodging.channel)):
                if label:
                    one = field(field_id)
                    if one is None:
                        return None
                    shown, codes = _form_value(one)
                    want = label.strip().casefold()
                    checks.append(want in {c.strip().casefold() for c in codes | {shown}})
        return checks

    @staticmethod
    def _lodging_match(plan, state: dict) -> bool | None:
        """읽은 숙박 상태(gq.lodging_state)가 계획과 같은가. 다르면 False, 금액을 못 읽었으면 None.

        자식 행 수 = 박 수, 금액 = 1박 분할. 금액은 순서 없이 비교한다 - 1원 나머지를 어느 날에
        얹는지는 Concur 가 돌려주는 순서에 달렸고, 볼 것은 '합이 맞는 그 분할인가' 다.
        입실·퇴실일은 읽혔을 때만 대조한다(못 읽은 날짜는 상세 폼 대조가 이미 맡았다).
        """
        from .sheet import nightly_split
        lodging = plan.lodging
        items = state['items']
        if len(items) != lodging.nights:
            return False
        for got, want in ((state['checkin'], lodging.checkin), (state['checkout'], lodging.checkout)):
            if got is not None and got != want:
                return False
        amounts = [one['amount'] for one in items]
        if plan.row.amount is None or any(a is None for a in amounts):
            return None
        return sorted(amounts) == sorted(nightly_split(plan.row.amount, lodging.nights))

    def _hold_other_itemization(self, plan) -> None:
        """이미 있는 명세가 계획과 다르면 아무것도 보내기 전에 보류한다.

        있는 명세는 유지하고 새로 만들지 않으므로(중복이 된다), 그대로 두면 '반영 → 확인 실패' 가
        매번 되풀이된다. 사람이 볼 일이다. 못 읽었거나 명세가 없으면 막지 않는다.
        """
        from .sheet import nightly_split
        lodging = plan.lodging
        if not lodging.nights or plan.row.amount is None:
            return
        state = gq.lodging_state(self.page, plan.row.expense_id)
        if state is None or not state['items']:
            return
        amounts = [one['amount'] for one in state['items']]
        wanted = nightly_split(plan.row.amount, lodging.nights)
        if len(amounts) == len(wanted) and (any(a is None for a in amounts) or sorted(amounts) == sorted(wanted)):
            return
        rate = '·'.join(f'{n:,}원' for n in dict.fromkeys(wanted))
        raise ar.AttachError(f'기존 명세({len(amounts)}건)가 계획(1박 {rate} × {lodging.nights}박)과 다릅니다'
                             ' - 직접 확인해 주세요')

    def verify_edit(self, plan):
        self._read_only_on = None
        eid = plan.row.expense_id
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
            return False  # 아직 반영 전이다
        if plan.lodging is not None and plan.lodging.nights:
            # 명세 자식 행의 수·금액과 날짜를 상세 질의로 읽어 대조한다(2026-12-10).
            # 목록의 hasItemizations 는 '있다' 만 알려 줘서 박 수·분할이 틀려도 통과했다.
            state = gq.lodging_state(self.page, eid)
            match = None if state is None else self._lodging_match(plan, state)
            if match is False:
                return False
            if match is None:
                # 못 읽었다. 맞다고 하지 않는다 - 전처럼 목록의 hasItemizations 와 화면으로 본다.
                # (None 을 그대로 돌려주면 반영 전 확인에서 이 경비가 반영되지 않고 멈춘다.)
                try:
                    if self._entry(eid).has_itemizations is False:
                        return False  # 명세가 없다 → 아직 반영 전
                except gq.GraphQLError as why:
                    self._fallback(why)
                    return super().verify_edit(plan)
                self._fallback('숙박 명세의 수·금액을 API로 읽지 못했습니다')
                return super().verify_edit(plan)
            checks.append(True)
        if plan.attendee:
            if eid in self._screen_attendees:
                # 화면으로 넣은 참석자만 화면(참석자 창)으로 확인한다. 유형·목적·코멘트는 위에서 API로
                # 이미 대조했다 - 화면에서 다시 유형 콤보를 열지 않는다(2026-12-10: '유형 확인' 대상 없음).
                checks.append(self._screen_attendee_check(plan))
            else:
                count = self._fresh_entry(eid).attendee_count
                saved = self._attendees.get(eid)
                if saved is not None:
                    checks.append(None if count is None else count == saved)
                elif eid in self._uncertain_attendees:
                    return False  # 이번 실행에서 보낸 결과를 모른다 - 인원이 맞아 보여도 확인 필요로 남긴다
                elif not count:
                    # 0명이거나 못 읽었다. '아직 안 됨' 으로 두고 저장하게 한다(0명일 때만 API가 보낸다).
                    return False
                else:
                    # 이전 실행에서 저장된 참석자. 이름은 API로 읽을 수 없어 인원으로 본다 -
                    # 재실행에서 경비를 화면으로 열지 않고 '이미 반영됨' 을 판단한다(2026-12-10).
                    checks.append(count == planned_attendees(plan))
        if any(value is False for value in checks):
            return False
        return None if any(value is None for value in checks) else True
