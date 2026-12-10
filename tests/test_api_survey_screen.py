"""조사 도구의 화면 조작을 실제 DOM(가짜 페이지, 머리 없는 브라우저)에서 확인한다.

2026-12-10 실사고: 참석자 창이 열리지 않은 화면에서 경비 상세의 Expense Type 칸에 이름을 쳤다.
찾는 규칙이 페이지 안 JS 라서 파이썬 가짜로는 못 잡는다. 그래서 여기서는 진짜 브라우저에
가짜 화면을 띄워 '어디에 쳤는가'를 본다. Concur 에는 가지 않는다 - 모든 요청을 가짜 화면으로 돌린다.
"""
import json

import pytest

from src import api_survey as s
from src import api_survey_testdata as td

URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
TERM = 'gildong.hong'
# 화면의 검색 응답(API 후보). 보이는 결과는 'Hong Gildong' 이다 - 검색어(메일 계정)와 글자가 다르다
HONG = {'atnKey': 'K' * 20, 'firstName': 'Gildong', 'lastName': 'Hong', 'preferredName': None,
        'emailAddress': 'gildong.hong@x.com', 'versionNumber': 1}

SCRIPT = '''<script>
document.addEventListener('input', e => note('input:' + (e.target.id || e.target.name)));
function spawn() {
  document.getElementById('slot').innerHTML = '<input type="text" id="srch">';
  setTimeout(() => document.getElementById('srch').focus(), 0);
}
document.addEventListener('input', e => {
  if (!['srch', 'popin'].includes(e.target.id) || e.target.value.length < 3) return;
  fetch('/graphql', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({
    operationName: 'GetAttendeesByPredictiveSearch', variables: {searchTerms: e.target.value},
    query: 'query GetAttendeesByPredictiveSearch($searchTerms: String!) { a(q: $searchTerms) { atnKey } }'})})
    .catch(() => {});   // 화면의 검색 요청(조사는 응답에서 그 사람을 읽는다)
  const texts = window.TEXTS || Array(window.OPTIONS || 1).fill('Hong Gildong');
  const tag = window.ROWTAG;        // role 없는 줄(div·button 등). 이때 목록 틀도 role 없는 div 포털이다
  const html = tag ? '<div class="wrap">' + texts.map(x => '<' + tag + ' onmousedown="pick()" onclick="pick()">' + x
      + '</' + tag + '>').join('') + '</div>'
    : texts.map(x => '<li role="option" onmousedown="pick()">' + x + '</li>').join('');
  if (window.BOTH) document.getElementById('opts').innerHTML = '<li role="option">Kim Chulsoo</li>';
  if (window.OUTSIDE) {             // 결과가 팝오버 밖, body 끝의 목록에 그려진다
    let box = document.getElementById('outside');
    if (!box) {
      box = document.createElement(tag ? 'div' : 'ul');
      box.id = 'outside';
      if (!tag) box.setAttribute('role', 'listbox');
      box.style.cssText = 'position:fixed;top:' + (window.FAR ? 5 : 560) + 'px;left:520px;width:300px;height:80px';
      (window.INTO ? document.getElementById(window.INTO) : document.body).appendChild(box);  // 목록이 그려지는 틀
    }
    box.innerHTML = html;
    if (window.OUTSIDE === 2) {     // 이어지지 않은 목록이 둘 생긴다
      let two = document.getElementById('outside2');
      if (!two) {
        two = box.cloneNode(false);
        two.id = 'outside2';
        two.style.top = '650px';
        document.body.appendChild(two);
      }
      two.innerHTML = html;
    }
    if (window.BLUR) setTimeout(() => document.activeElement && document.activeElement.blur(), 0);  // 초점이 창 밖으로
    return;
  }
  document.getElementById(e.target.id === 'popin' ? 'popopts' : 'opts').innerHTML = html;
});
// 실측(다섯 번째 조사): 검색 콤보박스를 누르면 입력창이 창 안이 아니라 새로 뜬 팝오버(제목·훅 없는 dialog)에 생긴다
function pop(mode) {
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.id = 'popover';
  d.style.cssText = 'position:fixed;top:420px;left:520px;width:300px;height:120px';
  d.innerHTML = (mode === 'form' ? '<input name="vendorName" value="x">' : '')
    + '<div>검색</div><input type="text" id="popin"' + (window.LINK ? ' aria-controls="outside"' : '')
    + '><ul id="popopts"></ul>';
  document.body.appendChild(d);
  if (mode === 'focus') setTimeout(() => document.getElementById('popin').focus(), 0);
}
if (window.PRE) {                   // 치기 전부터 있던(빈) 이어지지 않은 목록
  const box = document.createElement('ul');
  box.id = 'outside';
  box.setAttribute('role', 'listbox');
  box.style.cssText = 'position:fixed;top:560px;left:520px;width:300px;height:80px';
  document.addEventListener('DOMContentLoaded', () => document.body.appendChild(box));
}
function pick() {
  document.querySelectorAll('#opts, #outside').forEach(x => { x.innerHTML = ''; });
  if (document.getElementById('popopts')) document.getElementById('popopts').innerHTML = '';
  document.getElementById('rows').innerHTML =
    '<div role="row" data-testid="data-row"><span data-nuiexp="name">Hong Gildong</span></div>';
  if (window.DIRTY) document.querySelector('[name="vendorName"]').value = 'changed';
  (window.CHANGE || []).forEach(sel => { document.querySelector(sel).value = '1'; });  // 고르면 폼의 그 칸이 바뀐다
}
function openAllocate() {
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.style.cssText = 'position:fixed;top:5px;left:520px;width:400px;height:300px';
  d.innerHTML = '<h2>할당</h2><input type="text" id="alloc" placeholder="' + window.ALLOCATE_HINT + '">';
  document.body.appendChild(d);
}
</script>'''

