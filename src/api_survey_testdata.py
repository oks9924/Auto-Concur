"""Concur API 조사용 시험 자료. **이 파일은 Concur 에 쓴다** - 물어서 START 를 받았을 때만.

조사(`api_survey`)는 읽기만 한다. 그런데 열어 둔 리포트에 필요한 자료가 없으면 확인할 수 없는
것이 둘 있다(2026-12-10 실측: 18건 모두 참석자 0명, 통화는 KRW 뿐).

  1. 참석자가 들어간 경비가 없다 -> 이미 들어간 참석자를 API 로 읽는 방법을 볼 수 없다.
     폼에 참석자 칸(attendees)이 있는 경비 한 건의 참석자 창에서 기본 참석자 첫 항목을 검색해 **유일하게 맞을 때만**
     추가·저장한다(화면 조작, 예전 화면 경로의 셀렉터). 그 뒤 창을 다시 열어 읽기 호출을 기록한다.
     조사와 같은 엄격한 확인을 쓴다: 확인된 참석자 창 안에서만 치고 고르고, 저장 버튼도 그 창
     안의 것만 누른다. 경비 상세 폼의 값이 하나라도 바뀌었으면 저장하지 않고 나온다
     (2026-12-10 실사고: 참석자 창이 안 열린 화면에서 Expense Type 칸에 이름을 쳤다).
     저장을 누를 때 화면이 보내는 저장 호출도 함께 기록한다.
  2. 해외 결제가 없다 -> postedAmount 가 원화 정수로 오는지 볼 수 없다.
     **자동으로 만들지 않는다.** 처음에는 API 로 100 THB 경비를 만들려 했으나 새 경비 폼 질의가
     HTTP 400 이었다(실측). 손으로 만드는 순서를 콘솔과 결과 파일에 적어 준다.

지키는 것:
  - 쓰기 전에 무엇을 만들지 그대로 보여 주고 `console.confirm_action` 으로 묻는다. 기본은 안 함.
  - 리포트가 **제출 전이라고 읽혔을 때만** 묻는다(reportDetails.meta.isSubmitted 가 false).
    제출됐거나 상태를 읽지 못하면 묻지도 않고 그만둔다.
  - 자동으로 지우지 않는다. 무엇을 되돌려야 하는지 콘솔에 날짜·금액으로 알려 준다.
  - 결과 파일에는 값을 남기지 않는다.
"""
from __future__ import annotations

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


# --- 무엇이 필요한가 -------------------------------------------------------------
def _tops(entries: list[dict]) -> list[dict]:
    return [e for e in entries if not e.get('parentExpenseId')]


def plan_attendee(survey) -> dict:
    tops = _tops(survey.entries)
    if any(s.has_attendees(e) for e in tops):
        return {'needed': False, 'reason': '참석자가 들어간 경비가 이미 있습니다'}
    # 폼에 참석자 칸(attendees)이 있는 경비여야 한다. 없는 유형에는 넣을 자리가 없다(2026-12-10 실측).
    expense, _, fields = survey.pick_with_attendee_field()
    if expense is None:
        return {'needed': True, 'ready': False, 'reason': s.NO_ATTENDEE_FIELD, 'attendees_field_by_type': fields,
                'manual_steps': list(s.PREP_STEPS)}
    who = fe.parse_attendees(str(survey.cfg.get('attendee_default') or ''))
    if not who:
        return {'needed': True, 'ready': False, 'reason': '설정에 기본 참석자가 없습니다'}
    return {'needed': True, 'ready': True, 'expense': expense, 'term': who[0]}


