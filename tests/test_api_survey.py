"""Concur API 조사: 쓰지 않고, 값을 남기지 않는다."""
import inspect
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import itertools

import pytest

from src import api_survey as s
from src import api_survey_testdata as td
from src import concur_graphql as gq
from src import console


def test_survey_never_writes():
    source = Path(s.__file__).read_text(encoding='utf-8')
    assert 'mutation' not in source.split('"""', 2)[2]          # 설명문 밖에 쓰기 작전이 없다
    for name in ('save_fields', 'attach_receipt', 'save_attendees', 'itemize', 'create_mileage', '_write'):
        assert f'gq.{name}' not in source


def test_shape_hides_values_and_shows_relations():
    known = {'userId': 'U' * 40, 'expenseId': 'ABCDEF0123456789ABCD'}
    out = s.shape({'forEmpKey': 'U' * 40, 'name': '홍길동', 'mail': 'a@b.com', 'amount': 48210,
                   'day': '2026-11-20', 'eid': 'ABCDEF0123456789ABCD', 'list': [1, 2]}, known)
    text = json.dumps(out, ensure_ascii=False)
    assert out['forEmpKey'] == '=userId' and out['eid'] == '=expenseId'
    assert '홍길동' not in text and 'a@b.com' not in text and '48210' not in text
    assert out['mail'] == 'str:email' and out['day'] == 'str:date-iso' and out['amount'] == 'int'


def test_error_text_is_scrubbed():
    text = s._clean_error(Exception('bad key 0123456789ABCDEF0123 for kim@x.com amount 48210'))
    assert '0123456789ABCDEF' not in text and 'kim@x.com' not in text and '48210' not in text


def test_slip_match_reports_relation_only():
    slips = [SimpleNamespace(amount=48210, when=date(2026, 11, 20)),
             SimpleNamespace(amount=9000, when=date(2026, 11, 21))]
    assert s.Survey._slip_match(slips, '2026-11-21', 48210) == '금액·날짜(±1일) 일치 1건'
    assert s.Survey._slip_match(slips, '2026-11-25', 48210) == '금액만 일치(날짜 다름)'
    assert s.Survey._slip_match(slips, '2026-11-25', 1) == '일치 없음'


def test_entries_summary_with_fake_api(monkeypatch, tmp_path):
    page = SimpleNamespace(context=None, url='https://eu2.concursolutions.com/nui/expense/reports/R1')
    survey = s.Survey(page, page.url, None, {})
    survey.vars = {'userId': 'U1', 'reportId': 'R1', 'contextRole': 'TRAVELER'}
    survey.ok_fields = ['postedAmount { value currencyCode }', 'attendeeCount']
    entries = [
        {'expenseId': 'P1', 'summary': {'transactionAmount': {'value': 300, 'currencyCode': 'THB'},
                                        'postedAmount': {'value': 11000, 'currencyCode': 'KRW'},
                                        'transactionDate': '2026-11-20', 'expenseType': {'code': 'X', 'name': '식대'},
                                        'vendor': {'description': ''}, 'attendeeCount': 2,
                                        'meta': {'hasItemizations': True}}},
        {'expenseId': 'C1', 'summary': {'parentExpenseId': 'P1', 'transactionAmount': {'value': 300, 'currencyCode': 'THB'}}},
    ]
    monkeypatch.setattr(gq, 'call', lambda ctx, name, q, v: {'reportEntriesDetails': {'reportId': 'R1', 'entries': entries}})
    out = survey.entries_summary()
    assert out['foreign'][0]['postedAmount']['currencyCode'] == 'KRW'
    assert out['blank_vendor'] == 1 and out['itemized'][0]['children'] == 1
    assert '11000' not in json.dumps(out)


def test_survey_is_separate_from_the_program_window():
    """일반 사용자는 run.bat(프로그램 창)만 쓴다. 조사는 survey.bat 으로만 돈다."""
    from src.qt import main_window
    assert 'api_survey' not in inspect.getsource(main_window)
    bat = Path('survey.bat').read_text(encoding='ascii')
    assert '-m src.api_survey' in bat and 'src.qt' not in bat


def entry(eid, code, name, count=0, currency='KRW', value=5000, **meta):
    return {'expenseId': eid, 'summary': {
        'transactionAmount': {'value': value, 'currencyCode': currency}, 'transactionDate': '2026-11-20',
        'expenseType': {'code': code, 'name': name}, 'vendor': {'description': 'X'},
        'attendeeCount': count, 'meta': meta}}


def flat(*rows):
    return [dict(r['summary'], expenseId=r['expenseId']) for r in rows]


def test_picks_expense_with_attendees_first_then_meal_in_either_language():
    """2026-12-10 실측: 영어 계정은 MEALS · Individual Meals 로 온다. 한글만 찾아서 못 골랐다."""
    parking, meal = entry('P', 'OTHER', 'Parking'), entry('M', 'MEALS', 'Individual Meals')
    picked, rule = s.pick_attendee_expense(flat(parking, meal))
    assert picked['expenseId'] == 'M' and '식음료 유형' in rule
    for code, name in (('01182', 'Internal'), ('X', '내부 직원간 식음료'), ('X', 'Business MEAL - staff')):
        assert s.pick_attendee_expense(flat(parking, entry('K', code, name)))[0]['expenseId'] == 'K'
    # 참석자가 이미 있는 경비가 식음료보다 먼저다 (attendeeCount>0 또는 meta.hasAttendees)
    picked, rule = s.pick_attendee_expense(flat(meal, entry('A', 'OTHER', 'Gift', count=2)))
    assert picked['expenseId'] == 'A' and '참석자 있음' in rule
    assert s.pick_attendee_expense(flat(meal, entry('H', 'OTHER', 'Gift', hasAttendees=True)))[0]['expenseId'] == 'H'
    # 명세 자식 행은 고르지 않는다
    child = dict(flat(entry('C', 'MEALS', 'Individual Meals', count=3))[0], parentExpenseId='P')
    assert s.pick_attendee_expense([child])[0] is None
    picked, reason = s.pick_attendee_expense(flat(parking))
    assert picked is None and '없습니다' in reason


def test_captured_document_keeps_schema_and_drops_literals():
    doc = ('query Find($terms: String!, $n: Int = 25) {\n'
           '  search(terms: $terms, owner: "kim@x.com", limit: 48210, rate: -1.5e3, note: """홍길동\n 010-1234""") {\n'
           '    custom13 amount1 atnKey # 홍길동 48210\n  }\n}')
    out = s.strip_literals(doc)
    for secret in ('kim@x.com', '48210', '홍길동', '1234', '25', '1.5'):
        assert secret not in out
    for kept in ('query Find($terms: String!, $n: Int = 0)', 'custom13', 'amount1', 'atnKey', 'owner: "<str>"'):
        assert kept in out
    assert s.strip_literals(None) is None
    assert s._is_read(doc) and not s._is_read(doc.replace('query', 'mut' + 'ation', 1))


URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
PAGE_SEARCH = ('query GetAttendeesByPredictiveSearch($searchTerms: String!, $loginId: String = "boss@x.com") {\n'
               '  attendeesByPredictiveSearch(searchTerms: $searchTerms, loginId: $loginId, max: 25) {\n'
               '    attendees { atnKey firstName lastName emailAddress }\n  }\n}')