# 경비 상세(옆 패널). 실사고에서 이름이 들어간 곳이 이 Expense Type 칸이다.
FORM = '''<div class="side-panel__side" style="width:500px">
 <div role="combobox" aria-label="Expense Type" style="width:200px;height:30px"><input id="expenseTypeInput" type="text"></div>
 <label>Vendor <input name="vendorName" value="ACME"></label>
 <input type="text" id="free">
 <textarea id="comment" name="comment"></textarea>
 %s
 <button data-nuiexp="sat-btn-save" onclick="note('save-outside')">Save</button>
 <button data-nuiexp="sal-btn-allocate" onclick="note('toolbar-allocate')">할당</button>
</div>'''
ALLOCATE_LINK = '<a data-nuiexp="exp-allocate-link" href="javascript:void 0" onclick="openAllocate()">할당</a>'
SAVE_INSIDE = ('<button data-nuiexp="sat-btn-save" onclick="note(\'save-inside\'); '
               'this.closest(\'[role=dialog]\').remove()">저장</button>')
KO_DIALOG = '''<div role="dialog" data-nuiexp="attendees-dialog" style="position:fixed;top:5px;left:520px;width:400px;height:400px">
 <h2>참석자</h2>
 <div class="form-field"><label id="l1">이름 또는 기업 이메일</label>
  <div role="combobox" aria-labelledby="l1" style="width:200px;height:30px" onmousedown="spawn()">참석자 추가</div>
  <span id="slot"></span></div>
 <ul id="opts"></ul><div id="rows"></div>
 %s
</div>'''
# 실측한 모양: DIV 콤보박스 '이름 또는 기업 이메일로 검색', 누르면 팝오버가 따로 뜬다
POP_DIALOG = '''<div role="dialog" data-nuiexp="attendees-dialog" style="position:fixed;top:5px;left:520px;width:400px;height:400px">
 <h2>참석자</h2>
 <div role="combobox" aria-label="이름 또는 기업 이메일로 검색" %s style="width:200px;height:30px" onmousedown="pop('%s')">참석자 추가</div>
 <ul id="opts"></ul><div id="rows"></div>
 <button data-nuiexp="sat-btn-save" onclick="note('save-inside'); this.closest('[role=dialog]').remove()">저장</button>
</div>'''
EN_DIALOG = '''<div role="dialog" aria-label="Attendees" style="position:fixed;top:5px;left:520px;width:400px;height:300px">
 <input type="checkbox"><input type="text" id="en" placeholder="Search by name or email"></div>'''


@pytest.fixture(scope='module')
def browser():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        chrome = pw.chromium.launch()
    except Exception as exc:  # 브라우저가 없는 환경
        pytest.skip(f'브라우저를 띄우지 못했습니다: {type(exc).__name__}')
    yield chrome
    chrome.close()
    pw.stop()


@pytest.fixture
def screen(browser):
    """(가짜 화면을 띄우는 함수, 화면에서 일어난 일 목록)."""
    page = browser.new_page()
    notes = []
    page.expose_function('note', lambda text: notes.append(text))

    def show(body: str, people=(HONG,), **flags):
        setup = '<script>' + ''.join(f'window.{k} = {v!r};' for k, v in flags.items()) + '</script>'
        html = '<html><body>' + setup + SCRIPT + body + '</body></html>'
        answer = json.dumps({'data': {'attendeesByPredictiveSearch': {'attendees': list(people)}}})

        def fulfill(route):
            if '/graphql' in route.request.url:
                return route.fulfill(status=200, content_type='application/json', body=answer)
            return route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
        page.route('**/*', fulfill)
        survey = s.Survey(page, URL, None, {})
        survey.patience = 0.05
        return survey
    yield show, notes
    page.close()


