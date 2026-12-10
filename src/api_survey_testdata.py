"""Concur API 조사용 시험 자료. **이 파일은 Concur 에 쓴다** - 물어서 START 를 받았을 때만.

조사(`api_survey`)는 읽기만 한다. 그런데 열어 둔 리포트에 필요한 자료가 없으면 확인할 수 없는
것이 둘 있다(2026-12-10 실측: 18건 모두 참석자 0명, 통화는 KRW 뿐).

  1. 참석자가 들어간 경비가 없다 -> 이미 들어간 참석자를 API 로 읽는 방법을 볼 수 없다.
     식음료 경비 한 건의 참석자 창에서 기본 참석자 첫 항목을 검색해 **유일하게 맞을 때만**
     추가·저장한다(화면 조작, 예전 화면 경로의 셀렉터). 그 뒤 창을 다시 열어 읽기 호출을 기록한다.
     조사와 같은 엄격한 확인을 쓴다: 확인된 참석자 창 안에서만 치고 고르고, 저장 버튼도 그 창
     안의 것만 누른다. 경비 상세 폼의 값이 하나라도 바뀌었으면 저장하지 않고 나온다
     (2026-12-10 실사고: 참석자 창이 안 열린 화면에서 Expense Type 칸에 이름을 쳤다).
  2. 해외 결제가 없다 -> postedAmount 가 원화 정수로 오는지 볼 수 없다.
     100 THB 경비 한 건을 새로 만든다(마일리지 생성과 같은 길: 경비유형 -> 새 경비 폼 기본값 ->
     @skip 사전검증 -> 저장). 코멘트에 '시험용 - 삭제하세요' 를 적는다.

지키는 것:
  - 쓰기 전에 무엇을 만들지 그대로 보여 주고 `console.confirm_action` 으로 묻는다. 기본은 안 함.
  - 리포트가 제출·승인된 것으로 보이면 묻지도 않고 그만둔다. 상태를 읽지 못하면 그렇다고 적는다.
  - 자동으로 지우지 않는다. 무엇을 되돌려야 하는지 콘솔에 날짜·금액으로 알려 준다.
  - 결과 파일에는 값을 남기지 않는다. 예외는 시험 표식 둘뿐이다: 시험 금액(100 THB)과 코멘트 문구.
"""
from __future__ import annotations

import re
from datetime import date

from . import api_survey as s
from . import attach_receipts as ar
from . import concur_graphql as gq
from . import console
from . import fix_expenses as fe

MARK = 'Auto-Concur 시험용 - 삭제하세요'
TEST_VENDOR = 'Auto-Concur test'
TEST_AMOUNT, TEST_CURRENCY = 100, 'THB'
ACTION = '시험 자료 만들기'

# 시험 경비에 쓸 유형. 참석자·명세가 붙지 않는 단순한 것부터.
TYPE_HINTS = (r'parking|주차', r'public transport|대중교통', r'taxi|택시', r'toll|통행료')

# 금액 환산 칸은 Concur 가 계산하게 둔다. 폼의 기본값(0원)을 보내면 그 값이 박힐 수 있다.
# expenseType 은 기존 경비 폼의 칸 ID 다 - 만들 때의 키는 expenseTypeId 다.
NEVER_SEND = {'postedAmount', 'approvedAmount', 'claimedAmount', 'expenseType'}

STATUS_FIELDS = ('isSubmitted', 'approvalStatusCode', 'approvalStatus', 'approvalStatusName', 'submitDate')
STATUS = '''query SurveyReportStatus($userId: String, $contextRole: ContextRoleType, $reportId: String) {
  employee(userId: $userId, contextRole: $contextRole) {
    expenseReport(reportId: $reportId) { reportId reportDetails { id %s } }
  }
}'''

MODAL_GONE_JS = "() => {" + s.PANEL_FN + " return !panel(); }"

