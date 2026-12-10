"""Concur API 조사용 시험 자료. **이 파일은 Concur 에 쓴다** - 물어서 START 를 받았을 때만.

조사(`api_survey`)는 읽기만 한다. 그런데 열어 둔 리포트에 필요한 자료가 없으면 확인할 수 없는
것이 둘 있다(2026-12-10 실측: 18건 모두 참석자 0명, 통화는 KRW 뿐).

  1. 참석자를 저장하는 호출을 모른다 -> 화면이 저장할 때 보내는 요청을 잡아야 한다(여섯 번째 실측까지
     읽기 호출은 다 봤다). 폼에 참석자 칸(attendees)이 있고 참석자가 0명인 Business Meals 경비가 **딱 한 건**일
     때만, 그 경비의 참석자 창에서 기본 참석자 첫 항목을 검색해 이름이 맞는 결과가 **하나뿐일 때만** 골라
     창 안의 저장(sat-btn-save)을 누른다(phase 'save'). 목록 API 로 참석자 수가 1 이 됐는지, 화면이 보낸
     `Attendee.GetAttendeesForProdCode` 를 다시 보내 1건이 오는지 본다. 그 다음 창을 다시 열어 그 사람 한 줄만
     체크하고 제거(sat-btn-remove-attendee) → 저장(phase 'remove'), 참석자 수가 0 으로 돌아왔는지 본다.
     확인된 참석자 창(attendees-dialog 훅) 안에서만 치고·고르고·누른다. 경비 상세 폼의 값이 하나라도 바뀌었으면
     저장하지 않고 나온다(2026-12-10 실사고: 참석자 창이 안 열린 화면에서 Expense Type 칸에 이름을 쳤다).
     하나라도 확실하지 않으면 멈추고, 손으로 고칠 것을 콘솔에 한국어로 적는다.
  2. 해외 결제가 없다 -> postedAmount 가 원화 정수로 오는지 볼 수 없다.
     **자동으로 만들지 않는다.** 처음에는 API 로 100 THB 경비를 만들려 했으나 새 경비 폼 질의가
     HTTP 400 이었다(실측). 손으로 만드는 순서를 콘솔과 결과 파일에 적어 준다.

지키는 것:
  - 쓰기 전에 무엇을 만들지 그대로 보여 주고 `console.confirm_action` 으로 묻는다. 기본은 안 함.
  - 리포트가 **제출 전이라고 읽혔을 때만** 묻는다(reportDetails.meta.isSubmitted 가 false).
    제출됐거나 상태를 읽지 못하면 묻지도 않고 그만둔다.
  - 넣은 참석자는 스스로 뺀다. 못 빼면 무엇을 되돌려야 하는지 콘솔에 날짜·금액·유형으로 알려 준다.
  - 사람 이름은 묻는 글에도 결과 파일에도 쓰지 않는다.
  - 결과 파일에는 값을 남기지 않는다.
"""
from __future__ import annotations

import re

from . import api_survey as s
from . import attach_receipts as ar
from . import concur_graphql as gq
from . import console
from . import fix_expenses as fe

MARK = 'Auto-Concur 시험용 - 삭제하세요'
ACTION = '시험 자료 만들기'

# 해외 통화 경비는 자동으로 만들지 않는다. 2026-12-10 실측: 새 경비 폼 질의(GetNewExpenseEntry)가
# 이 계정에서 HTTP 400 이라 API 로 만드는 길은 확인되지 않았다. 추측으로 더 나아가지 않는다.
FOREIGN_WHY = '자동으로 만들지 않습니다(새 경비 폼 질의가 HTTP 400) - 손으로 만들어 주세요'
FOREIGN_STEPS = (
    '제출하지 않은 리포트를 엽니다',
    "'새 경비'(New Expense)로 경비를 하나 추가합니다 - 유형은 주차(Parking)처럼 단순한 것",
    f"통화를 THB(또는 USD)로 바꾸고 금액 100, 오늘 날짜, 코멘트 '{MARK}' 로 저장합니다",
    'survey.bat 을 다시 돌립니다 - 결과의 entries.foreign 에 원화 환산 금액의 꼴이 남습니다',
    '끝나면 그 경비를 리포트에서 지웁니다',
)