def typed_into(notes):
    return sorted({n.split(':', 1)[1] for n in notes if n.startswith('input:')})


def watch(survey):
    return survey.watch_modal({'expenseId': 'E1'}, TERM)


def test_form_only_page_is_never_typed_into(screen):
    """실사고 그대로: 참석자 창은 없고 경비 상세만 있다. 아무 데도 치지 않고 화면만 남긴다."""
    show, notes = screen
    out = watch(show(FORM % ''))
    box = out['search_box']
    assert notes == [] and box['found'] is False and 'typed' not in box
    assert box['url_route'] == '참석자 창이 열리지 않았습니다' and box['openers_tried'] == []
    dump = box['screen']
    assert dump['dialogs'] == [] and dump['expenseFormVisible'] is True
    assert 'sat-btn-save' in dump['hooks'] and 'sal-btn-allocate' in dump['hooks']
    assert 'ACME' not in str(out)                                  # 값은 남기지 않는다
    assert out['leaving']['form_changed'] is False


def test_dialog_that_holds_the_expense_form_is_not_an_attendee_dialog(screen):
    show, notes = screen
    body = '<div role="dialog" aria-label="참석자 경비">' + FORM % '' + '</div>'
    box = watch(show(body))['search_box']
    assert notes == [] and box['found'] is False
    assert box['screen']['dialogs'][0]['holdsExpenseForm'] is True and box['screen']['dialogs'][0]['kind'] is None


def test_attendee_dialog_search_box_is_typed_into(screen):
    show, notes = screen
    out = watch(show(FORM % '' + KO_DIALOG % SAVE_INSIDE))
    box = out['search_box']
    assert typed_into(notes) == ['srch'] and 'save-inside' not in notes and 'save-outside' not in notes
    assert box['found'] and box['typed'] and box['route'] == '주소(modal=attendees)' and box['panel'] == 'attendee'
    assert box['rows_shown'] == 0                                 # 이미 든 참석자 수만. 이름은 읽지 않는다
    assert box['how'] == '라벨이 이름·이메일 검색 → 누른 뒤 나온 입력창' and '참석자' in box['title']
    assert out['leaving']['form_changed'] is False and TERM not in str(out)


@pytest.mark.parametrize('attrs, mode, signal', [
    ('aria-controls="popover"', 'plain', 'aria-controls/owns 가 가리킴'),
    ('aria-owns="popopts"', 'plain', 'aria-controls/owns 가 가리킴'),
    ('', 'focus', '누른 뒤 초점이 그 입력창으로 감'),
])
def test_popover_input_tied_to_the_clicked_combobox_is_typed_into(screen, attrs, mode, signal):
    show, notes = screen
    out = watch(show(FORM % '' + POP_DIALOG % (attrs, mode)))
    box = out['search_box']
    assert typed_into(notes) == ['popin'] and 'save-inside' not in notes
    assert box['typed'] and box['popover_signal'] == signal and box['panel'] == 'attendee'
    assert box['how'] == '라벨이 이름·이메일 검색 → 그 콤보박스의 팝오버 입력창'
    assert out['leaving']['form_changed'] is False


@pytest.mark.parametrize('attrs, mode', [
    ('', 'plain'),                              # 새 창에 입력창이 있지만 콤보박스와 이어진 신호가 없다
    ('aria-controls="popover"', 'form'),        # 이어져 있어도 경비 상세의 칸을 품고 있다
])
def test_unrelated_new_dialog_with_an_input_is_not_typed_into(screen, attrs, mode):
    show, notes = screen
    box = watch(show(FORM % '' + POP_DIALOG % (attrs, mode)))['search_box']
    assert notes == [] and box['found'] is False and 'typed' not in box
    assert '팝오버에도 입력창이 없습니다' in box['reason']


def test_english_attendee_dialog(screen):
    show, notes = screen
    box = watch(show(FORM % '' + EN_DIALOG))['search_box']
    assert typed_into(notes) == ['en'] and box['typed'] and box['title'] == 'Attendees'


def test_allocation_link_is_never_clicked(screen):
    """실측: '할당'(exp-allocate-link)은 비용 할당이다. 참석자 길이 아니므로 누르지 않고, 있다는 것만 남긴다."""
    show, notes = screen
    box = watch(show(FORM % ALLOCATE_LINK, ALLOCATE_HINT='이름 또는 이메일 검색'))['search_box']
    assert notes == [] and box['found'] is False and box['openers_tried'] == []
    assert box['hooks_on_page']['allocation'] == ['exp-allocate-link', 'sal-btn-allocate']
    assert box['hooks_on_page']['attend'] == []