# 검색 결과는 창 밖(body 끝)에 그려질 수 있다. 그래도 경비 상세 폼 쪽의 목록은 받지 않는다:
# 확인된 창 안에 있거나, 초점 입력창이 aria 로 가리키는 목록이거나, 폼을 품은 조상이 없어야 한다.
SAFE_OPTION_FN = s.PANEL_FN + fe.REAL_ATTENDEE_FN + fe.MATCH_NAME_FN + """
  const safe = (o) => {
    const p = panel(), a = document.activeElement;
    if (!p || !a || !p.contains(a)) return false;
    if (p.contains(o)) return true;
    const box = o.closest('[role="listbox"]');
    const ids = ((a.getAttribute('aria-controls') || '') + ' ' + (a.getAttribute('aria-owns') || '')).split(/\\s+/);
    if (box && box.id && ids.includes(box.id)) return true;
    for (let n = o.parentElement; n && n !== document.body; n = n.parentElement) {
      if (isForm(n)) return false;
    }
    return true;
  };
  const options = (q) => [...document.querySelectorAll('li[role="option"]')]
    .filter(o => visible(o) && isRealAttendee(o) && looksLike(q, o.innerText) && safe(o));
"""
COUNT_OPTIONS_JS = "(q) => {" + SAFE_OPTION_FN + " return options(q).length; }"
SELECT_OPTION_JS = "(q) => {" + SAFE_OPTION_FN + " const o = options(q)[0]; return o ? mark(o) : null; }"

# 저장 버튼은 확인된 참석자 창 안의 것만. 같은 훅이 창 밖에 있어도 누르지 않는다.
SAVE_IN_PANEL = '[data-auto-attendee-panel="1"] ' + fe.ATTENDEE_SAVE
SAVE_READY_JS = "(sel) => {" + s.PANEL_FN + """
  const p = panel(), b = document.querySelector(sel);
  return !!p && !!b && p.contains(b) && visible(b) && !b.disabled;
}"""
ROWS_IN_PANEL_JS = "(q) => {" + s.PANEL_FN + fe.MATCH_NAME_FN + """
  const p = panel();
  if (!p) return null;
  const names = [...p.querySelectorAll('[role="row"][data-testid="data-row"]')]
    .map(r => { const n = r.querySelector('[data-nuiexp="name"]'); return n ? (n.innerText || '').trim() : ''; })
    .filter(Boolean);
  return {rows: names.length, matching: names.filter(n => looksLike(q, n)).length};
}"""


def _say(text: str) -> None:
    print('    ' + text)


def _money(entry: dict) -> str:
    """콘솔에만 쓴다(사람이 그 경비를 찾아 되돌리게). 결과 파일에는 넣지 않는다."""
    money = entry.get('transactionAmount') or {}
    value = money.get('value')
    shown = f'{value:,}' if isinstance(value, (int, float)) else str(value)
    return f"{str(entry.get('transactionDate') or '')[:10]} · {shown} {money.get('currencyCode') or ''}".strip()


# --- 리포트 상태 -----------------------------------------------------------------
def report_status(survey) -> dict:
    """제출됐는지 읽어 본다(읽기 질의). 필드 이름은 추정이라 하나씩 시험하고, 안 되면 '모름'이다."""
    v = survey.vars
    args = {'userId': v['userId'], 'contextRole': v['contextRole'], 'reportId': v['reportId']}
    fields, verdicts = {}, []
    for name in STATUS_FIELDS:
        try:
            data = gq.call(survey.page.context, 'SurveyReportStatus', STATUS % name, args)
        except gq.GraphQLError as exc:
            fields[name] = 'error: ' + s._clean_error(exc)
            continue
        details = (((data.get('employee') or {}).get('expenseReport') or {}).get('reportDetails')) or {}
        value = details.get(name)
        fields[name] = s.shape(value)
        verdicts.append(_submitted(name, value))
    known = [x for x in verdicts if x is not None]
    state = 'submitted' if any(known) else 'unsubmitted' if known else 'unknown'
    return {'state': state, 'fields': fields}