MODAL_GONE_JS = "() => {" + s.PANEL_FN + " return !panel(); }"

# 검색 결과는 창 밖(body 끝)에 그려질 수 있다. 그래도 경비 상세 폼 쪽의 목록은 받지 않는다:
# 확인된 창 안에 있거나, 초점 입력창이 aria 로 가리키는 목록이거나, 폼을 품은 조상이 없어야 한다.
SAFE_OPTION_FN = s.PANEL_FN + fe.REAL_ATTENDEE_FN + fe.MATCH_NAME_FN + """
  const safe = (o) => {
    const p = panel(), a = document.activeElement;
    const pop = document.querySelector('[data-auto-attendee-popover="1"]');   // 확인된 검색 팝오버
    if (!p || !a || !(p.contains(a) || (pop && pop.contains(a)))) return false;
    if (p.contains(o) || (pop && pop.contains(o))) return true;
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

# 확인된 창이 **참석자 창 훅(attendees-dialog)** 을 단 창인가. 쓰기(저장·제거)는 이 창 안에서만 한다.
VERIFIED_FN = s.PANEL_FN + """
  const verified = () => {
    const p = panel();
    return !!p && p.getAttribute('data-nuiexp') === 'attendees-dialog' && !isForm(p);
  };
"""
DIALOG_OK_JS = "() => {" + VERIFIED_FN + " return verified(); }"
# 창을 다시 열 때: 보이는 attendees-dialog 가 **딱 하나**이고 경비 상세 폼을 품지 않을 때만 그 창을 표시한다.
MARK_DIALOG_JS = "() => {" + VERIFIED_FN + """
  const found = dialogs().filter(d => d.getAttribute('data-nuiexp') === 'attendees-dialog' && !isForm(d));
  if (found.length !== 1) return null;
  document.querySelectorAll(PANEL).forEach(e => e.removeAttribute('data-auto-attendee-panel'));
  found[0].setAttribute('data-auto-attendee-panel', '1');
  return verified();
}"""

# 저장·제거 버튼은 확인된 참석자 창 안의 것만. 같은 훅이 창 밖에 있어도 누르지 않는다.
SAVE_IN_PANEL = '[data-auto-attendee-panel="1"] ' + fe.ATTENDEE_SAVE
REMOVE_IN_PANEL = '[data-auto-attendee-panel="1"] [data-nuiexp="sat-btn-remove-attendee"]'
BUTTON_READY_JS = "(sel) => {" + VERIFIED_FN + """
  const p = panel(), found = [...document.querySelectorAll(sel)];
  if (!verified() || found.length !== 1) return false;
  const b = found[0];
  return p.contains(b) && visible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
}"""

ROWS_FN = s.PANEL_FN + fe.MATCH_NAME_FN + """
  const rowsOf = (p) => [...p.querySelectorAll('[role="row"][data-testid="data-row"]')];
  const nameOf = (r) => { const n = r.querySelector('[data-nuiexp="name"]'); return n ? (n.innerText || '').trim() : ''; };
  const boxOf = (r) => r.querySelector('input[type="checkbox"], [role="checkbox"]');
  const isChecked = (b) => !!b && (b.checked === true || b.getAttribute('aria-checked') === 'true');