@pytest.mark.parametrize('button, what', [
    ('<button onclick="openAllocate()">참석자 (0)</button>', '참석자 버튼(글자)'),
    ('<button aria-label="Attendees" onclick="openAllocate()">+</button>', '폼의 참석자 칸(라벨)'),
    ('<button aria-label="Open attendees list" onclick="openAllocate()">+</button>', '참석자 버튼(aria-label)'),
    ('<a data-nuiexp="exp-attendees-link" href="javascript:void 0" onclick="openAllocate()">View</a>', '참석자 훅(data-nuiexp)'),
])
def test_attendee_link_opens_a_panel_with_a_name_search(screen, button, what):
    """참석자라고 적힌 버튼·링크로 연 새 창에 이름 검색이 있으면 거기에만 친다."""
    show, notes = screen
    box = watch(show(FORM % button, ALLOCATE_HINT='이름 또는 이메일 검색'))['search_box']
    assert typed_into(notes) == ['alloc'] and 'toolbar-allocate' not in notes
    assert box['typed'] and box['route'] == what and box['panel'] == 'new' and box['openers_tried'] == [what]


@pytest.mark.parametrize('field, what', [
    ('<textarea id="attendees" name="attendees" onclick="openAllocate()"></textarea>', '폼의 참석자 칸(id attendees)'),
    ('<label for="att">Attendees *</label><textarea id="att" onclick="openAllocate()"></textarea>', '폼의 참석자 칸(라벨)'),
])
def test_form_attendees_field_is_clicked_but_never_typed_into(screen, field, what):
    """네 번째 실측: 폼에 Attendees 칸(TEXT_AREA)이 있다. 그 칸은 누르기만 하고, 새로 뜬 창의 이름 검색에만 친다."""
    show, notes = screen
    out = watch(show(FORM % field, ALLOCATE_HINT='이름 또는 이메일 검색'))
    box = out['search_box']
    assert typed_into(notes) == ['alloc']                                   # 폼의 칸(attendees/att)에는 치지 않았다
    assert box['typed'] and box['route'] == what and box['panel'] == 'new'
    assert out['leaving']['form_changed'] is False


def test_form_attendees_field_that_opens_nothing_is_left_alone(screen):
    show, notes = screen
    out = watch(show(FORM % '<textarea id="attendees" name="attendees"></textarea>'))
    assert notes == [] and out['search_box']['found'] is False
    assert out['search_box']['openers_tried'] == ['폼의 참석자 칸(id attendees)'] and out['leaving']['form_changed'] is False


def test_new_panel_without_a_name_search_is_not_typed_into(screen):
    show, notes = screen
    body = FORM % '<button onclick="openAllocate()">참석자 (0)</button>'
    box = watch(show(body, ALLOCATE_HINT='Search cost object'))['search_box']
    assert notes == [] and box['found'] is False and box['openers_tried'] == ['참석자 버튼(글자)']


# --- 시험 자료: 저장은 확인된 참석자 창 안에서만 -------------------------------

PLAN = {'term': TERM, 'expense': {'expenseId': 'E1', 'attendeeCount': 0, 'transactionDate': '2026-11-20',
                                  'expenseType': {'code': 'BMEAL', 'name': 'Business Meals (Staff Only) (taxable)'},
                                  'transactionAmount': {'value': 1000, 'currencyCode': 'KRW'}}}


def add(survey):
    survey.vars = {'reportId': 'R1'}
    survey.load_entries = lambda: [{'expenseId': 'E1', 'attendeeCount': 1}]
    return td.add_attendee(survey, PLAN)


def remove(survey):
    survey.vars = {'reportId': 'R1'}
    survey.load_entries = lambda: [{'expenseId': 'E1', 'attendeeCount': 0}]
    return td.remove_attendee(survey, PLAN)


ROW = ('<div role="row" data-testid="data-row"><input type="checkbox" onclick="note(\'check\')">'
       '<span data-nuiexp="name">%s</span></div>')
REMOVE_BUTTON = ('<button data-nuiexp="sat-btn-remove-attendee" onclick="note(\'remove\'); '
                 'document.querySelectorAll(\'#rows [role=row]\').forEach(r => { if (r.querySelector(\'input\').checked) r.remove(); })">'
                 '제거</button>')
REMOVE_DIALOG = '''<div role="dialog" data-nuiexp="attendees-dialog" style="position:fixed;top:5px;left:520px;width:400px;height:400px">
 <h2>참석자</h2>
 <div id="rows">%s</div>
 %s
 <button data-nuiexp="sat-btn-save" onclick="note('save-inside'); this.closest('[role=dialog]').remove()">저장</button>
</div>'''