def _submitted(name: str, value):
    """True 제출됨 / False 미제출 / None 알 수 없음."""
    if name == 'isSubmitted':
        return value if isinstance(value, bool) else None
    if name == 'submitDate':
        return bool(value) if value is None or isinstance(value, str) else None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().casefold()
    if text == 'a_notf' or 'not submitted' in text or '미제출' in text or '제출되지' in text:
        return False
    return True if text.startswith('a_') else None


# --- 무엇이 필요한가 -------------------------------------------------------------
def _tops(entries: list[dict]) -> list[dict]:
    return [e for e in entries if not e.get('parentExpenseId')]


def plan_attendee(survey) -> dict:
    tops = _tops(survey.entries)
    if any(s.has_attendees(e) for e in tops):
        return {'needed': False, 'reason': '참석자가 들어간 경비가 이미 있습니다'}
    expense = next((e for e in tops if s.is_meal(e)), None)
    if expense is None:
        return {'needed': True, 'ready': False, 'reason': '식음료(meal) 유형 경비가 없습니다'}
    who = fe.parse_attendees(str(survey.cfg.get('attendee_default') or ''))
    if not who:
        return {'needed': True, 'ready': False, 'reason': '설정에 기본 참석자가 없습니다'}
    return {'needed': True, 'ready': True, 'expense': expense, 'term': who[0]}