EXISTING = 'query GetExpenseAttendees($entryId: ID!) { expenseAttendees(entryId: $entryId) { atnKey firstName } }'
REPORT_PAGE_DOC = 'query GetReportPageData($reportId: String) { report(reportId: $reportId) { reportDetails { meta { isSubmitted } approvalStatus } } }'
SAVE_DOC = 'mut' + 'ation SaveExpenseAttendees($params: P!) { saveAttendees(params: $params) { status } }'
PERSON = {'atnKey': 'K' * 20, 'firstName': 'Gildong', 'lastName': 'Hong', 'emailAddress': 'gildong.hong@x.com'}
BOX = {'selector': '[data-auto-attendee-panel="1"] [data-auto-target="1"]', 'how': '라벨이 이름·이메일 검색',
       'input': True, 'panel': 'attendee', 'title': '참석자'}
FOUND = {'found': True, 'route': '주소(modal=attendees)', 'panel': 'attendee', 'title': '참석자', 'how': BOX['how']}


class Concur:
    """가짜 Concur: 화면(page)과 API(call, request.post)가 같은 상태를 본다."""

    def __init__(self, monkeypatch, rows, our_search_works=True, search_box=BOX, submitted=False):
        self.rows, self.our_search_works = list(rows), our_search_works
        self.submitted, self.page_says_submitted = submitted, None      # None: 우리 질의가 거부된다
        self.search_name, self.search_doc = 'GetAttendeesByPredictiveSearch', PAGE_SEARCH
        self.link_mode = lambda expense_id: 'HIDDEN'                # 실측: 모든 유형이 HIDDEN 이다
        self.has_field = lambda expense_id: True                    # 폼에 attendees 칸이 있는가
        self.itemizations = None                                    # 숙박 명세 자식 행
        self.posts, self.clicked, self.typed, self.visited, self.handlers, self.keys = [], [], [], [], {}, []
        self.saved_attendee = self.option_picked = False
        self.current = None            # 지금 열린 경비
        self.table = self.ours = 0     # 열린 참석자 창의 표: 줄 수, 그중 넣은 그 사람
        self.checked = self.modal_gone = False
        self.ready = {}                # 버튼 셀렉터 -> 누를 수 있는가(없으면 True)
        self.where_clicked = []        # (경비, 셀렉터)
        self.context = SimpleNamespace(request=SimpleNamespace(post=self.post))
        self.url = URL
        self.keyboard = SimpleNamespace(press=self.keys.append)
        self.answers = {
            s.FIND_SEARCH_JS: lambda arg: search_box,
            s.FOCUS_OK_JS: lambda arg: search_box is not None,
            s.FORM_VALUES_JS: lambda arg: {'vendorName': 'X'},
            td.ROWS_IN_PANEL_JS: lambda arg: {'rows': self.table, 'matching': self.ours},
            td.OPTIONS_JS: lambda arg: {'matched': 1 if arg == PERSON else 0, 'options': 1},
            td.SELECT_OPTION_JS: lambda arg: 'OPTION',
            td.BUTTON_READY_JS: lambda arg: self.ready.get(arg, True),
            td.MODAL_GONE_JS: lambda arg: self.modal_gone,
            td.DIALOG_OK_JS: lambda arg: True,
            td.MARK_DIALOG_JS: lambda arg: True,
            td.PICK_ROW_JS: lambda arg: 'ROWBOX' if (self.table, self.ours) == (1, 1) else None,
            td.CHECKED_JS: lambda arg: {'checked': int(self.checked), 'matching': int(self.checked and self.ours == 1)},
        }
        monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
        monkeypatch.setattr(gq, 'call', self.call)
        monkeypatch.setattr(s.time, 'monotonic', itertools.count(0, 20).__next__)

    # --- 화면
    def on(self, name, fn):
        self.handlers[name] = fn

    def remove_listener(self, name, fn):
        self.handlers.pop(name, None)

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script, arg=None):
        answer = self.answers.get(script)
        return answer(arg) if answer else None

    def emit(self, url, payload, body):
        req = SimpleNamespace(url=url, post_data_json=payload,
                              headers={'Content-Type': 'application/json', 'CamelCase': 'Y', 'Cookie': 'session-secret'})
        if 'request' in self.handlers:
            self.handlers['request'](req)
            self.handlers['response'](SimpleNamespace(url=url, request=req, json=lambda: body))

    def row(self, expense_id):
        return next(r['summary'] for r in self.rows if r['expenseId'] == expense_id)

    def goto(self, url, **kw):
        self.visited.append(url)
        self.current = url.split('/expenses/')[1].split('?')[0] if '/expenses/' in url else None
        if 'modal=attendees' not in url:
            return
        count = self.row(self.current).get('attendeeCount') or 0
        self.table, self.ours = count, int(self.saved_attendee and self.current == 'B0' and count == 1)
        self.checked = self.modal_gone = False
        self.emit('https://eu2.concursolutions.com' + gq.LEGACY_PATH,
                  {'action': 'Attendee', 'method': 'GetAttendeeTypes', 'data': {}},
                  {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}]}})
        self.emit(gq.ENDPOINT, {'operationName': 'GetExpenseAttendees', 'query': EXISTING,
                                'variables': {'entryId': self.current}},
                  {'data': {'expenseAttendees': [PERSON] * count}})
        self.emit('https://eu2.concursolutions.com' + gq.LEGACY_PATH,
                  {'action': 'Attendee', 'method': 'GetAttendeesForProdCode', 'data': ['', 'Y', 4]},
                  {'attendee_GetAttendeesForProdCode': {'records': [PERSON] * count}})

    def click(self, selector):
        self.clicked.append(selector)
        self.where_clicked.append((self.current, selector))
        if selector == td.SAVE_IN_PANEL:
            self.saved_attendee = True
            self.modal_gone = True
            summary = self.row(self.current)
            summary['attendeeCount'], summary['meta']['hasAttendees'] = self.table, self.table > 0
            self.emit(gq.ENDPOINT, {'operationName': 'SaveExpenseAttendees', 'query': SAVE_DOC, 'variables': {
                'params': {'entryId': self.current, 'attendees': [{'atnKey': PERSON['atnKey'], 'transactionAmount': 5000}] * self.table}}},
                {'data': {'saveAttendees': {'status': 'OK'}}})
        elif selector == 'OPTION':
            self.option_picked = True
            self.table, self.ours = self.table + 1, self.ours + 1
        elif selector == 'ROWBOX':
            self.checked = True
        elif selector == td.REMOVE_IN_PANEL and self.checked:
            self.table, self.ours, self.checked = self.table - 1, 0, False

    def press(self, selector, key):
        assert selector == BOX['selector']                    # 확인된 창 안의 입력창에만

    def type(self, selector, text, delay=0):
        assert selector == BOX['selector']
        self.typed.append(text)
        variables = ({'searchTerms': text, 'loginId': 'boss@x.com'} if self.search_doc is PAGE_SEARCH else {'q': text})
        self.emit(gq.ENDPOINT, {'operationName': self.search_name, 'query': self.search_doc, 'variables': variables},
                  {'data': {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}})

    # --- API
    def call(self, ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry' and query == s.ENTRY_LODGING:
            if self.itemizations is None:
                raise gq.GraphQLError('GetExistingExpenseEntry 호출이 HTTP 400 를 받았습니다')
            return {'employee': {'expenseReport': {'entry': {'itemizations': self.itemizations, 'travel': {
                'hotelCheckinDate': '2026-11-20', 'hotelCheckoutDate': '2026-11-22'}}}}}
        if name == 'GetExpenseProviderData':
            return {'empKey': 'EMP0000000000001'}
        if name == 'GetExistingExpenseEntry':
            eid = variables['expenseIdAsID']
            fields = [
                {'id': 'comment', 'label': '코멘트', 'value': {'__typename': 'StringValue', 'stringValue': '비밀 코멘트'}},
                {'id': 'custom10', 'label': '숙박 위치', 'options': [{'id': '1', 'value': '국내'}]}]
            if self.has_field(eid):
                count = next((r['summary'].get('attendeeCount') for r in self.rows if r['expenseId'] == eid), 0)
                fields.append({'id': 'attendees', 'label': 'Attendees', 'control': 'TEXT_AREA', 'dataType': 'STRING',
                               'isRequired': True, 'value': {'__typename': 'StringValue', 'stringValue':
                                                             '; '.join(['Hong Gildong', 'Kim Chulsoo'][:count or 0])}})
            return {'existingExpenseForm': {'mainForm': {
                'attendeesLinkAccessMode': self.link_mode(eid), 'fields': fields}}}
        if name == 'GetAttendeesByPredictiveSearch':
            if query == gq.SEARCH_ATTENDEES and not self.our_search_works:
                raise gq.GraphQLError(f'{name} 호출이 HTTP 400 를 받았습니다 — An error occurred {variables["searchTerms"]}')
            return {'attendeesByPredictiveSearch': {'attendees': [PERSON]}}
        if name == 'FindPeople':
            return {'people': {'attendees': [PERSON]}}
        if name == 'GetReportPageData':
            return {'report': {'reportDetails': {'meta': {'isSubmitted': self.page_says_submitted}, 'approvalStatus': 'A_NOTF'}}}
        if name == 'SurveyReportPage':
            details = {'id': 'D'}
            if 'isSubmitted' in query:
                if self.submitted is None:
                    raise gq.GraphQLError('SurveyReportPage 호출이 HTTP 400 를 받았습니다')
                details['meta'] = {'isSubmitted': self.submitted}
            if 'approvalStatus' in query:
                details['approvalStatus'] = 'A_NOTF'
            if 'expenseTypes' in query:
                details['expenseTypes'] = [{'name': 'Individual Meals', 'shouldAddUserAsDefaultAttendee': True,
                                            'allowEditAttendeeAmount': False, 'allowEditAttendeeCount': False,
                                            'shouldDisplayAttendeeAmounts': True}]
            return {'employee': {'expenseReport': {'reportId': 'R1', 'reportDetails': details}}}
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': self.rows}}

    def post(self, url, **kw):
        self.posts.append((url, kw))
        data = kw.get('data') or {}
        if url.endswith(gq.LEGACY_PATH):
            if data.get('method') == 'GetAttendeesForProdCode':      # 화면이 보낸 모양 그대로 다시 물었을 때
                count = self.row('B0').get('attendeeCount') or 0 if any(r['expenseId'] == 'B0' for r in self.rows) else 0
                return SimpleNamespace(ok=True, json=lambda: {'attendee_GetAttendeesForProdCode': {'records': [PERSON] * count}})
            return SimpleNamespace(ok=True, json=lambda: {'attendee_GetAttendeeTypes': {'records': [
                {'atnTypeKey': 3, 'atnTypeCode': 'BUSGUEST', 'isIncluded': 'Y', 'isPublic': 'Y', 'permitAdds': 'N',
                 'systemRecord': 'N', 'name': 'Business Guest'}]}})
        body = {'data': {}}
        return SimpleNamespace(ok=True, json=lambda: body)

    def writes(self):
        return [kw['data'] for url, kw in self.posts if url == gq.ENDPOINT]


SECRETS = ('비밀 코멘트', 'gildong', 'Gildong', 'Hong', 'boss@x.com', 'session-secret', 'K' * 20, '5000', '4300')


def run(page, cfg=None):
    out = s.Survey(page, page.url, None, {'attendee_default': 'gildong.hong@x.com'} if cfg is None else cfg).run()
    text = json.dumps(out, ensure_ascii=False)
    assert {k: v for k, v in out.items() if isinstance(v, dict) and 'error' in v} == {}
    for secret in SECRETS:
        assert secret not in text
    return out


def test_full_run_against_fake_concur(monkeypatch):
    """모든 절이 예외 없이 도는지(가짜 Concur). 실제 응답 모양은 회사 PC에서 확인한다."""
    page = Concur(monkeypatch, [entry('M1', '01182', '내부 직원간 식음료', count=1)])
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    assert out['forms']['01182 · 내부 직원간 식음료']['showAttendeeField=True'][1]['option_labels'] == ['국내']
    assert out['attendee_search']['people'][0]['picked_uniquely'] is True
    screen = out['attendee_screen_calls']
    assert screen['expense']['picked_by'] == '참석자 있음 + 폼에 참석자 칸 있음'
    assert screen['attendees_field_by_type'] == {'01182 · 내부 직원간 식음료': True}
    assert page.typed == ['gildong.hong'] and td.SAVE_IN_PANEL not in page.clicked    # 치기만 하고 저장하지 않는다
    assert page.visited[-1] == URL
    box = dict(screen['search_box'])
    assert '저장을 누르지 않았습니다' in box.pop('save_call')
    assert box.pop('hooks_on_page') is None and box.pop('rows_shown') is None    # 가짜 화면에는 훅이 없다
    assert box == dict(FOUND, typed=True, search_request_seen=True)
    assert screen['leaving'] == {'form_changed': False, 'unsaved_prompt': False, 'browser_asked_on_leave': []}
    assert page.keys == ['Escape', 'Escape']                            # 친 뒤에는 Escape 로 닫고 나온다
    calls = {c['call']: c for c in screen['calls']}
    assert calls['Attendee.GetAttendeeTypes']['switch_headers']['camelcase'] == 'Y'      # 구형 라우터는 전과 같이
    search = calls['GetAttendeesByPredictiveSearch']
    assert search['phase'] == 'search' and search['is_search'] and search['same_endpoint_as_ours']
    assert search['variables'] == {'searchTerms': '=searchTerm', 'loginId': 'str:email'}
    assert 'cookie' in search['header_names']                                            # 이름만. 값은 없다
    assert search['response']['data']['attendeesByPredictiveSearch']['attendees']['[n]'] == 1
    assert screen['documents']['GetAttendeesByPredictiveSearch'] == s.strip_literals(PAGE_SEARCH)
    assert '$loginId: String = "<str>"' in screen['documents']['GetAttendeesByPredictiveSearch']
    # 창을 열 때 이미 들어간 참석자를 읽는 호출
    assert calls['GetExpenseAttendees']['phase'] == 'open' and calls['GetExpenseAttendees']['variables'] == {'entryId': '=expenseId'}
    assert screen['attendee_calls_on_open'] == ['Attendee.GetAttendeeTypes', 'Attendee.GetAttendeesForProdCode', 'GetExpenseAttendees']
    variants = out['attendee_search_variants']
    assert variants['our_saved_query']['ok'] and variants['our_saved_query']['type_keys'] == 1
    resent = variants['page_request_resent']
    assert resent['same_type_keys'] == {'ok': True, 'candidates': 1, 'picked_uniquely': True}      # 결과 수만
    assert resent['all_GetAttendeeTypes_keys'] == {'type_keys': 1, 'ok': True, 'candidates': 1, 'picked_uniquely': True}
    assert resent['document_differs_from_ours'] and resent['variable_names'] == ['loginId', 'searchTerms']
    assert out['attendee_types']['type_records'] == [{'atnTypeKey': 3, 'atnTypeCode': 'BUSGUEST', 'isIncluded': 'Y',
                                                     'isPublic': 'Y', 'permitAdds': 'N', 'systemRecord': 'N',
                                                     'name': 'Business Guest'}]
    assert 'skipped' in out['test_data'] and page.writes() == []


def test_our_search_error_is_recorded_and_page_document_is_resent(monkeypatch):
    """2026-12-10 실측: 우리 문서는 HTTP 400. 화면이 보낸 문서로 다시 물으면 되는지 본다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)], our_search_works=False)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    assert 'HTTP 400' in out['attendee_search']['people'][0]['error']
    ours = out['attendee_search_variants']['our_saved_query']
    assert ours['ok'] is False and 'An error occurred' in ours['error'] and '<term>' in ours['error']
    assert out['attendee_search_variants']['page_request_resent']['same_type_keys']['ok'] is True


def test_screen_calls_survive_when_search_box_is_missing(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')], search_box=None)
    page.answers[s.SCREEN_DUMP_JS] = lambda arg: {'dialogs': [], 'expenseFormVisible': True, 'hooks': []}
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page, {})                                     # 기본 참석자도 없다 -> 'ki'
    screen = out['attendee_screen_calls']
    assert screen['search_term'] == '기본값(ki)' and page.typed == []
    assert screen['search_box'] == {'found': False, 'hooks_on_page': None, 'url_route': '참석자 창이 열리지 않았습니다', 'openers_tried': [],
                                    'screen': {'dialogs': [], 'expenseFormVisible': True, 'hooks': []}}
    assert page.keys == [] and page.clicked == []           # 아무것도 누르지도 치지도 않았다
    assert [c['call'] for c in screen['calls']] == ['Attendee.GetAttendeeTypes', 'GetExpenseAttendees', 'Attendee.GetAttendeesForProdCode']
    assert 'skipped' in out['attendee_search_variants']['page_request_resent']
    assert out['test_data']['attendee']['ready'] is False and out['test_data']['attendee']['candidates'] == 0


def test_no_screen_route_when_no_form_has_an_attendees_field(monkeypatch, capsys):
    """참석자 칸이 없는 유형에는 넣을 자리가 없다. 그런 경비뿐이면 화면을 열지 않고 준비 순서를 알려 준다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking')])
    page.has_field = lambda expense_id: False
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물을 것이 없다'))
    out = run(page)
    screen = out['attendee_screen_calls']
    assert screen['skipped'] == s.NO_ATTENDEE_FIELD and screen['manual_steps'] == list(s.PREP_STEPS)
    assert screen['attendees_field_by_type'] == {'MEALS · Individual Meals': False, 'OTHER · Parking': False}
    assert not any('/expenses/' in url for url in page.visited) and page.clicked == [] and page.typed == []
    assert 'Business Meals (Staff Only) (taxable)' in capsys.readouterr().out
    attendee = out['test_data']['attendee']
    assert attendee['ready'] is False and attendee['reason'] == td.NO_TARGET and page.writes() == []


def test_picks_the_expense_whose_form_has_an_attendees_field_even_when_link_mode_is_hidden(monkeypatch):
    """네 번째 실측: 참석자가 2명 든 Business Meals 도 attendeesLinkAccessMode 는 HIDDEN 이었다.
    고르는 기준은 폼의 attendees 칸이다. 그 칸의 값이 어떤 꼴인지도 남긴다(글자는 남기지 않는다)."""
    rows = [entry('M1', 'MEALS', 'Individual Meals'), entry('P1', 'OTHER', 'Parking'),
            entry('B1', 'BMEAL', 'Business Meals (Staff Only) (taxable)', count=2, hasAttendees=True)]
    page = Concur(monkeypatch, rows)
    page.has_field = lambda expense_id: expense_id == 'B1'
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = run(page)
    screen = out['attendee_screen_calls']
    assert screen['expense']['type'] == 'BMEAL · Business Meals (Staff Only) (taxable)'
    assert screen['expense']['picked_by'] == '참석자 있음 + 폼에 참석자 칸 있음'
    assert [u for u in page.visited if '/expenses/' in u] == [URL + '/expenses/B1?modal=attendees&context=entry']
    forms = out['forms']
    assert forms['OTHER · Parking']['has_attendees_field'] is False
    meal = forms['BMEAL · Business Meals (Staff Only) (taxable)']
    assert meal['has_attendees_field'] is True and meal['attendeesLinkAccessMode'] == 'HIDDEN'
    field = meal['attendees_field']
    assert field['control'] == 'TEXT_AREA' and field['isRequired'] is True and field['position'] == 3
    assert field['value_type'] == 'StringValue' and field['kind'] == '글자(이름일 수 있음)'
    assert field['parts'] == {'lines': 1, 'comma': 1, 'semicolon': 2} and field['parts_equal_attendeeCount'] == ['semicolon']


def test_form_that_cannot_be_read_is_not_picked(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')])
    real = page.call

    def call(ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry':
            raise gq.GraphQLError('GetExistingExpenseEntry 호출이 HTTP 400 를 받았습니다')
        return real(ctx, name, query, variables)
    monkeypatch.setattr(gq, 'call', call)
    out = run(page)
    assert out['attendee_screen_calls']['attendees_field_by_type'] == {'MEALS · Individual Meals': None}
    assert not any('/expenses/' in url for url in page.visited)


def test_lodging_children_are_read_from_the_entry_not_the_list(monkeypatch):
    """실측: 2박으로 나눈 Hotel 이 목록에서는 children 0 이었다. 상세 질의의 entry.itemizations 로 읽는다."""
    hotel = entry('H1', 'LODNG', 'Hotel', value=200000, hasItemizations=True)
    page = Concur(monkeypatch, [hotel])
    page.has_field = lambda expense_id: False
    night = {'id': 'C', 'transactionDate': '2026-11-20', 'attendeeCount': 0,
             'transactionAmount': {'value': 100000, 'currencyCode': 'KRW'}, 'expenseType': {'code': 'ROOM', 'name': 'Room Rate'}}
    page.itemizations = [night, dict(night, transactionDate='2026-11-21')]
    out = run(page)
    assert out['entries']['itemized'][0]['children'] == 0                # 목록은 자식 행을 주지 않는다
    one = out['lodging']['hotels'][0]
    assert one['probes'] == {'화면 문서의 부분(entry.travel·itemizations)': 'ok'}
    assert one['itemizations'] == 2 and one['nights'] == 2 and one['children_equal_nights'] is True
    assert one['children_sum_equals_parent'] is True and one['children_equal_nightly_split'] is True
    assert one['child_types'] == ['Room Rate']
    assert one['dates'] == {'hotelCheckinDate': 'str:date-iso', 'hotelCheckoutDate': 'str:date-iso'}
    assert one['option_labels']['custom10'] == ['국내'] and one['configured_labels_missing_in_form']['custom10'] == ['해외']
    assert '100000' not in json.dumps(out) and '200000' not in json.dumps(out)
    page.itemizations = None                                             # 선택 모양이 틀려 거부되면 그렇다고 남긴다
    one = run(page)['lodging']['hotels'][0]
    assert one['itemizations'] == '읽지 못함' and one['probes']['화면 문서의 부분(entry.travel·itemizations)'].startswith('error')


# --- 2026-12-10 조사 결과에서 나온 것 ---------------------------------------------

def test_report_page_records_status_and_attendee_settings(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    out = run(page)
    report = out['report_page']
    assert report['status']['state'] == 'unsubmitted' and report['status']['isSubmitted'] is False
    assert report['status']['approvalStatusValue'] == 'A_NOTF'             # 개인 자료가 아닌 짧은 코드는 그대로
    assert report['expense_types']['Individual Meals'] == {
        'shouldAddUserAsDefaultAttendee': True, 'allowEditAttendeeAmount': False,
        'allowEditAttendeeCount': False, 'shouldDisplayAttendeeAmounts': True}
    assert out['forms']['MEALS · Individual Meals']['attendeesLinkAccessMode'] == 'HIDDEN'   # 기록만 한다


def test_report_state_falls_back_to_the_page_document(monkeypatch):
    """우리 질의가 거부되면 화면이 보낸 GetReportPageData 를 그대로 다시 보내 읽는다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals')], submitted=None)
    survey = s.Survey(page, page.url, None, {})
    survey.vars = {'userId': 'U1', 'reportId': 'R1', 'contextRole': 'TRAVELER'}
    assert survey.report_state()['state'] == 'unknown'                     # 아직 화면 문서를 못 잡았다
    survey.page_reads['GetReportPageData'] = {'operationName': 'GetReportPageData', 'query': REPORT_PAGE_DOC,
                                              'variables': {'reportId': 'R1'}}
    page.page_says_submitted = False
    state = survey.report_state()
    assert state['state'] == 'unsubmitted' and 'GetReportPageData' in state['source']
    page.page_says_submitted = True
    assert survey.report_state()['state'] == 'submitted'


def test_legacy_answer_without_fixjson_is_read_loosely(monkeypatch):
    """실측: 스위치 헤더 없이 부른 한 가지가 'Expecting property name enclosed in double quotes' 로 죽었다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    real = page.post

    def post(url, **kw):
        if url.endswith(gq.LEGACY_PATH) and 'fixjson' not in kw['headers']:
            def strict():
                raise ValueError('Expecting property name enclosed in double quotes')
            return SimpleNamespace(ok=True, json=strict, text=lambda: "{Attendee_GetAttendeeTypes:{records:null}}")
        return real(url, **kw)
    page.context.request.post = post
    types = run(page)['attendee_types']
    assert types['스위치 헤더 없음 · data 비움'] == {'records': 'null', 'top_keys': ['Attendee_GetAttendeeTypes'],
                                              'strict_json': False}
    assert types['empKey'] == 'str:len9-32'                                # 값은 남기지 않는다
    assert types['x-nui 없이(화면 방식) · forEmpKey=empKey']['records'] == 1   # 화면이 부르는 방식도 시험한다
    assert types['스위치 헤더 있음 · data 비움'] == {'records': 1, 'top_keys': ['attendee_GetAttendeeTypes'],
                                              'strict_json': True}
    assert s._loose_json('not json at all') is None


def test_search_request_is_recognised_by_the_typed_term_not_only_by_name(monkeypatch):
    """실제 참석자 창의 검색이 다른 이름일 수 있다. 친 글자를 실은 읽기 질의면 검색으로 본다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    page.search_name, page.search_doc = 'FindPeople', 'query FindPeople($q: String!) { people(q: $q) { attendees { atnKey emailAddress } } }'
    out = run(page)
    calls = {c['call']: c for c in out['attendee_screen_calls']['calls']}
    assert calls['FindPeople']['is_search'] and calls['FindPeople']['variables'] == {'q': '=searchTerm'}
    assert out['attendee_screen_calls']['calls_after_typing'] == ['FindPeople']
    assert out['attendee_search_variants']['page_request_resent']['same_type_keys']['ok'] is True


def test_positional_legacy_args_and_type_key_relations_are_recorded(monkeypatch):
    """다섯 번째 실측: 창을 열 때 Attendee.GetAttendeesForProdCode(자리 인자 23개)로 이미 든 참석자를 읽는다.
    자리마다 무엇인지(형·길이·아는 ID 와 같은가)와, 최근 참석자에 넘긴 유형 키가 어디서 오는지 남긴다."""
    page = Concur(monkeypatch, [entry('M1', 'BMEAL', 'Business Meals', count=1)])
    real = page.goto

    def goto(url, **kw):
        real(url, **kw)
        if 'modal=attendees' not in url:
            return
        legacy = 'https://eu2.concursolutions.com' + gq.LEGACY_PATH
        page.emit(gq.ENDPOINT, {'operationName': 'GetAttendeesMeta', 'query': 'query GetAttendeesMeta($expenseId: ID!) { meta(expenseId: $expenseId) { rpeKey crnKey } }',
                                'variables': {'expenseId': 'M1'}}, {'data': {'meta': {'rpeKey': 'RPE0000000000001', 'crnKey': 87}}})
        page.emit(gq.ENDPOINT, {'operationName': 'GetExpenseProviderData', 'query': 'query GetExpenseProviderData { empKey policyExpenseTypes { expKey unallowAtnTypeKeys defaultAtnTypeKey } }',
                                'variables': {}}, {'data': {'empKey': 'EMP0000000000001', 'policyExpenseTypes': [
                                    {'expKey': 'BMEAL', 'unallowAtnTypeKeys': [9], 'defaultAtnTypeKey': 3},
                                    {'expKey': 'OTHER', 'unallowAtnTypeKeys': [], 'defaultAtnTypeKey': None}]}})
        page.emit(legacy, {'action': 'Attendee', 'method': 'GetAttendeeTypes', 'data': {'forEmpKey': 'EMP0000000000001'}},
                  {'attendee_GetAttendeeTypes': {'records': [{'atnTypeKey': 3}, {'atnTypeKey': 7}, {'atnTypeKey': 9}]}})
        page.emit(gq.ENDPOINT, {'operationName': 'GetMRUAttendees', 'query': 'query GetMRUAttendees($includeAtnTypeKeys: [Int!]!) { mru(keys: $includeAtnTypeKeys) { atnKey } }',
                                'variables': {'includeAtnTypeKeys': [3, 7], 'excludeKeys': []}}, {'data': {'mru': [PERSON]}})
        page.emit(legacy, {'action': 'Attendee', 'method': 'GetAttendeesForProdCode',
                           'data': ['RPE0000000000001', '', 'Y', 87, 'EMP0000000000001', 'gildong.hong@x.com', None, '0087']},
                  {'attendee_GetAttendeesForProdCode': {'records': [PERSON]}})
    page.goto = goto
    out = run(page)
    screen = out['attendee_screen_calls']
    call = next(c for c in screen['calls'] if c['call'] == 'Attendee.GetAttendeesForProdCode' and len(c['args']) == 8)
    assert call['args'] == [
        {'type': 'str', 'length': 16, 'relation': '=rpeKey|rpeKey(meta)'}, {'type': 'str', 'length': 0, 'literal': ''},
        {'type': 'str', 'length': 1, 'literal': 'Y'}, {'type': 'int', 'length': 2, 'relation': '=crnKey|crnKey(meta)'},
        {'type': 'str', 'length': 16, 'relation': '=empKey|empKey(data)'}, {'type': 'str', 'length': 18, 'kind': 'str:email'},
        {'type': 'null', 'literal': None},
        {'type': 'str', 'length': 4, 'relation': '=crnKey|crnKey(meta)'}]          # 숫자를 문자열로 보내도 같은 키로 본다
    types = next(c for c in screen['calls'] if c['call'] == 'Attendee.GetAttendeeTypes' and c['data'] != {})
    assert types['data'] == {'forEmpKey': '=empKey'}                       # userId 가 아니라 empKey 였다
    relations = dict(screen['type_key_relations'])
    assert [r['atnTypeKey'] for r in relations.pop('type_records')] == [3, 7, 9]      # 유형의 설정값도 남긴다
    assert set(relations.pop('sent_equals_types_where')) == {'isIncluded', 'isPublic', 'permitAdds', 'systemRecord'}
    assert relations == {
        'includeAtnTypeKeys': [3, 7], 'GetAttendeeTypes_keys': [3, 7, 9], 'sent_is_subset_of_types': True,
        'sent_equals_types': False, 'policy_types_matching_this_expense': 1, 'unallowAtnTypeKeys': [9],
        'defaultAtnTypeKey': 3, 'sent_excludes_unallowed': True, 'sent_has_default': True,
        'sent_equals_types_minus_unallowed': True}


# --- 시험 자료 (쓰기). START 를 받았을 때만 ---------------------------------------

def test_test_data_is_the_only_place_that_writes():
    survey_source = Path(s.__file__).read_text(encoding='utf-8')
    assert survey_source.count('api_survey_testdata.run(') == 1
    source = inspect.getsource(td.run)
    assert source.index("status['state'] != 'unsubmitted'") < source.index('confirm_action') < source.index('add_then_remove(')
    whole = Path(td.__file__).read_text(encoding='utf-8')
    for name in ('_write', 'save_fields', 'create_mileage', 'save_attendees', 'CREATE_EXPENSE'):
        assert f'gq.{name}' not in whole                    # API 로는 쓰지 않는다. 화면의 참석자 창 하나뿐이다


BMEAL = 'Business Meals (Staff Only) (taxable)'
SELECT, SAVE, REMOVE = 'OPTION', td.SAVE_IN_PANEL, td.REMOVE_IN_PANEL


def meals(monkeypatch, *extra, confirm=True, asked=None):
    """여섯 번째 실측의 리포트: 참석자 2명 든 Business Meals, 0명인 Business Meals(시험 자료), 주차."""
    rows = [entry('B2', 'BMEAL', BMEAL, count=2, hasAttendees=True),
            entry('B0', 'BMEAL', BMEAL, count=0, hasAttendees=False),
            entry('P1', 'OTHER', 'Parking', count=0, hasAttendees=False), *extra]
    page = Concur(monkeypatch, rows)
    page.has_field = lambda expense_id: expense_id.startswith('B')

    def answer(message, action):
        if asked is not None:
            asked.append(message)
        return confirm
    monkeypatch.setattr(console, 'confirm_action', answer)
    return page


def writes_on(page, expense_id):
    return [sel for where, sel in page.where_clicked if where == expense_id and sel in (SELECT, 'ROWBOX', SAVE, REMOVE)]


def test_start_adds_one_attendee_records_the_save_then_removes_it(monkeypatch, capsys):
    asked = []
    page = meals(monkeypatch, asked=asked)
    out = run(page)
    data = out['test_data']
    assert data['confirmed'] is True and page.writes() == []               # API 로는 아무것도 쓰지 않는다
    # 묻는 글: 날짜·금액·유형은 보이고 사람 이름은 없다
    assert len(asked) == 1 and f'2026-11-20 · 5,000 KRW · {BMEAL}' in asked[0]
    assert 'gildong' not in asked[0].casefold() and '제출 전으로 읽혔습니다' in asked[0]
    attendee = data['attendee']
    assert attendee['candidates'] == 1 and attendee['target'] == {'type': f'BMEAL · {BMEAL}', 'attendeeCount': 0}
    # 넣기: 검색 -> 이름이 맞는 결과 하나 -> 창 안의 저장. 저장 직전부터의 요청은 phase 'save'
    add = attendee['add']
    assert add['saved'] and add['matching_options'] == 1 and add['modal_closed_after_save']
    assert add['attendeeCount_before'] == 0 and add['attendeeCount_after'] == 1 and add['list_api_count_ok'] is True
    assert add['calls']['calls_after_save'] == ['SaveExpenseAttendees']
    save = next(c for c in add['calls']['calls'] if c['phase'] == 'save')
    assert save['is_read'] is False and save['variables']['params']['entryId'] == '=expenseId'
    assert save['variables']['params']['attendees']['[*]'] == {'atnKey': 'str:len9-32', 'transactionAmount': 'int'}
    assert add['calls']['documents']['SaveExpenseAttendees'].startswith('mut')
    # 화면이 보낸 참석자 금액이 경비 금액과 어떤 관계인지(값 없이) - 한 명이라 경비 금액 그대로
    assert add['save_amount_relation'] == {'saves': 1, 'attendees': 1, 'relations': ['equal_entry'],
                                           'sum_equals_entry': True, 'entry_is_krw': True,
                                           'versionNumber': ['same_as_candidate'],
                                           'instanceCount': ['same_as_candidate']}
    # 창이 열릴 때 화면이 보낸 GetAttendeesForProdCode 를 같은 모양으로 다시 보냈다 -> 1건
    assert add['GetAttendeesForProdCode_resent'] == {'ok': True, 'records': 1, 'records_equal_1': True}
    sent = [kw for url, kw in page.posts if url.endswith(gq.LEGACY_PATH) and kw['data'].get('method') == 'GetAttendeesForProdCode']
    assert sent[0]['data'] == {'action': 'Attendee', 'method': 'GetAttendeesForProdCode', 'data': ['', 'Y', 4]}
    assert sent[0]['headers']['camelcase'] == 'Y'
    # 빼기: 다시 열고 그 한 줄만 체크 -> 제거 -> 창 안의 저장. phase 'remove'
    remove = attendee['remove']
    assert remove['saved'] and remove['restored'] and remove['rows_on_reopen'] == 1
    assert remove['attendeeCount_after_remove'] == 0 and remove['calls']['calls_after_remove'] == ['SaveExpenseAttendees']
    reopened = next(c for c in remove['calls']['calls'] if c['call'] == 'Attendee.GetAttendeesForProdCode')
    assert reopened['phase'] == 'reopen' and reopened['response']['attendee_GetAttendeesForProdCode']['records']['[n]'] == 1
    assert attendee['restored'] is True and 'manual_fix' not in attendee
    assert writes_on(page, 'B0') == [SELECT, SAVE, 'ROWBOX', REMOVE, SAVE]
    assert writes_on(page, 'B2') == [] and page.row('B2')['attendeeCount'] == 2          # 다른 경비는 그대로
    assert page.row('B0')['attendeeCount'] == 0
    assert '다시 빼고 저장했습니다' in capsys.readouterr().out


def test_start_is_not_offered_when_two_empty_business_meals_exist(monkeypatch, capsys):
    page = meals(monkeypatch, entry('B9', 'BMEAL', BMEAL, count=0, hasAttendees=False))
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물으면 안 된다'))
    data = run(page)['test_data']
    assert data['attendee']['ready'] is False and data['attendee']['candidates'] == 2
    assert '2건' in data['skipped'] and writes_on(page, 'B0') == writes_on(page, 'B9') == []
    assert '2건' in capsys.readouterr().out


def test_unknown_attendee_flag_is_not_a_target(monkeypatch):
    """hasAttendees 를 읽지 못한(없음) 경비는 '0명'으로 보지 않는다."""
    rows = [entry('B0', 'BMEAL', BMEAL, count=0)]
    page = Concur(monkeypatch, rows)
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물으면 안 된다'))
    assert run(page)['test_data']['attendee']['candidates'] == 0


def test_ambiguous_option_match_is_refused(monkeypatch):
    page = meals(monkeypatch)
    page.answers[td.OPTIONS_JS] = lambda arg: {'matched': 2, 'options': 2}
    attendee = run(page)['test_data']['attendee']
    add = attendee['add']
    assert add['saved'] is False and '하나가 아닙니다(2건)' in add['reason'] and add['calls']['calls_after_save'] == []
    assert writes_on(page, 'B0') == [] and attendee['restored'] is True and 'remove' not in attendee


def test_save_button_outside_the_dialog_is_refused(monkeypatch):
    page = meals(monkeypatch)
    page.ready[SAVE] = False                    # 창 안에는 저장 버튼이 없다(밖에 있는 것은 누르지 않는다)
    add = run(page)['test_data']['attendee']['add']
    assert add['saved'] is False and 'sat-btn-save' in add['reason']
    assert writes_on(page, 'B0') == [SELECT] and page.row('B0')['attendeeCount'] == 0


def test_cleanup_failure_prints_what_to_fix_by_hand(monkeypatch, capsys):
    page = meals(monkeypatch)
    page.ready[REMOVE] = False                  # 넣기는 됐는데 제거 버튼을 확인하지 못한다
    attendee = run(page)['test_data']['attendee']
    assert attendee['add']['saved'] is True and attendee['restored'] is False
    assert 'sat-btn-remove-attendee' in attendee['remove']['reason'] and attendee['remove']['saved'] is False
    assert writes_on(page, 'B0') == [SELECT, SAVE, 'ROWBOX']                # 제거도 두 번째 저장도 누르지 않았다
    assert attendee['manual_fix'][0].startswith('멈춘 이유:') and '"제거" → "저장"' in attendee['manual_fix'][3]
    shown = capsys.readouterr().out
    assert f'손으로 정리해 주세요 - 대상 경비: 2026-11-20 · 5,000 KRW · {BMEAL}' in shown
    assert writes_on(page, 'B2') == []


def test_count_not_one_after_save_stops_before_removing(monkeypatch, capsys):
    """저장 뒤 목록의 참석자 수가 1 이 아니면(예: 본인이 기본 참석자로 같이 들어감) 빼지 않고 멈춘다."""
    page = meals(monkeypatch)
    real = page.click

    def click(selector):
        real(selector)
        if selector == SAVE:
            page.row('B0')['attendeeCount'] = 2
    page.click = click
    attendee = run(page)['test_data']['attendee']
    assert attendee['add']['saved'] and attendee['add']['list_api_count_ok'] is False and 'remove' not in attendee
    assert '1 이 아닙니다(2)' in attendee['manual_fix'][0] and '손으로 정리해 주세요' in capsys.readouterr().out


def test_read_only_mode_never_selects_saves_or_removes(monkeypatch):
    asked = []
    page = meals(monkeypatch, confirm=False, asked=asked)
    out = run(page)
    assert out['test_data']['confirmed'] is False and len(asked) == 1
    assert not set(page.clicked) & {SELECT, 'ROWBOX', SAVE, REMOVE} and page.writes() == []
    assert page.typed == ['gildong.hong']                                # 조사의 검색 한 번뿐
    assert sum('modal=attendees' in url for url in page.visited) == 1


@pytest.mark.parametrize('submitted, word', [(True, '제출된 것으로'), (None, '확인하지 못해')])
def test_writes_are_refused_unless_the_report_reads_as_unsubmitted(monkeypatch, submitted, word):
    """제출된 리포트는 물론이고, 상태를 읽지 못해도 묻지 않고 그만둔다."""
    page = meals(monkeypatch)
    page.submitted = submitted
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물으면 안 된다'))
    data = run(page)['test_data']
    assert data['report_status']['state'] == ('submitted' if submitted else 'unknown') and word in data['skipped']
    assert page.writes() == [] and not set(page.clicked) & {SELECT, 'ROWBOX', SAVE, REMOVE}


def test_page_search_document_that_starts_with_a_fragment_is_a_read():
    """여섯 번째 실측: 화면의 검색 문서는 fragment 로 시작한다. 그래서 잡고도 다시 보내지 못했다."""
    doc = 'fragment F on A { atnKey }\nquery GetAttendeesByPredictiveSearch($q: String!) { s(q: $q) { ...F } }'
    assert s._is_read(doc) is True
    assert s._is_read('fragment F on A { atnKey }\n' + 'mut' + 'ation Save { save { ...F } }') is False
    assert s._is_read('{ me { id } }') is True


def test_type_records_explain_which_keys_the_page_sends():
    records = [{'atnTypeKey': 1, 'atnTypeCode': 'SPOUSE', 'isIncluded': 'N', 'isPublic': 'Y', 'permitAdds': 'N', 'systemRecord': 'Y', 'name': 'Spouse'},
               {'atnTypeKey': 2, 'atnTypeCode': 'EMPLOYEE', 'isIncluded': 'Y', 'isPublic': 'Y', 'permitAdds': 'N', 'systemRecord': 'Y', 'name': 'Employee'},
               {'atnTypeKey': 2001, 'atnTypeCode': 'BUSGUEST', 'isIncluded': 'Y', 'isPublic': 'N', 'permitAdds': 'Y', 'systemRecord': 'N', 'name': 'Business Guest', 'firstName': 'x'}]
    rows = s.type_records(records)
    assert rows[2] == {'atnTypeKey': 2001, 'atnTypeCode': 'BUSGUEST', 'isIncluded': 'Y', 'isPublic': 'N',
                       'permitAdds': 'Y', 'systemRecord': 'N', 'name': 'Business Guest'}   # 그 밖의 칸은 남기지 않는다
    where = s.keys_where(rows, [2, 2001])
    assert where['isIncluded'] == {'keys_on': [2, 2001], 'sent_equals': True}
    assert where['isPublic']['sent_equals'] is False


def test_positional_args_are_compared_with_config_keys_as_strings():
    """GetAttendeesForProdCode 의 3번 자리(4자리 문자열)·12번 자리(6글자)가 무엇인지: 숫자는 문자열로도 견준다."""
    bodies = [{'data': {'attendeesMetaData': {'crnKey': 87, 'rpeKey': 'RPE1'}}},
              {'data': {'legacyReportDetails': {'policyKey': 1234, 'policyExpenseTypes': {'expenseTypesList': [
                  {'expKey': 'BMEALS', 'expCode': 'BMEALS', 'formKey': 9, 'itemizeFormKey': 11, 'name': 'Business'}] + [
                  {'expKey': f'T{n}', 'formKey': 100 + n, 'name': f'T{n}'} for n in range(5)]}}}}]
    known = s.relation_keys(bodies, {'BMEALS'})
    assert known['crnKey(attendeesMetaData)'] == 87 and known['policyKey(legacyReportDetails)'] == 1234
    assert known['formKey(expenseTypesList[이 경비유형])'] == 9                   # 긴 목록에서는 이 경비유형 것만
    assert not any(k.startswith('formKey') and v == 100 for k, v in known.items())
    assert s.describe_arg('0087', known)['relation'] == '=crnKey(attendeesMetaData)'
    assert s.describe_arg('1234', known)['relation'] == '=policyKey(legacyReportDetails)'
    assert s.describe_arg('BMEALS', known)['relation'] == '=expCode(expenseTypesList[이 경비유형])|expKey(expenseTypesList[이 경비유형])'
    assert 'relation' not in s.describe_arg('5678', known)


def test_arg12_candidates_come_from_this_expense_types_policy_entry():
    """일곱 번째 실측: 12번 자리(6글자)를 정책 경비유형 목록(legacyReportDetails.policyExpenseTypes.expenseTypesList)의
    이 경비유형 항목의 code·expKey·expCode·참석자 목록 폼 키와 견준다. 문자열로 견준다."""
    bodies = [{'data': {'legacyReportDetails': {'policyKey': 1234, 'policyExpenseTypes': {'expenseTypesList': [
        {'code': 'BMEAL1', 'expKey': 'BMEALS', 'expCode': 'BM0001', 'atnListFormKey': 61, 'name': 'Business Meals'},
        {'code': 'PARK01', 'expKey': 'PARKG', 'expCode': 'PK0001', 'atnListFormKey': 62, 'name': 'Parking'}]}}}}]
    known = s.policy_type_keys(bodies, {'BMEALS', 'Business Meals'})
    assert known == {'code(policyExpenseTypes)': 'BMEAL1', 'expKey(policyExpenseTypes)': 'BMEALS',
                     'expCode(policyExpenseTypes)': 'BM0001', 'atnListFormKey(policyExpenseTypes)': 61}
    assert s.describe_arg('BM0001', known)['relation'] == '=expCode(policyExpenseTypes)'
    assert s.describe_arg('61', known)['relation'] == '=atnListFormKey(policyExpenseTypes)'
    assert 'relation' not in s.describe_arg('PK0001', known)                       # 다른 경비유형의 것은 아니다
    assert s.policy_types(bodies[0])[1]['code'] == 'PARK01'                      # 목록이 dict 아래에 와도 읽는다


def test_arg3_of_the_23_arg_call_is_labelled_policy_key(monkeypatch):
    page = Concur(monkeypatch, [entry('M1', 'BMEAL', 'Business Meals', count=1)])
    real = page.goto

    def goto(url, **kw):
        real(url, **kw)
        if 'modal=attendees' in url:
            page.emit('https://eu2.concursolutions.com' + gq.LEGACY_PATH,
                      {'action': 'Attendee', 'method': 'GetAttendeesForProdCode', 'data': ['x'] * 3 + ['1234'] + ['y'] * 19},
                      {'attendee_GetAttendeesForProdCode': {'records': []}})
    page.goto = goto
    screen = run(page)['attendee_screen_calls']
    call = next(c for c in screen['calls'] if c['call'] == 'Attendee.GetAttendeesForProdCode' and len(c['args']) == 23)
    assert call['args'][3]['known_as'] == 'policyKey(legacyReportDetails)'
    assert all('known_as' not in a for n, a in enumerate(call['args']) if n != 3)


def test_foreign_expense_is_never_created_only_explained(monkeypatch, capsys):
    """실측: 새 경비 폼 질의가 HTTP 400. 추측으로 만들지 않고 손으로 만드는 순서를 알려 준다."""
    page = Concur(monkeypatch, [entry('M1', 'MEALS', 'Individual Meals', count=1)])
    monkeypatch.setattr(console, 'confirm_action', lambda *a: pytest.fail('물을 것이 없다'))
    data = run(page)['test_data']
    assert data['foreign']['needed'] and data['foreign']['ready'] is False
    assert data['foreign']['manual_steps'] == list(td.FOREIGN_STEPS) and page.writes() == []
    assert 'THB' in capsys.readouterr().out
    page = Concur(monkeypatch, [entry('F1', 'OTHER', 'Parking', currency='THB', value=300, count=1)])
    assert run(page)['test_data']['foreign'] == {'needed': False, 'reason': '해외 통화 경비가 이미 있습니다'}


def test_save_amount_relation_tells_the_rule_without_values():
    """다음 조사에서 화면의 참석자 금액 규칙(경비 금액 그대로·똑같이 나눔·0·그 밖)을 값 없이 확인한다."""
    from types import SimpleNamespace

    def survey(amounts, who=None):
        payload = {'operationName': 'SaveExpenseAttendees', 'variables': {'params': {'attendees': [
            {'atnKey': f'K{i}', 'versionNumber': 2, 'instanceCount': 1, 'transactionAmount': a}
            for i, a in enumerate(amounts)]}}}
        return SimpleNamespace(_cap={'captured': [{'payload': [payload]}]}, picked_attendee=who)
    expense = {'transactionAmount': {'value': 10001, 'currencyCode': 'KRW'}}
    split = td.save_amount_relation(survey([5001, 5000]), expense)
    assert split['relations'] == ['equal_split', 'equal_split'] and split['sum_equals_entry'] is True
    assert split['versionNumber'] == ['no_candidate', 'no_candidate']
    other = td.save_amount_relation(survey([10001, 0, 7], {'atnKey': 'K0', 'versionNumber': 3, 'instanceCount': 1}), expense)
    assert other['relations'] == ['equal_entry', 'zero', 'other'] and other['sum_equals_entry'] is False
    assert other['versionNumber'][0] == 'other' and other['instanceCount'][0] == 'same_as_candidate'
    assert '10001' not in json.dumps(other) and '5001' not in json.dumps(split)
    assert td.save_amount_relation(SimpleNamespace(_cap=None), expense) == {'saves': 0}