def test_test_data_saves_only_inside_the_attendee_dialog(screen):
    show, notes = screen
    out = add(show(FORM % '' + KO_DIALOG % SAVE_INSIDE))
    assert out['saved'] is True and out['matching_options'] == 1 and out['modal_closed_after_save'] is True
    assert typed_into(notes) == ['srch'] and 'save-inside' in notes and 'save-outside' not in notes


def test_test_data_works_through_the_search_popover(screen):
    """검색 결과가 팝오버 안에 떠도 고르고, 저장은 참석자 창 안의 버튼으로 한다."""
    show, notes = screen
    out = add(show(FORM % '' + POP_DIALOG % ('aria-controls="popover"', 'plain')))
    assert out['saved'] is True and out['matching_options'] == 1
    assert typed_into(notes) == ['popin'] and 'save-inside' in notes and 'save-outside' not in notes


def test_test_data_never_clicks_a_save_button_outside_the_dialog(screen):
    show, notes = screen
    out = add(show(FORM % '' + KO_DIALOG % ''))                    # 창 안에는 저장 버튼이 없다
    assert out['saved'] is False and '저장 버튼' in out['reason']
    assert 'save-outside' not in notes and 'save-inside' not in notes


def test_test_data_does_nothing_on_a_form_only_page(screen):
    show, notes = screen
    out = add(show(FORM % ''))
    assert notes == [] and out['saved'] is False and '찾지 못했습니다' in out['reason']


def test_test_data_refuses_to_save_when_the_expense_form_changed(screen):
    show, notes = screen
    out = add(show(FORM % '' + KO_DIALOG % SAVE_INSIDE, DIRTY=1))
    assert out['saved'] is False and '바뀌었습니다' in out['reason']
    assert 'save-inside' not in notes and 'save-outside' not in notes
    assert out['leaving']['form_changed'] is True and out['leaving']['changed_fields'] == ['vendorName']


def test_test_data_refuses_when_the_result_is_not_unique(screen):
    show, notes = screen
    out = add(show(FORM % '' + KO_DIALOG % SAVE_INSIDE, OPTIONS=2))
    assert out['saved'] is False and '하나가 아닙니다(2건)' in out['reason'] and 'save-inside' not in notes


def test_remove_checks_only_that_row_then_removes_and_saves_inside_the_dialog(screen):
    show, notes = screen
    out = remove(show(FORM % '' + REMOVE_DIALOG % (ROW % 'Hong Gildong', REMOVE_BUTTON)))
    clicks = [n for n in notes if not n.startswith('input:')]          # 체크박스는 input 이벤트도 낸다
    assert clicks == ['check', 'remove', 'save-inside'] and out['saved'] is True and out['restored'] is True
    assert out['rows_on_reopen'] == 1 and out['attendeeCount_after_remove'] == 0 and 'save-outside' not in notes


def test_remove_refuses_when_the_table_is_not_that_one_row(screen):
    """다른 사람이 함께 있으면(예: 참석자 2명 든 경비) 아무것도 체크하지 않는다."""
    show, notes = screen
    out = remove(show(FORM % '' + REMOVE_DIALOG % (ROW % 'Hong Gildong' + ROW % 'Kim Chulsoo', REMOVE_BUTTON)))
    assert notes == [] and out['saved'] is False and out['restored'] is False and '2줄' in out['reason']


def test_remove_refuses_when_the_remove_button_is_outside_the_dialog(screen):
    show, notes = screen
    out = remove(show(FORM % REMOVE_BUTTON + REMOVE_DIALOG % (ROW % 'Hong Gildong', '')))
    assert 'remove' not in notes and 'save-inside' not in notes and out['saved'] is False
    assert 'sat-btn-remove-attendee' in out['reason']


# --- 일곱 번째 실측: 결과는 화면의 검색 응답(API 후보)으로 맞춘다 --------------------
POPOVER = POP_DIALOG % ('aria-controls="popover"', 'plain')


def test_option_is_matched_by_the_candidates_email(screen):
    """보이는 결과에 이름 토막이 없어도 후보의 메일 주소가 들어 있으면 그 사람이다."""
    show, notes = screen
    korean = dict(HONG, firstName='길동', lastName='홍')
    out = add(show(FORM % '' + KO_DIALOG % SAVE_INSIDE, people=[korean], TEXTS=['GH · Gildong.Hong@X.com']))
    assert out['saved'] is True and out['matching_options'] == 1 and out['page_search']['candidates'] == 1
    item = out['options_seen']['items'][0]
    assert item == {'where': 'panel', 'contains_email': True, 'contains_last': False, 'contains_first': False,
                    'length': len('GH · Gildong.Hong@X.com')}