def plan_foreign(survey) -> dict:
    """해외 통화 경비는 만들지 않는다. 없으면 손으로 만드는 방법을 알려 준다."""
    tops = _tops(survey.entries)
    if any((e.get('transactionAmount') or {}).get('currencyCode') not in (None, 'KRW') for e in tops):
        return {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'}
    return {'needed': True, 'ready': False, 'reason': FOREIGN_WHY, 'manual_steps': list(FOREIGN_STEPS)}


# --- 묻기 -----------------------------------------------------------------------
def confirmation_text(attendee: dict) -> str:
    return '\n'.join([
        '', '[시험 자료] 이 리포트에는 참석자가 들어간 경비가 없습니다. START 를 치면 아래를 Concur 에 실제로 씁니다.',
        f"  · 참석자 한 명 추가: 경비({_money(attendee['expense'])})의 참석자 창에서 "
        f"'{attendee['term']}' 을(를) 검색해 유일하게 맞으면 추가하고 저장",
        '    (확인된 참석자 창 안에서만 치고 누릅니다. 창이 확인되지 않으면 아무것도 하지 않습니다)',
        '  리포트 상태: 제출 전으로 읽혔습니다.',
        '  자동으로 되돌리지 않습니다. 끝나면 추가된 참석자를 직접 빼 주세요.'])


# --- 쓰기 -----------------------------------------------------------------------
def add_attendee(survey, plan: dict) -> dict:
    """참석자 창에서 한 명을 골라 저장하고(화면), 창을 다시 열어 읽기 호출을 기록한다.

    조사와 같은 확인(`open_search_box`)을 통과한 참석자 창 안에서만 치고·고르고·저장한다.
    그동안 화면이 보낸 요청(검색, 그리고 저장 호출)을 `calls` 에 남긴다.
    """
    expense, term = plan['expense'], plan['term']
    survey.known['expenseId'] = expense.get('expenseId')
    survey.known['searchTerm'] = term
    out = {'attendeeCount_before': expense.get('attendeeCount'), 'saved': False}
    survey.start_capture()
    try:
        _add_on_screen(survey, expense, term, out)
    finally:
        out['calls'] = survey.stop_capture()
    if not out['saved']:
        return out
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


def _add_on_screen(survey, expense: dict, term: str, out: dict) -> None:
    page = survey.page
    step, pressed = '참석자 창 열기', False

    def leave(reason: str) -> None:
        out['leaving'] = survey.leave_expense()  # 저장을 누르지 않았다
        out['reason'] = reason
        _say(f'참석자를 추가하지 않았습니다: {reason}')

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
        step, survey.phase = '검색', 'search'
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
        step, pressed, survey.phase = '저장', True, 'save'
        page.click(SAVE_IN_PANEL)
        out['modal_closed_after_save'] = bool(survey._until(30, lambda: survey._js(MODAL_GONE_JS)))
        survey.pause(2000)  # 저장 호출의 응답까지 받는다
        out['saved'] = True
    except Exception as exc:  # 화면 오류 문구에는 값이 섞일 수 있다. 종류와 단계만 남긴다
        out.update(failed_at=step, error=type(exc).__name__, maybe_saved=pressed)
        _say(f"참석자 추가가 '{step}' 단계에서 멈췄습니다: {type(exc).__name__}"
             + (f' - 저장을 누른 뒤입니다. {_money(expense)} 경비의 참석자를 확인해 주세요.' if pressed else ''))
        try:
            out['leaving'] = survey.leave_expense()
        except Exception:
            pass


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
        out['skipped'] = '만들 시험 자료가 없습니다(이미 있거나 만들 수 없음)'
        return out
    status = out['report_status'] = survey.report_state()
    if status['state'] != 'unsubmitted':
        # 모르면 쓰지 않는다. '제출 전'이라고 읽혔을 때만 묻는다.
        out['skipped'] = ('리포트가 제출된 것으로 읽혀 아무것도 만들지 않았습니다' if status['state'] == 'submitted'
                          else '리포트가 제출 전인지 확인하지 못해 아무것도 만들지 않았습니다')
        _say(out['skipped'])
        return out
    out['confirmed'] = bool(console.confirm_action(confirmation_text(attendee), ACTION))
    if not out['confirmed']:
        _say('시험 자료를 만들지 않았습니다.')
        return out
    out['attendee'].update(add_attendee(survey, attendee))
    cleanup = []
    if out['attendee'].get('saved') or out['attendee'].get('maybe_saved'):
        cleanup.append('참석자를 추가한 경비에서 그 참석자를 빼세요(어느 경비인지는 콘솔에 날짜·금액으로 적었습니다)')
    out['cleanup'] = cleanup
    for line in cleanup:
        _say('※ 정리: ' + line)
    return out