"""
ROWS_IN_PANEL_JS = "(q) => {" + ROWS_FN + """
  const p = panel();
  if (!p) return null;
  const names = rowsOf(p).map(nameOf).filter(Boolean);
  return {rows: rowsOf(p).length, matching: names.filter(n => looksLike(q, n)).length};
}"""
# 빼기: 표에 **한 줄뿐**이고 그 줄이 검색어와 맞을 때만, 그 줄의 체크박스를 표시한다.
PICK_ROW_JS = "(q) => {" + ROWS_FN + """
  const p = panel();
  if (!p) return null;
  const rows = rowsOf(p), mine = rows.filter(r => looksLike(q, nameOf(r)));
  if (rows.length !== 1 || mine.length !== 1) return null;
  const b = boxOf(mine[0]);
  if (!b) return null;
  let target = b;
  if (!visible(b)) target = b.closest('label') || b.parentElement;   // 숨긴 네이티브 체크박스는 그 겉을 누른다
  if (!target || !mine[0].contains(target) || !visible(target)) return null;
  return PANEL + ' ' + mark(target);
}"""
CHECKED_JS = "(q) => {" + ROWS_FN + """
  const p = panel();
  if (!p) return null;
  const on = rowsOf(p).filter(r => isChecked(boxOf(r)));
  return {checked: on.length, matching: on.filter(r => looksLike(q, nameOf(r))).length};
}"""


def _say(text: str) -> None:
    print('    ' + text)


def _money(entry: dict) -> str:
    """콘솔에만 쓴다(사람이 그 경비를 찾아 되돌리게). 결과 파일에는 넣지 않는다."""
    money = entry.get('transactionAmount') or {}
    value = money.get('value')
    shown = f'{value:,}' if isinstance(value, (int, float)) else str(value)
    return f"{str(entry.get('transactionDate') or '')[:10]} · {shown} {money.get('currencyCode') or ''}".strip()


def _where(entry: dict) -> str:
    """콘솔에만: 날짜 · 금액 · 경비유형. 사람 이름은 넣지 않는다."""
    return f"{_money(entry)} · {(entry.get('expenseType') or {}).get('name') or ''}".rstrip(' ·')


# --- 무엇을 바꾸나 ---------------------------------------------------------------
def _tops(entries: list[dict]) -> list[dict]:
    return [e for e in entries if not e.get('parentExpenseId')]


BUSINESS_MEAL = re.compile(r'business\s*meal', re.I)
NO_TARGET = '참석자 칸이 있고 참석자가 0명인 Business Meals 경비가 없습니다'
TARGET_STEPS = (
    '제출하지 않은 리포트에 "Business Meals (Staff Only) (taxable)" 경비를 참석자 없이 한 건만 둡니다',
    '(참석자가 0명인 Business Meals 경비가 여럿이면 하나만 남기고 나머지는 참석자를 넣거나 유형을 바꿉니다)',
    'survey.bat 을 다시 돌립니다',
)


def is_business_meal(entry: dict) -> bool:
    kind = entry.get('expenseType') or {}
    return bool(BUSINESS_MEAL.search(f"{kind.get('name') or ''} {kind.get('code') or ''}"))


def is_empty_target(survey, entry: dict) -> bool:
    """폼에 attendees 칸이 있고, attendeeCount 가 정확히 0 이고, hasAttendees 가 정확히 False 인 Business Meals."""
    count, meta = entry.get('attendeeCount'), entry.get('meta') or {}
    if not is_business_meal(entry) or isinstance(count, bool) or count != 0 or meta.get('hasAttendees') is not False:
        return False
    return bool(survey.attendee_field(entry))


def plan_attendee(survey) -> dict:
    candidates = [e for e in _tops(survey.entries) if is_empty_target(survey, e)]
    out = {'candidates': len(candidates)}
    if not candidates:
        return dict(out, ready=False, reason=NO_TARGET, manual_steps=list(TARGET_STEPS))
    if len(candidates) > 1:
        return dict(out, ready=False, reason=f'대상이 {len(candidates)}건이라 고르지 않습니다(한 건이어야 합니다)',
                    manual_steps=list(TARGET_STEPS))
    who = fe.parse_attendees(str(survey.cfg.get('attendee_default') or ''))
    if not who:
        return dict(out, ready=False, reason='설정에 기본 참석자가 없습니다')
    return dict(out, ready=True, expense=candidates[0], term=who[0])


def plan_foreign(survey) -> dict:
    """해외 통화 경비는 만들지 않는다. 없으면 손으로 만드는 방법을 알려 준다."""
    tops = _tops(survey.entries)
    if any((e.get('transactionAmount') or {}).get('currencyCode') not in (None, 'KRW') for e in tops):
        return {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'}
    return {'needed': True, 'ready': False, 'reason': FOREIGN_WHY, 'manual_steps': list(FOREIGN_STEPS)}


# --- 묻기 -----------------------------------------------------------------------
def confirmation_text(attendee: dict) -> str:
    return '\n'.join([
        '', '[시험 자료] START 를 치면 아래 경비 한 건에 참석자 한 명을 Concur 에 실제로 넣었다가 다시 뺍니다.',
        f"  · 대상 경비: {_where(attendee['expense'])}  (지금 참석자 0명)",
        '  · 넣을 사람: 설정의 기본 참석자 첫 항목. 검색 결과 중 그 이름과 맞는 것이 딱 하나일 때만 고릅니다',
        '  · 순서: 참석자 창 → 검색 → 고르기 → 창 안의 저장 → API 로 참석자 수 확인',
        '          → 창 다시 열기 → 그 사람 한 줄만 체크 → 제거 → 창 안의 저장 → 참석자 수 0 확인',
        '  · 하나라도 확실하지 않으면 거기서 멈추고, 손으로 고칠 것을 알려 드립니다. 다른 경비는 건드리지 않습니다.',
        '  리포트 상태: 제출 전으로 읽혔습니다.'])


def manual_fix(expense: dict, why: str) -> list[str]:
    """멈췄을 때 사람이 할 일. 콘솔에는 경비(날짜·금액·유형)를 함께 적고, 파일에는 이 줄들만 남긴다."""
    return [f'멈춘 이유: {why}',
            'Concur 에서 이 리포트를 열고 위 경비(콘솔에 적은 날짜·금액·유형)를 엽니다',
            '경비 상세의 Attendees 칸을 눌러 참석자 창을 엽니다',
            '이번에 넣은 참석자(설정의 기본 참석자 첫 항목)가 있으면 그 줄만 체크하고 "제거" → "저장" 을 누릅니다',
            '그 경비의 참석자가 0명인지 확인합니다. 참석자가 2명 든 다른 Business Meals 경비는 건드리지 마세요']


def _tell_manual(expense: dict, why: str) -> list[str]:
    steps = manual_fix(expense, why)
    _say('※ 손으로 정리해 주세요 - 대상 경비: ' + _where(expense))
    for n, line in enumerate(steps, 1):
        _say(f'  {n}. {line}')
    return steps


# --- 쓰기 -----------------------------------------------------------------------
def _count_now(survey, expense: dict, out: dict, suffix: str):
    """목록 API 로 그 경비의 attendeeCount 를 읽는다. 못 읽으면 None."""
    try:
        found = next((e for e in survey.load_entries() if e.get('expenseId') == expense.get('expenseId')), None)
    except gq.GraphQLError:
        return None
    if found is None:
        return None
    out[f'attendeeCount_{suffix}'] = found.get('attendeeCount')
    out[f'hasAttendees_{suffix}'] = (found.get('meta') or {}).get('hasAttendees')
    return found.get('attendeeCount')


def _wait_count(survey, expense: dict, out: dict, suffix: str, want: int) -> bool:
    gq.forget(survey.vars['reportId'])
    return bool(survey._until(20, lambda: _count_now(survey, expense, out, suffix) == want, step=2000))


def add_attendee(survey, plan: dict) -> dict:
    """참석자 창에서 한 명을 골라 저장한다(화면). 저장 직전부터 창이 닫힐 때까지의 요청을 phase 'save' 로 잡는다.

    그 뒤 목록 API 로 attendeeCount 가 창의 표 줄 수(1)가 됐는지 보고, 창이 열릴 때 화면이 보낸
    `Attendee.GetAttendeesForProdCode` 를 같은 모양으로 다시 보내 1건이 오는지 본다.
    """
    expense, term = plan['expense'], plan['term']
    survey.known['expenseId'] = expense.get('expenseId')
    survey.known['searchTerm'] = term
    survey.current_expense = expense
    survey.page_legacy = {}  # 이 경비에서 잡은 것만 다시 보낸다
    out = {'attendeeCount_before': expense.get('attendeeCount'), 'saved': False}
    survey.start_capture()
    try:
        _add_on_screen(survey, expense, term, out)
    finally:
        out['calls'] = survey.stop_capture()
    if not out['saved']:
        return out
    _say(f'참석자 한 명을 넣고 저장했습니다: {_where(expense)}. 확인한 뒤 다시 뺍니다.')
    want = out.get('rows_before_save')
    out['list_api_count_ok'] = isinstance(want, int) and _wait_count(survey, expense, out, 'after', want)
    out['GetAttendeesForProdCode_resent'] = resent = survey.resend_page_legacy('Attendee.GetAttendeesForProdCode')
    if isinstance(resent.get('records'), int):
        resent['records_equal_1'] = resent['records'] == 1
    return out


def _add_on_screen(survey, expense: dict, term: str, out: dict) -> None:
    page = survey.page
    step, pressed = '참석자 창 열기', False

    def leave(reason: str) -> None:
        out['leaving'] = survey.leave_expense()  # 저장을 누르지 않았다
        out['reason'] = reason
        _say(f'참석자를 넣지 않았습니다: {reason}')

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
        if not survey._js(DIALOG_OK_JS):
            return leave('검색창이 참석자 창(attendees-dialog) 안에 있다고 확인되지 않았습니다')
        if rows().get('rows') != 0:
            return leave('창의 표가 비어 있다고 확인되지 않았습니다(목록 API 는 0명이라고 했습니다)')
        step, survey.phase = '검색', 'search'
        if not survey.type_search(selector, term):
            return leave('초점이 참석자 창의 검색창에 있지 않아 치지 않았습니다')
        if not survey._until(20, lambda: survey._answered('search')):
            return leave('검색어를 친 뒤 화면의 검색 응답이 오지 않았습니다')
        survey._until(10, lambda: survey._js(COUNT_OPTIONS_JS, term))
        survey.pause(1500)  # 늦게 오는 결과까지 본 다음에 센다
        matches = survey._js(COUNT_OPTIONS_JS, term) or 0
        out['matching_options'] = matches
        if matches != 1:
            return leave(f'검색 결과 중 이름이 맞는 것이 하나가 아닙니다({matches}건)')
        step = '결과 고르기'
        option = survey._js(SELECT_OPTION_JS, term)
        if not option:
            return leave('검색 결과가 사라졌습니다')
        page.click(option)
        if not survey._until(15, lambda: rows().get('matching')):
            return leave('고른 사람이 참석자 창의 표에 올라오지 않았습니다')
        found = rows()
        if found.get('rows') != 1 or found.get('matching') != 1:
            return leave(f"표에 {found.get('rows')}명이 올라와 있습니다(그 사람 한 명이어야 합니다)")
        out['rows_before_save'] = 1
        step = '저장 전 확인'
        changed = survey.form_changed()
        if changed is None or changed:
            return leave('경비 상세 폼의 값이 바뀌었습니다(또는 확인하지 못했습니다) - 저장하지 않았습니다')
        if not survey._js(BUTTON_READY_JS, SAVE_IN_PANEL):
            return leave('참석자 창(attendees-dialog) 안에서 저장 버튼(sat-btn-save)을 찾지 못했습니다')
        step, pressed, survey.phase = '저장', True, 'save'  # 저장 직전부터 창이 닫힐 때까지가 'save'
        out['maybe_saved'] = True
        page.click(SAVE_IN_PANEL)
        out['modal_closed_after_save'] = closed = bool(survey._until(30, lambda: survey._js(MODAL_GONE_JS)))
        survey.pause(2000)  # 저장 호출의 응답까지 받는다
        survey.phase = 'after-save'
        if not closed:
            out['reason'] = '저장을 눌렀지만 참석자 창이 닫히지 않았습니다'
            _say(out['reason'])
            return
        out['saved'] = True
    except Exception as exc:  # 화면 오류 문구에는 값이 섞일 수 있다. 종류와 단계만 남긴다
        out.update(failed_at=step, error=type(exc).__name__, maybe_saved=pressed)
        _say(f"참석자 넣기가 '{step}' 단계에서 멈췄습니다: {type(exc).__name__}")
        try:
            out['leaving'] = survey.leave_expense()
        except Exception:
            pass


def remove_attendee(survey, plan: dict) -> dict:
    """창을 다시 열어, 넣은 그 사람 한 줄만 체크하고 제거 → 저장(창 안). phase 'remove' 로 요청을 잡는다.

    그 뒤 목록 API 로 attendeeCount 가 0 으로 돌아왔는지 본다. `restored` 가 True 일 때만 원래대로다.
    """
    expense, term = plan['expense'], plan['term']
    survey.current_expense = expense
    out = {'restored': False, 'saved': False}
    survey.start_capture()
    survey.phase = 'reopen'  # 넣은 뒤 창이 열릴 때 나가는 읽기 호출
    try:
        _remove_on_screen(survey, expense, term, out)
    finally:
        out['calls'] = survey.stop_capture()
    if out['saved']:
        out['restored'] = _wait_count(survey, expense, out, 'after_remove', 0)
        if not out['restored']:
            out['reason'] = '제거를 저장했지만 목록 API 의 참석자 수가 0 으로 돌아오지 않았습니다'
    return out


def _remove_on_screen(survey, expense: dict, term: str, out: dict) -> None:
    page = survey.page
    step, pressed = '참석자 창 다시 열기', False

    def leave(reason: str) -> None:
        out['reason'] = reason
        out['leaving'] = survey.leave_expense()  # 저장하지 않고 나온다 - 누른 '제거'도 버려진다
        _say(f'참석자를 빼지 못했습니다: {reason}')

    def rows():
        return survey._js(ROWS_IN_PANEL_JS, term) or {}
    try:
        survey.typed = False
        page.goto(ar.expense_url(survey.report_url, expense['expenseId']) + '?modal=attendees&context=entry',
                  wait_until='domcontentloaded')
        survey.pause(3000)
        survey.form_before = survey._js(FORM_VALUES_JS)
        if not survey._until(20, lambda: survey._js(MARK_DIALOG_JS)):
            return leave('참석자 창(attendees-dialog)이 하나로 확인되지 않았습니다')
        survey._until(15, lambda: rows().get('rows'))
        found = rows()
        out['rows_on_reopen'] = found.get('rows')
        if found.get('rows') != 1 or found.get('matching') != 1:
            return leave(f"창의 표가 그 사람 한 줄이 아닙니다({found.get('rows')}줄, 이름이 맞는 줄 {found.get('matching')})")
        step = '그 줄 체크'
        box = survey._js(PICK_ROW_JS, term)
        if not box:
            return leave('그 줄의 체크박스를 찾지 못했습니다')
        page.click(box)
        if survey._until(5, lambda: survey._js(CHECKED_JS, term)) != {'checked': 1, 'matching': 1}:
            return leave('그 사람 한 줄만 체크됐다고 확인되지 않았습니다')
        if not survey._js(BUTTON_READY_JS, REMOVE_IN_PANEL):
            return leave('참석자 창 안에서 제거 버튼(sat-btn-remove-attendee)을 찾지 못했습니다')
        step, survey.phase = '제거', 'remove'  # 제거부터 저장 뒤 창이 닫힐 때까지가 'remove'
        page.click(REMOVE_IN_PANEL)
        if not survey._until(15, lambda: rows().get('rows') == 0):
            return leave('제거를 눌렀지만 표에서 그 줄이 사라지지 않았습니다 - 저장하지 않았습니다')
        step = '저장 전 확인'
        changed = survey.form_changed()
        if changed is None or changed:
            return leave('경비 상세 폼의 값이 바뀌었습니다(또는 확인하지 못했습니다) - 저장하지 않았습니다')
        if not survey._js(BUTTON_READY_JS, SAVE_IN_PANEL):
            return leave('참석자 창(attendees-dialog) 안에서 저장 버튼(sat-btn-save)을 찾지 못했습니다')
        step, pressed = '저장', True
        page.click(SAVE_IN_PANEL)
        out['modal_closed_after_save'] = closed = bool(survey._until(30, lambda: survey._js(MODAL_GONE_JS)))
        survey.pause(2000)
        survey.phase = 'after-remove'
        if not closed:
            out['reason'] = '제거 뒤 저장을 눌렀지만 참석자 창이 닫히지 않았습니다'
            _say(out['reason'])
            return
        out['saved'] = True
    except Exception as exc:
        out.update(failed_at=step, error=type(exc).__name__, maybe_saved=pressed)
        out['reason'] = f"'{step}' 단계에서 멈췄습니다: {type(exc).__name__}"
        _say('참석자 빼기가 ' + out['reason'])
        try:
            out['leaving'] = survey.leave_expense()
        except Exception:
            pass


FORM_VALUES_JS = s.FORM_VALUES_JS


def add_then_remove(survey, plan: dict) -> dict:
    """넣고 → 확인하고 → 빼고 → 확인한다. 확실하지 않은 데서 멈추고 손으로 고칠 것을 알려 준다."""
    out = {'add': add_attendee(survey, plan)}
    added = out['add']
    if not added.get('saved'):
        if added.get('maybe_saved'):  # 저장을 눌렀는데 결과가 확실하지 않다
            out['manual_fix'] = _tell_manual(plan['expense'], added.get('reason') or '저장 뒤 결과를 확인하지 못했습니다')
        else:
            out['restored'] = True  # 아무것도 저장하지 않았다
        return out
    if not added.get('list_api_count_ok'):
        out['manual_fix'] = _tell_manual(
            plan['expense'], f"저장 뒤 목록 API 의 참석자 수가 1 이 아닙니다({added.get('attendeeCount_after')})"
            ' - 빼지 않고 멈췄습니다')
        return out
    out['remove'] = removed = remove_attendee(survey, plan)
    out['restored'] = removed['restored']
    if removed['restored']:
        _say(f'넣은 참석자를 다시 빼고 저장했습니다. 참석자 수 0 으로 돌아왔습니다: {_where(plan["expense"])}')
    else:
        out['manual_fix'] = _tell_manual(plan['expense'], removed.get('reason') or '빼기를 확인하지 못했습니다')
    return out


def run(survey) -> dict:
    if not getattr(survey, 'entries', None) or not getattr(survey, 'vars', None):
        return {'skipped': '경비 목록을 읽지 못해 시험 자료가 필요한지 알 수 없습니다'}
    attendee, foreign = plan_attendee(survey), plan_foreign(survey)
    out = {'attendee': {k: v for k, v in attendee.items() if k not in ('expense', 'term')},
           'foreign': {k: v for k, v in foreign.items()}}
    if foreign.get('needed'):
        _say('해외 통화 경비가 없습니다. 자동으로 만들지 않습니다 - 확인하려면 손으로 만들어 주세요:')
        for n, line in enumerate(FOREIGN_STEPS, 1):
            _say(f'  {n}. {line}')
    if not attendee.get('ready'):
        _say(f"참석자 저장 시험은 하지 않습니다: {attendee['reason']}")
        for n, line in enumerate(attendee.get('manual_steps') or [], 1):
            _say(f'  {n}. {line}')
        out['skipped'] = '참석자 저장 시험을 하지 않았습니다: ' + attendee['reason']
        return out
    out['attendee']['target'] = {'type': s.Survey._type_key(attendee['expense']),
                                 'attendeeCount': attendee['expense'].get('attendeeCount')}
    status = out['report_status'] = survey.report_state()
    if status['state'] != 'unsubmitted':
        # 모르면 쓰지 않는다. '제출 전'이라고 읽혔을 때만 묻는다.
        out['skipped'] = ('리포트가 제출된 것으로 읽혀 아무것도 바꾸지 않았습니다' if status['state'] == 'submitted'
                          else '리포트가 제출 전인지 확인하지 못해 아무것도 바꾸지 않았습니다')
        _say(out['skipped'])
        return out
    out['confirmed'] = bool(console.confirm_action(confirmation_text(attendee), ACTION))
    if not out['confirmed']:
        _say('아무것도 바꾸지 않았습니다.')
        return out
    out['attendee'].update(add_then_remove(survey, attendee))
    return out