def test_option_is_matched_by_name_tokens_in_reversed_order(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, TEXTS=['Hong, Gildong · Employee']))
    assert out['saved'] is True and out['matching_options'] == 1 and 'save-inside' in notes
    item = out['options_seen']['items'][0]
    assert item['where'] == 'popover' and item['contains_last'] and item['contains_first'] and not item['contains_email']


def test_two_options_with_the_same_name_are_refused(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, TEXTS=['Hong Gildong', 'Hong Gildong (Sales)']))
    assert out['saved'] is False and '하나가 아닙니다(2건)' in out['reason'] and 'save-inside' not in notes
    assert out['options_seen']['options'] == 2 and out['options_seen']['matched'] == 2


def test_options_in_a_linked_listbox_outside_the_popover(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=1, LINK=1))
    assert out['saved'] is True and out['matching_options'] == 1 and 'save-inside' in notes
    assert out['options_seen']['where'] == {'popover': 0, 'panel': 0, 'linked_listbox': 1}


# --- 여덟 번째 실측: 결과 목록이 aria 로 이어지지 않은 곳(body 끝 포털)에 그려졌다 -------------
def test_one_fresh_unlinked_list_with_one_match_is_picked(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=1))
    assert out['saved'] is True and out['matching_options'] == 1 and 'save-inside' in notes
    assert 'save-outside' not in notes and typed_into(notes) == ['popin']
    seen = out['options_seen']
    assert seen['unlinked_fresh'] == 1 and seen['options'] == 0 and seen['unlinked_verdict'] == 'accepted'
    assert seen['unlinked_lists'] == [{'role': 'listbox', 'tag': 'ul', 'options': 1, 'placement': 'body_portal',
                                       'body_child': True, 'under_form': False, 'hooks': [],
                                       'below_input': True, 'gap_px': seen['unlinked_lists'][0]['gap_px'],
                                       'items': [{'tag': 'li', 'role': 'option', 'matches_email': False,
                                                  'matches_name_tokens': True}]}]
    assert 0 <= seen['unlinked_lists'][0]['gap_px'] <= 300


def test_fresh_unlinked_list_is_matched_by_email_too(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=1, TEXTS=['GH · gh.long@x.com'],
                   people=[dict(HONG, emailAddress='gh.long@x.com')]))
    assert out['saved'] is True and out['options_seen']['unlinked_lists'][0]['items'] == [
        {'tag': 'li', 'role': 'option', 'matches_email': True, 'matches_name_tokens': False}]


@pytest.mark.parametrize('flags, verdict, reason', [
    ({'TEXTS': ['Kim Chulsoo']}, 'matches_0', '(0건)'),
    ({'TEXTS': ['Hong Gildong', 'Hong Gildong (Sales)']}, 'matches_2', '(0건)'),
    ({'OUTSIDE': 2}, 'lists_2', '(0건)'),
    ({'BLUR': 1}, 'focus_outside', '(0건)'),
    ({'FAR': 1}, 'not_below_input', '(0건)'),
    ({'ROWTAG': 'div', 'TEXTS': ['Hong Gildong', 'Hong Gildong (Sales)']}, 'matches_2', '(0건)'),
    ({'BOTH': 1}, 'linked_present', '(0건)'),
])
def test_fresh_unlinked_list_is_refused_unless_everything_is_unique(screen, flags, verdict, reason):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, **dict({'OUTSIDE': 1}, **flags)))
    assert out['saved'] is False and reason in out['reason']
    assert 'save-inside' not in notes and 'save-outside' not in notes and out['options_seen']['unlinked_verdict'] == verdict
    assert not any(n.startswith('pick') for n in notes)


@pytest.mark.parametrize('tag', ['div', 'button', 'li'])
def test_fresh_unlinked_rows_without_role_option_are_matched_by_text(screen, tag):
    """실측: 이름을 치면 검색창 바로 밑에 그 사람이 뜬다. 줄에 role 이 없어도 글자로 맞춰 그 한 줄을 누른다."""
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=1, ROWTAG=tag, TEXTS=['Hong Gildong · gildong.hong@x.com', 'Kim Chulsoo']))
    assert out['saved'] is True and out['matching_options'] == 1 and 'save-inside' in notes
    seen = out['options_seen']
    assert seen['unlinked_verdict'] == 'accepted' and seen['unlinked_fresh'] == 2
    one = seen['unlinked_lists'][0]
    assert one['role'] is None and one['tag'] == 'div' and one['placement'] == 'body_portal' and one['below_input']
    assert [x['matches_name_tokens'] for x in one['items']] == [True, False] and one['items'][0]['tag'] == tag