def plan_foreign(survey) -> dict:
    tops = _tops(survey.entries)
    if any((e.get('transactionAmount') or {}).get('currencyCode') not in (None, 'KRW') for e in tops):
        return {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'}
    v = survey.vars
    try:
        pid = gq.policy_id(survey.page, v['reportId'], v['userId'], v['contextRole'])
        data = gq.call(survey.page.context, 'GetExpenseTypesForReport', gq.EXPENSE_TYPES,
                       {'userId': v['userId'], 'contextRole': v['contextRole'], 'policyId': pid,
                        'reportId': v['reportId'], 'reportOwnerUserId': v['userId']})
        kind = pick_type(data.get('expenseTypesForReport') or [])
        if kind is None:
            return {'needed': True, 'ready': False, 'reason': '시험용으로 쓸 경비유형(주차·교통)을 찾지 못했습니다'}
        form = gq.new_form_fields(survey.page, kind['id'], v['reportId'], v['userId'], v['contextRole'])
        fields = build_fields(kind['id'], form, date.today())
    except gq.GraphQLError as exc:
        return {'needed': True, 'ready': False, 'reason': s._clean_error(exc)}
    return {'needed': True, 'ready': True, 'kind': kind, 'fields': fields}


def pick_type(types: list) -> dict | None:
    rows = [t for t in types if isinstance(t, dict) and t.get('id')]

    def shown(t):
        return ' '.join(str(t.get(k) or '') for k in ('name', 'text', 'code'))
    for hint in TYPE_HINTS:
        hit = next((t for t in rows if re.search(hint, shown(t), re.I)
                    and not s.is_meal({'expenseType': t})), None)
        if hit is not None:
            return hit
    return None


def build_fields(type_id: str, form: list[dict], today: date) -> dict:
    """새 경비에 보낼 칸. 폼이 '저장에 필요하다'고 한 칸을 하나라도 못 채우면 보내지 않는다."""
    by_id = {f.get('id'): f for f in form if isinstance(f, dict) and f.get('id')}
    ours = {'expenseTypeId': type_id, 'transactionDate': today.isoformat(),
            'transactionAmount': {'value': TEST_AMOUNT, 'currencyCode': TEST_CURRENCY}}
    note = next((k for k in ('comment', 'businessPurpose') if k in by_id), None)
    if note is None:
        raise gq.NotSent('새 경비 폼에 시험 표식을 적을 칸(comment)이 없습니다')
    ours[note] = MARK
    if 'vendorName' in by_id and not by_id['vendorName'].get('options'):
        ours['vendorName'] = TEST_VENDOR
    missing = []
    for key, one in by_id.items():
        if key in ours or key in NEVER_SEND or not one.get('requiredForSave'):
            continue
        got = gq._field_value(one)
        if got is None:
            missing.append(f"{key}({one.get('label') or ''})")
        else:
            ours[key] = got
    if missing:
        raise gq.NotSent('새 경비 폼의 필수 칸을 채우지 못했습니다: ' + ', '.join(missing[:6]))
    return ours


# --- 묻기 -----------------------------------------------------------------------
def confirmation_text(attendee: dict, foreign: dict, status: dict) -> str:
    lines = ['', '[시험 자료] 이 리포트에는 조사에 필요한 자료가 없습니다. START 를 치면 아래를 Concur 에 실제로 씁니다.']
    if foreign.get('ready'):
        kind = foreign['kind']
        lines.append(f"  · 새 경비 한 건: {kind.get('name') or kind.get('text')} 유형, {TEST_AMOUNT} {TEST_CURRENCY}, "
                     f"오늘 날짜, 코멘트 '{MARK}'")
    if attendee.get('ready'):
        lines.append(f"  · 참석자 한 명 추가: 식음료 경비({_money(attendee['expense'])})의 참석자 창에서 "
                     f"'{attendee['term']}' 을(를) 검색해 유일하게 맞으면 추가하고 저장")
    for label, case in (('참석자', attendee), ('해외 경비', foreign)):
        if case.get('needed') and not case.get('ready'):
            lines.append(f"  · ({label} 시험은 건너뜁니다: {case.get('reason')})")
    lines.append('  리포트 상태: ' + ('제출 전으로 읽혔습니다.' if status['state'] == 'unsubmitted'
                                 else '확인하지 못했습니다 - 제출하지 않은 리포트에서만 실행하세요.'))
    lines.append('  자동으로 지우지 않습니다. 끝나면 시험 경비를 지우고 추가된 참석자를 직접 빼 주세요.')
    return '\n'.join(lines)


# --- 쓰기 -----------------------------------------------------------------------
def create_foreign(survey, plan: dict) -> dict:
    """THB 경비 한 건을 만들고, 목록 API 가 그 금액들을 어떻게 주는지 읽는다."""
    v, kind, fields = survey.vars, plan['kind'], plan['fields']
    out = {'type': f"{kind.get('code')} · {kind.get('name')}", 'amount': f'{TEST_AMOUNT} {TEST_CURRENCY}',
           'comment': MARK, 'sent_field_ids': sorted(fields), 'created': False}
    args = {'reportId': v['reportId'], 'userId': v['userId'], 'contextRole': v['contextRole'], 'fields': fields}
    try:
        gq._write(survey.page.context, 'SaveNewExpenseEntry', gq.CREATE_EXPENSE, args, dry=True)
        data = gq._write(survey.page.context, 'SaveNewExpenseEntry', gq.CREATE_EXPENSE, args, dry=False)
    except gq.MaybeSent as exc:
        out.update(maybe_created=True, error=s._clean_error(exc))
        _say(f'시험 경비 생성 결과를 확신할 수 없습니다. 리포트에 {TEST_AMOUNT} {TEST_CURRENCY} 경비가 생겼는지 확인해 주세요.')
        return out
    except gq.NotSent as exc:
        out['error'] = s._clean_error(exc)
        _say('시험 경비를 만들지 못했습니다(보내기 전에 막힘 - 아무것도 쓰이지 않았습니다).')
        return out
    made = data.get('createExpense') if isinstance(data.get('createExpense'), dict) else {}
    gq.forget(v['reportId'])
    saved = gq._exceptions(made.get('entryExceptions'))
    out.update(created=bool(made.get('id')), blocking=saved.blocking,
               exception_count=len(saved.messages), missing_fields=list(saved.missing))
    _say(f"시험 경비를 만들었습니다: {fields['transactionDate']} · {TEST_AMOUNT} {TEST_CURRENCY} · 코멘트 '{MARK}'")
    try:
        after = _tops(survey.load_entries())
    except gq.GraphQLError as exc:
        out['list_error'] = s._clean_error(exc)
        return out

    def is_ours(e):
        money = e.get('transactionAmount') or {}
        return money.get('currencyCode') == TEST_CURRENCY and money.get('value') == TEST_AMOUNT
    entry = next((e for e in after if made.get('id') and made['id'] in (e.get('expenseId'), e.get('id'))), None)
    entry = entry or next((e for e in after if is_ours(e)), None)
    if entry is None:
        out['in_list'] = False
        return out
    posted = entry.get('postedAmount') if isinstance(entry.get('postedAmount'), dict) else {}
    value = posted.get('value')
    out.update(in_list=True, amounts=survey.foreign_row(entry, []),
               posted_is_krw_int=(posted.get('currencyCode') == 'KRW'
                                  and isinstance(value, int) and not isinstance(value, bool)),
               posted_equals_transaction_value=value == TEST_AMOUNT)
    return out


def add_attendee(survey, plan: dict) -> dict:
    """참석자 창에서 한 명을 골라 저장하고(화면), 창을 다시 열어 읽기 호출을 기록한다.

    조사와 같은 확인(`open_search_box`)을 통과한 참석자 창 안에서만 치고·고르고·저장한다.
    """
    page, expense, term = survey.page, plan['expense'], plan['term']
    survey.known['expenseId'] = expense.get('expenseId')
    survey.known['searchTerm'] = term
    out = {'attendeeCount_before': expense.get('attendeeCount'), 'saved': False}
    step, pressed = '참석자 창 열기', False

    def leave(reason: str) -> dict:
        out['leaving'] = survey.leave_expense()  # 저장을 누르지 않았다
        out['reason'] = reason
        _say(f'참석자를 추가하지 않았습니다: {reason}')
        return out

    def rows():
        return survey._js(ROWS_IN_PANEL_JS, term) or {}
    try:
        page.goto(ar.expense_url(survey.report_url, expense['expenseId']) + '?modal=attendees&context=entry',
                  wait_until='domcontentloaded')
        survey.pause(3000)  # 경비 상세가 값을 다 채운 뒤에 '바뀌었나'의 기준을 잡는다
        selector, box = survey.open_search_box()
        out['search_box'] = box
        if not selector:
            return leave('확인된 참석자 창의 검색창을 찾지 못했습니다')
        if rows().get('rows'):
            return leave('창에 이미 참석자가 있습니다(목록 API 는 없다고 했습니다)')
        step = '검색'
        if not survey.type_search(selector, term):
            return leave('초점이 참석자 창의 검색창에 있지 않아 치지 않았습니다')
        survey._until(25, lambda: survey._js(COUNT_OPTIONS_JS, term))
        survey.pause(1500)  # 늦게 오는 결과까지 본 다음에 센다
        matches = survey._js(COUNT_OPTIONS_JS, term) or 0
        out['matching_options'] = matches
        if matches != 1:
            return leave(f'검색 결과가 유일하지 않습니다({matches}건)')
        step = '결과 고르기'
        option = survey._js(SELECT_OPTION_JS, term)
        if not option:
            return leave('검색 결과가 사라졌습니다')
        page.click(option)
        if not survey._until(15, lambda: rows().get('matching')):
            return leave('고른 사람이 참석자 창의 표에 올라오지 않았습니다')
        found = rows()
        if found.get('rows') != 1:
            return leave(f"표에 {found.get('rows')}명이 올라와 있습니다(한 명이어야 합니다)")
        step = '저장 전 확인'
        changed = survey.form_changed()
        if changed is None or changed:
            return leave('경비 상세 폼의 값이 바뀌었습니다(또는 확인하지 못했습니다) - 저장하지 않았습니다')
        if not survey._js(SAVE_READY_JS, SAVE_IN_PANEL):
            return leave('참석자 창 안에서 저장 버튼을 찾지 못했습니다')
        step, pressed = '저장', True
        page.click(SAVE_IN_PANEL)
        out['modal_closed_after_save'] = bool(survey._until(30, lambda: survey._js(MODAL_GONE_JS)))
    except Exception as exc:  # 화면 오류 문구에는 값이 섞일 수 있다. 종류와 단계만 남긴다
        out.update(failed_at=step, error=type(exc).__name__, maybe_saved=pressed)
        _say(f"참석자 추가가 '{step}' 단계에서 멈췄습니다: {type(exc).__name__}"
             + (f' - 저장을 누른 뒤입니다. {_money(expense)} 경비의 참석자를 확인해 주세요.' if pressed else ''))
        try:
            out['leaving'] = survey.leave_expense()
        except Exception:
            pass
        return out
    out['saved'] = True
    _say(f"참석자 한 명('{term}')을 추가했습니다: {_money(expense)} 경비. 되돌리려면 그 경비의 참석자 창에서 제거하세요.")
    gq.forget(survey.vars['reportId'])

    def count_now():
        try:
            found = next((e for e in survey.load_entries() if e.get('expenseId') == expense.get('expenseId')), {})
        except gq.GraphQLError:
            return None
        out['attendeeCount_after'] = found.get('attendeeCount')
        out['hasAttendees_after'] = (found.get('meta') or {}).get('hasAttendees')
        return s.has_attendees(found)
    out['list_api_shows_attendee'] = bool(survey._until(20, count_now, step=2000))
    # 창을 다시 연다. 이번에 창이 여는 순간 보내는 것이 '이미 들어간 참석자를 읽는 호출'이다.
    out['reopen'] = survey.watch_modal(expense, None)
    return out


def run(survey) -> dict:
    if not getattr(survey, 'entries', None) or not getattr(survey, 'vars', None):
        return {'skipped': '경비 목록을 읽지 못해 시험 자료가 필요한지 알 수 없습니다'}
    attendee, foreign = plan_attendee(survey), plan_foreign(survey)
    out = {'attendee': {k: attendee[k] for k in ('needed', 'ready', 'reason') if k in attendee},
           'foreign': {k: foreign[k] for k in ('needed', 'ready', 'reason') if k in foreign}}
    if not (attendee.get('ready') or foreign.get('ready')):
        out['skipped'] = '만들 시험 자료가 없습니다(이미 있거나 만들 수 없음)'
        return out
    status = out['report_status'] = report_status(survey)
    if status['state'] == 'submitted':
        out['skipped'] = '리포트가 제출·승인된 것으로 보여 아무것도 만들지 않았습니다'
        _say(out['skipped'])
        return out
    out['confirmed'] = bool(console.confirm_action(confirmation_text(attendee, foreign, status), ACTION))
    if not out['confirmed']:
        _say('시험 자료를 만들지 않았습니다.')
        return out
    if foreign.get('ready'):
        out['foreign'].update(create_foreign(survey, foreign))
    if attendee.get('ready'):
        out['attendee'].update(add_attendee(survey, attendee))
    cleanup = []
    if out['foreign'].get('created') or out['foreign'].get('maybe_created'):
        cleanup.append(f"코멘트 '{MARK}' 인 {TEST_AMOUNT} {TEST_CURRENCY} 경비를 리포트에서 지우세요")
    if out['attendee'].get('saved') or out['attendee'].get('maybe_saved'):
        cleanup.append('참석자를 추가한 식음료 경비에서 그 참석자를 빼세요(어느 경비인지는 콘솔에 날짜·금액으로 적었습니다)')
    out['cleanup'] = cleanup
    for line in cleanup:
        _say('※ 정리: ' + line)
    return out