def test_unlinked_list_that_existed_before_typing_is_not_fresh(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=1, PRE=1))
    assert out['saved'] is False and '(0건)' in out['reason'] and 'save-inside' not in notes
    assert out['options_seen']['unlinked_fresh'] == 0 and out['options_seen']['unlinked_verdict'] == 'none'


def test_unlinked_diagnostic_keeps_no_option_text(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, OUTSIDE=2, TEXTS=['Hong Gildong', 'Kim Chulsoo']))
    shown = json.dumps(out, ensure_ascii=False)
    assert out['saved'] is False and 'Gildong' not in shown and 'Chulsoo' not in shown and 'gildong.hong@' not in shown


def test_diagnostic_keeps_no_option_text(screen):
    show, notes = screen
    out = add(show(FORM % '' + POPOVER, TEXTS=['Hong Gildong', 'Kim Chulsoo']))
    assert out['saved'] is True and out['options_seen']['matched'] == 1
    shown = json.dumps(out, ensure_ascii=False)
    assert 'Gildong' not in shown and 'Chulsoo' not in shown and 'gildong.hong@' not in shown


def test_search_response_with_two_unpickable_candidates_is_refused(screen):
    show, notes = screen
    other = dict(HONG, atnKey='L' * 20, emailAddress='gildong.hong2@x.com')
    out = add(show(FORM % '' + POPOVER, people=[dict(HONG, emailAddress='gh@x.com'), other]))
    assert out['saved'] is False and '후보 2명' in out['reason'] and notes.count('save-inside') == 0


# --- 아홉 번째 실측: 참석자 창과 경비 폼이 같은 전체 화면 덮개 안에 있다 -----------------------
# 결과 목록(ul role=listbox, li role=option 1개)은 덮개 안(body 바로 밑이 아님)에, 검색창 12px 밑에 그려졌다.
# 덮개가 경비 폼 칸도 품고 있어서 '폼 칸을 품은 조상'으로 보던 규칙이 under_form 으로 거절했다.
def overlay(inner: str) -> str:
    return ('<div role="dialog" data-nuiexp="full-page-busyIndicator-content">'
            '<div data-nuiexp="full-page-overlay-content" id="fpo">' + inner + '</div></div>')


def test_run9_list_inside_the_full_page_overlay_is_accepted(screen):
    show, notes = screen
    out = add(show(overlay(FORM % '' + POPOVER), OUTSIDE=1, INTO='fpo',
                   TEXTS=['Hong, Gildong · gildong.hong@x.com']))
    assert out['saved'] is True and out['matching_options'] == 1 and 'save-inside' in notes
    assert 'save-outside' not in notes and typed_into(notes) == ['popin']
    one = out['options_seen']['unlinked_lists'][0]
    assert out['options_seen']['unlinked_verdict'] == 'accepted' and out['options_seen']['focus_in_dialog'] is True
    assert one['under_form'] is False and one['placement'] == 'other_dialog' and one['body_child'] is False
    assert one['hooks'] == ['full-page-overlay-content', 'full-page-busyIndicator-content']   # 실측 그대로
    assert one['below_input'] is True and 0 <= one['gap_px'] <= 300
    assert one['items'] == [{'tag': 'li', 'role': 'option', 'matches_email': True, 'matches_name_tokens': True}]


def test_run9_shape_with_the_attendee_dialog_outside_the_overlay_is_accepted_too(screen):
    show, notes = screen
    out = add(show(overlay(FORM % '') + POPOVER, OUTSIDE=1, INTO='fpo'))
    assert out['saved'] is True and out['options_seen']['unlinked_verdict'] == 'accepted'


@pytest.mark.parametrize('body, into', [
    (overlay((FORM % '<div id="inform"></div>') + POPOVER), 'inform'),        # 경비 폼 틀 안
    (overlay(FORM % '' + '<div data-nuiexp="field-custom14" id="inform"></div>' + POPOVER), 'inform'),  # 칸 틀 밑
    (overlay(FORM % '' + '<form id="inform"></form>' + POPOVER), 'inform'),
])
def test_list_inside_the_expense_form_is_still_refused(screen, body, into):
    show, notes = screen
    out = add(show(body, OUTSIDE=1, INTO=into))
    assert out['saved'] is False and out['options_seen']['unlinked_verdict'] == 'under_form'
    assert out['options_seen']['unlinked_lists'][0]['under_form'] is True
    assert 'save-inside' not in notes and 'save-outside' not in notes and not any(n.startswith('pick') for n in notes)


# --- 열 번째 실측: 사람을 고르면 경비 폼의 (이름 없는) 칸이 바뀌었다 - 참석자 칸만 봐준다 -----------------
ATT_WRAP = '<div data-nuiexp="field-attendees"><div><input type="text" class="att-count" value="0"></div></div>'
ATT_OWN = '<input type="text" class="att-own" aria-label="참석자 수" value="0">'
PLAIN = '<div data-nuiexp="field-custom14"><input type="text" class="plain" value="0"></div>'


@pytest.mark.parametrize('slot, change, rule', [
    (ATT_WRAP, ['.att-count'], 'attendee_field'),
    (ATT_OWN, ['.att-own'], 'attendee_named'),
    (ATT_WRAP + ATT_OWN, ['.att-count', '.att-own'], None),
])
def test_attendee_field_change_is_tolerated_and_recorded(screen, slot, change, rule):
    show, notes = screen
    out = add(show(FORM % slot + KO_DIALOG % SAVE_INSIDE, CHANGE=change))
    assert out['saved'] is True and 'save-inside' in notes and 'save-outside' not in notes
    seen = out['form_change']
    assert seen['tolerated'] is True and len(seen['fields']) == len(change)
    assert seen['rules'] == ([rule] if rule else ['attendee_field', 'attendee_named'])
    one = seen['fields'][0]
    assert one['field'] == '(이름 없는 칸)' and one['tag'] == 'input' and one['has_name'] is False
    assert one['in_attendees_dialog'] is False and one['found'] is True


def test_attendee_field_change_diagnostic_shape(screen):
    show, notes = screen
    out = add(show(FORM % ATT_WRAP + KO_DIALOG % SAVE_INSIDE, CHANGE=['.att-count']))
    assert out['form_change']['fields'] == [{
        'field': '(이름 없는 칸)', 'found': True, 'tag': 'input', 'type': 'text', 'role': None, 'has_name': False,
        'has_id': False, 'hook': None, 'ancestor_hooks': ['field-attendees'], 'field_hook': 'field-attendees',
        'in_attendees_dialog': False, 'attendee_named': False, 'attendee_field': True,
        'tolerated_by': 'attendee_field'}]


@pytest.mark.parametrize('slot, change', [
    (PLAIN, ['.plain']),                                # 참석자 단서가 없는 칸(칸 틀은 다른 것)
    ('<input type="text" class="bare">', ['.bare']),    # 이름도 훅도 없는 칸
    (ATT_WRAP + PLAIN, ['.att-count', '.plain']),       # 참석자 칸과 함께 다른 칸도 바뀌었다
])
def test_other_field_change_still_refuses_to_save(screen, slot, change):
    show, notes = screen
    out = add(show(FORM % slot + KO_DIALOG % SAVE_INSIDE, CHANGE=change))
    assert out['saved'] is False and '상관없는 칸' in out['reason']
    assert 'save-inside' not in notes and 'save-outside' not in notes
    assert out['form_change']['tolerated'] is False
    assert any(f['tolerated_by'] is None for f in out['form_change']['fields'])
    assert out['leaving']['form_changed'] is True and out['leaving']['changed_detail']


def test_inserted_fields_do_not_shift_unnamed_keys(screen):
    """자리 번호로 부르던 때는 앞에 칸이 하나 끼어들면 이름 없는 칸들이 서로 견줘져 '바뀌었다'가 됐다."""
    show, notes = screen
    survey = show(FORM % ('<input type="text" class="a" value="x"><input type="text" class="b" value="y">')
                  + KO_DIALOG % SAVE_INSIDE)
    survey.page.goto(URL)
    survey.form_before = survey._js(s.FORM_VALUES_JS)
    survey.page.evaluate("() => document.querySelector('.side-panel__side').insertAdjacentHTML('afterbegin',"
                         " '<input type=\"text\" value=\"new\">')")
    assert survey.form_change_check() == {'changed': [], 'ok': True, 'rules': []}


def test_change_inside_the_attendee_dialog_is_tolerated():
    """창 안 칸은 폼 값 읽기에서 빠지지만, 그래도 잡혔다면 그 규칙으로 봐준다(가짜 화면)."""
    survey = s.Survey(None, URL, None, {})
    survey.form_before = {'#1': '0', 'vendorName': 'ACME'}
    answers = {s.FORM_VALUES_JS: {'#1': '1', 'vendorName': 'ACME'},
               s.FIELD_INFO_JS: [{'found': True, 'in_attendees_dialog': True, 'attendee_named': False,
                                  'attendee_field': False}]}
    survey._js = lambda script, arg=None: answers.get(script)
    check = survey.form_change_check()
    assert check['ok'] is True and check['rules'] == ['inside_attendees_dialog']
    answers[s.FIELD_INFO_JS] = None                     # 칸이 무엇인지 못 읽으면 봐주지 않는다
    assert survey.form_change_check()['ok'] is False
