"""조사의 마일리지 절: 읽기 단계는 저장하지 않고, START 시험은 한 건을 만들고 확인된 창에서만 지운다.

가짜 Concur(화면과 API 가 같은 상태를 본다). 화면 안 JS 의 찾기 규칙은 맨 아래에서 머리 없는 브라우저로 본다.
"""
import itertools
import json
from datetime import date
from types import SimpleNamespace

import pytest

from src import api_survey as s
from src import api_survey_mileage as m
from src import concur_graphql as gq
from src import concur_ui as ui
from src import console
from src import mileage_concur as mc

URL = 'https://eu2.concursolutions.com/nui/expense/reports/R1'
VEHICLES = [{'id': '11', 'value': '12가3456'}, {'id': '22', 'value': '34나5678'}]
FORM_DOC = 'query GetMileageFormSomehow($reportId: String!) { newForm(reportId: $reportId) { fields { id options { id value } } } }'
SAVE_DOC = 'mut' + 'ation SaveNewExpenseEntry($fields: F!) { createExpense(dataContext: {fields: $fields}) { id } }'
REMOVE_DOC = 'mut' + 'ation RemoveEntries($ids: [ID!]!) { removeEntries(ids: $ids) { ok } }'
# 화면이 리포트를 열 때마다 스스로 보내는 쓰기(일곱 번째 실측)
MATCH_DOC = 'mut' + 'ation MatchAvailableExpensesToReport($reportId: ID!) { matchAvailableExpensesToReport(reportId: $reportId) { ok } }'
WHAT = {spec[0]: spec[2] for spec in (m.DATE_HOOK, m.ORIGIN_HOOK, m.DESTINATION_HOOK, m.DISTANCE_HOOK,
                                     m.PASSENGER_HOOK, m.COMMENT_HOOK)}


def summary(eid, code='MILEG', name='Personal Car Mileage', day='2026-12-01', amount=4700):
    return {'expenseId': eid, 'summary': {'transactionDate': day, 'expenseType': {'code': code, 'name': name},
                                          'transactionAmount': {'value': amount, 'currencyCode': 'KRW'},
                                          'vendor': {'description': ''}, 'meta': {}}}


class Concur:
    def __init__(self, monkeypatch, draft_on_open=False, confirm_dialog=True, options=VEHICLES, vehicles=('12가3456',),
                 auto_match=False, screen_cars=('12가3456', '34나5678'), list_rows=None, delete_button=True):
        self.rows = [summary('M1'), summary('P1', 'PARK', 'Parking')]
        self.comments = {'M1': '사람이 쓴 코멘트'}
        self.state, self.draft_on_open, self.confirm_dialog, self.options = 'list', draft_on_open, confirm_dialog, options
        self.clicked, self.keys, self.visited, self.filled, self.handlers = [], [], [], [], {}
        self.url = URL
        self.ticked, self.delete_button, self.row_args, self.removed = None, delete_button, [], []
        self.list_rows = list_rows  # 목록 줄 고르기의 답(None 이면 시험 경비 줄 하나를 고른다)
        self.auto_match, self.screen_cars, self.car_open, self.car_shown, self.values = auto_match, screen_cars, False, None, {}
        self.keyboard = SimpleNamespace(press=self.keys.append)
        self.context = SimpleNamespace(request=SimpleNamespace(post=lambda *a, **k: pytest.fail('API 로 쓰면 안 된다')))
        monkeypatch.setattr(gq, 'call', self.call)
        monkeypatch.setattr(gq, '_write', lambda *a, **k: pytest.fail('API 로 쓰면 안 된다'))
        monkeypatch.setattr(s.time, 'monotonic', itertools.count(0, 20).__next__)
        monkeypatch.setattr(m, 'registered_vehicles', lambda: list(vehicles))
        monkeypatch.setattr(mc, '_fill', lambda *a: pytest.fail('라벨로 찾지 않는다 - 화면 훅으로 친다'))
        monkeypatch.setattr(ui, 'click_target', lambda *a, **k: pytest.fail('글자로 저장 단추를 찾지 않는다'))
        self.answers = {
            m.ADD_BUTTON_JS: lambda a: '[data-auto-m-add="1"]' if self.state == 'list' else None,
            m.PICK_TEXT_JS: self.pick,
            m.FORM_READY_JS: lambda a: self.state == 'form',
            m.DELETE_BUTTON_JS: lambda a: ({'selector': '[data-auto-m-del="1"]', 'count': 1}
                                           if self.state == 'list' and self.ticked and self.delete_button
                                           else {'count': 0}),
            m.ROW_PICK_JS: self.row_pick,
            m.ROW_CHECKED_JS: lambda a: {'ok': bool(self.ticked), 'checked': int(bool(self.ticked))},
            m.CONFIRM_JS: lambda a: ({'selector': 'CONFIRM', 'title': 'Delete Expense', 'button': 'Delete'}
                                     if self.state == 'confirm' and self.confirm_dialog else None),
            m.HOOK_INPUT_JS: lambda a: ({'selector': 'HOOK:' + a['hook'], 'tag': 'input'} if self.state == 'form'
                                        else {'hooks': 0}),
            m.VEHICLE_BOX_JS: lambda a: ({'selector': 'CARBOX', 'hook': a[0], 'count': 1} if self.state == 'form' else None),
            m.VEHICLE_OPTION_JS: self.car_option,
            m.VEHICLE_SHOWN_JS: lambda a: {'shown': self.car_shown == a['name'], 'popper_open': False},
            m.SAVE_BUTTON_JS: lambda a: ({'selector': 'SAVEBTN', 'count': 1} if self.state == 'form' else {'count': 0}),
        }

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

    def emit(self, payload, body):
        req = SimpleNamespace(url=gq.ENDPOINT, post_data_json=payload, headers={'Cookie': 'session-secret'})
        if 'request' in self.handlers:
            self.handlers['request'](req)
            self.handlers['response'](SimpleNamespace(url=gq.ENDPOINT, request=req, json=lambda: body))

    def goto(self, url, **kw):
        self.visited.append(url)
        self.url = url
        self.state = 'detail' if '/expenses/' in url else 'list'
        self.ticked = None
        if self.auto_match and self.state == 'list':  # 리포트 화면이 열릴 때마다 화면이 스스로 보낸다
            self.emit({'operationName': 'MatchAvailableExpensesToReport', 'query': MATCH_DOC,
                       'variables': {'reportId': 'R1'}}, {'data': {'matchAvailableExpensesToReport': {'ok': True}}})

    def car_option(self, arg):
        if not self.car_open:
            return {'options': 0, 'exact': 0, 'prefix': 0}
        hits = [c for c in self.screen_cars if c == arg['name']]
        out = {'options': len(self.screen_cars), 'exact': len(hits), 'prefix': 0}
        return dict(out, selector='CAROPT') if len(hits) == 1 else out

    def pick(self, opt):
        names = opt['names']
        if self.state == 'menu' and 'New Expense' in names:
            assert not opt.get('many')                     # 메뉴 항목은 하나여야 한다
            return {'selector': 'NEW', 'name': 'New Expense', 'count': 1}
        if self.state == 'types' and 'Personal Car Mileage' in names:
            assert opt.get('many') is True                 # 유형은 같은 글자가 여럿이어도 같은 유형이다
            return {'selector': 'TYPE', 'name': 'Personal Car Mileage', 'count': 1}
        return None

    def click(self, selector):
        self.clicked.append(selector)
        if selector == '[data-auto-m-add="1"]':
            self.state = 'menu'
        elif selector == 'NEW':
            self.state = 'types'
        elif selector == 'TYPE':
            self.state = 'form'
            if self.draft_on_open:
                self.rows.append(summary('DRAFT'))
            self.emit({'operationName': 'GetMileageFormSomehow', 'query': FORM_DOC, 'variables': {'reportId': 'R1'}},
                      {'data': {'newForm': {'fields': [{'id': 'carKey', 'options': self.options}]}}})
        elif selector == 'CARBOX':
            assert self.state == 'form'
            self.car_open = True
        elif selector == 'CAROPT':
            self.car_open, self.car_shown = False, next(c for c in self.screen_cars if c)
            self.filled.append(('차량', self.car_shown))
        elif selector == 'SAVEBTN':
            self.save()
        elif selector == '[data-auto-m-tick="1"]':
            assert self.state == 'list'
            self.ticked = self.marked()[0]
        elif selector == '[data-auto-m-del="1"]':
            assert self.ticked in self.marked(), '시험 경비 줄 하나만 체크한 뒤에 지운다'
            self.state = 'confirm'
        elif selector == 'CONFIRM':
            assert self.comments[self.ticked] == m.MARK, '시험 표시가 없는 경비는 지우면 안 된다'
            self.emit({'operationName': 'RemoveEntries', 'query': REMOVE_DOC, 'variables': {'ids': [self.ticked]}},
                      {'data': {'removeEntries': {'ok': True}}})
            self.rows = [r for r in self.rows if r['expenseId'] != self.ticked]
            self.removed.append(self.ticked)
            self.state = 'list'

    def marked(self):
        """목록에 있는, 코멘트가 시험 표시인 경비의 ID."""
        return [r['expenseId'] for r in self.rows if self.comments.get(r['expenseId']) == m.MARK]

    def row_pick(self, q):
        self.row_args.append(q)
        if self.state != 'list':
            return {'tables': 0}
        if self.list_rows is not None:
            return dict(self.list_rows)
        found = len(self.marked()) == 1
        return dict({'tables': 1, 'checkboxes': len(self.rows), 'type_match': 2, 'amount_match': 3, 'date_match': 3,
                     'matching': 1, 'checked_before': 0, 'how': 'checkbox_label'},
                    **({'selector': '[data-auto-m-tick="1"]'} if found else {}))

    def fill(self, selector, value):
        assert self.state == 'form' and selector.startswith('HOOK:'), '새 마일리지 폼의 훅 칸에만 친다'
        self.values[selector] = value
        self.filled.append((WHAT[selector[5:]], value))

    def input_value(self, selector):
        return self.values.get(selector, '')

    def save(self):
        assert self.state == 'form'
        self.clicked.append('SAVE')
        self.emit({'operationName': 'SaveNewExpenseEntry', 'query': SAVE_DOC, 'variables': {'fields': {
            'fromLocation': m.TEST_ORIGIN, 'toLocation': m.TEST_DESTINATION, 'carKey': '11',
            'businessDistance': 1, 'comment': m.MARK}}}, {'data': {'createExpense': {'id': 'NEW1'}}})
        self.rows.append(summary('NEW1'))
        self.comments['NEW1'] = m.MARK
        self.state = 'list'

    # --- API (읽기만)
    def call(self, ctx, name, query, variables):
        if name == 'GetExistingExpenseEntry':
            eid = variables['expenseIdAsID']
            fields = [{'id': 'comment', 'label': 'Comment', 'value': {'__typename': 'StringValue',
                                                                       'stringValue': self.comments.get(eid, '')}},
                      {'id': 'carKey', 'label': 'Vehicle ID', 'control': 'PICK_LIST', 'options': self.options},
                      {'id': 'fromLocation', 'label': 'From Location', 'value': {'__typename': 'StringValue',
                                                                                  'stringValue': '서울 본사'}}]
            return {'employee': {'expenseReport': {'entry': {'id': eid, 'transactionAmount': {'value': 4700}}}},
                    'existingExpenseForm': {'mainForm': {'fields': fields}}}
        if name == 'SurveyReportPage':
            return {'employee': {'expenseReport': {'reportDetails': {'id': 'D', 'meta': {'isSubmitted': False}}}}}
        assert name == 'SurveyEntries', name
        return {'reportEntriesDetails': {'reportId': 'R1', 'entries': self.rows}}


def survey_of(page, cfg=None):
    survey = s.Survey(page, URL, None, cfg or {})
    survey.patience = 0.01
    survey.vars = {'userId': 'U1', 'reportId': 'R1', 'contextRole': 'TRAVELER'}
    survey.known.update(userId='U1', reportId='R1')
    survey.entries = survey.load_entries()
    return survey


def never(*a):
    pytest.fail('물으면 안 된다')


def test_read_only_opens_the_new_form_records_calls_and_never_saves(monkeypatch):
    page = Concur(monkeypatch)
    asked = []
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: asked.append(message) and False)
    out = m.run(survey_of(page))
    ro = out['read_only']
    assert page.clicked == ['[data-auto-m-add="1"]', 'NEW', 'TYPE']          # 저장도 삭제도 누르지 않았다
    assert page.filled == [] and page.visited[-1] == URL                       # 아무것도 치지 않고 리포트로
    assert ro['opened'] and ro['form_ready'] and ro['count_unchanged'] and ro['writes_seen'] == []
    assert ro['new_expense_item'] == 'New Expense' and ro['type_item'] == 'Personal Car Mileage'
    assert ro['calls_by_phase'] == {'form_load': ['GetMileageFormSomehow']}
    assert ro['calls']['documents']['GetMileageFormSomehow'] == s.strip_literals(FORM_DOC)
    assert ro['new_form_vehicle_options'] == 2
    # 사람이 만든 마일리지를 화면 문서로 다시 읽었다. 값은 꼴만
    existing = out['existing_entry']
    assert existing['page_document']['ok'] and existing['vehicle_field'] == {'id': 'carKey', 'options': 2}
    ids = {f['id']: f for f in existing['page_document']['fields']}
    assert ids['fromLocation']['value_type'] == 'StringValue' and ids['carKey']['options'] == 2
    # 묻기는 한 번, 무엇을 할지 보여 준다. 거절했으니 아무것도 하지 않았다
    assert len(asked) == 1 and "'12가3456'" in asked[0] and m.MARK in asked[0] and '지웁니다' in asked[0]
    assert out['test']['confirmed'] is False
    text = json.dumps(out, ensure_ascii=False)
    for secret in ('서울 본사', '사람이 쓴 코멘트', '12가3456', 'session-secret', '4700'):
        assert secret not in text


def test_count_change_during_read_only_stops_before_asking(monkeypatch, capsys):
    page = Concur(monkeypatch, draft_on_open=True)
    monkeypatch.setattr(console, 'confirm_action', never)
    out = m.run(survey_of(page))
    ro = out['read_only']
    assert ro['count_unchanged'] is False and ro['count_before'] == 2 and ro['count_after'] == 3
    assert ro['manual_steps'] == list(m.COUNT_CHANGED_STEPS)
    assert '경비 수가 바뀌었습니다' in out['test']['skipped'] and page.filled == []
    shown = capsys.readouterr().out
    assert '경비가 바뀌었습니다(2건 → 3건)' in shown and '손으로 확인해 주세요' in shown


def test_start_creates_one_test_expense_records_the_save_and_deletes_it(monkeypatch, capsys):
    page = Concur(monkeypatch)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    out = m.run(survey_of(page))
    test = out['test']
    assert test['confirmed'] and test['saved'] and test['deleted'] and 'stopped' not in test
    assert test['count_before'] == test['count_after'] == 2 and 'manual_steps' not in test
    assert [w for w, _ in page.filled] == ['차량', '거래 날짜', '출발지', '도착지', '거리', '탑승자 수', '설명(코멘트)']
    assert page.filled[1:] == [('거래 날짜', date.today().isoformat()), ('출발지', 'TEST A'), ('도착지', 'TEST B'),
                               ('거리', '1'), ('탑승자 수', '1'), ('설명(코멘트)', m.MARK)]
    assert ('차량', '12가3456') in page.filled
    assert page.clicked[-5:] == ['SAVEBTN', 'SAVE', '[data-auto-m-tick="1"]', '[data-auto-m-del="1"]', 'CONFIRM']
    assert page.visited[-2] == URL and '/expenses/' not in page.visited[-2]   # 지우기는 리포트 목록에서
    assert page.row_args[-1] == {'date': '2026-12-01', 'amounts': ['KRW 4,700'], 'types': ['Personal Car Mileage']}
    assert test['delete_row']['how'] == 'checkbox_label' and test['delete_row']['matching'] == 1
    assert 'selector' not in test['delete_row']
    assert [f['hook'] for f in test['filled']] == ['field-carKey__input', 'field-transactionDate', 'field-fromLocation',
                                                   'field-toLocation', 'field-businessDistance', 'field-passengerCount',
                                                   'field-comment']
    # 저장 요청: 문서와 fields 의 입력 키, 그리고 어느 키에 우리가 친 값이 갔는지(값 대신 이름)
    save = test['save_requests'][0]
    assert save['call'] == 'SaveNewExpenseEntry'
    assert save['fields_keys'] == ['businessDistance', 'carKey', 'comment', 'fromLocation', 'toLocation']
    assert save['fields']['fromLocation'] == '=testOrigin' and save['fields']['comment'] == '=testComment'
    assert save['fields']['carKey'] == '=vehicleOptionId'
    assert test['calls']['documents']['SaveNewExpenseEntry'] == s.strip_literals(SAVE_DOC)
    remove = test['delete_requests'][0]
    assert remove['call'] == 'RemoveEntries' and remove['variable_names'] == ['ids'] and remove['kind'] == 'graphql'
    assert remove['variables'] == {'ids': {'[n]': 1, '[*]': '=newExpenseId'}}   # 값 대신 이름
    assert test['confirm_dialog'] == {'title': 'Delete Expense', 'button': 'Delete'}
    assert 'NEW1' not in [r['expenseId'] for r in page.rows]
    assert '시험 경비를 지웠습니다' in capsys.readouterr().out
    assert '12가3456' not in json.dumps(out, ensure_ascii=False)


@pytest.mark.parametrize('options, vehicles, word', [
    (VEHICLES + [{'id': '33', 'value': '12가3456'}], ('12가3456',), '2개와 맞습니다'),   # 같은 이름의 선택지가 둘
    (VEHICLES, ('99다0000', '88라1111'), '하나와만 맞는 것이 없습니다'),                # 등록 차량 둘 다 안 맞는다
    (VEHICLES, ('99다0000',), '0개와 맞습니다'),
])
def test_ambiguous_vehicle_refuses_without_asking(monkeypatch, options, vehicles, word):
    page = Concur(monkeypatch, options=options, vehicles=vehicles)
    monkeypatch.setattr(console, 'confirm_action', never)
    out = m.run(survey_of(page))
    assert out['test']['ready'] is False and word in out['test']['skipped']
    assert page.filled == [] and 'SAVE' not in page.clicked


def test_explicit_default_vehicle_is_used(monkeypatch):
    page = Concur(monkeypatch, vehicles=('12가3456', '34나5678'))
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = m.run(survey_of(page, {'mileage_default_vehicle': '34나5678'}))
    assert out['test']['vehicle_match'] == '선택지와 유일하게 맞음' and out['test']['confirmed'] is False


def test_two_registered_vehicles_take_the_first_unique_match(monkeypatch):
    # 여덟 번째 실측: 등록 차량 2대, 설정 없음 -> 거절하지 말고 파일 순서로 첫 번째로 하나에 맞는 것을 쓴다
    page = Concur(monkeypatch, vehicles=('12가3456', '34나5678'))
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    test = m.run(survey_of(page))['test']
    assert test['ready'] is True and test['confirmed'] is False
    assert test['vehicle_from'] == '등록 차량 2대 중 첫 번째로 선택지 하나에 맞는 것(1번째)'
    assert '12가3456' not in json.dumps(test, ensure_ascii=False)


def _registered(monkeypatch, *names):
    monkeypatch.setattr(m, 'registered_vehicles', lambda: list(names))


def test_choose_vehicle_explicit_setting_wins(monkeypatch):
    _registered(monkeypatch, '12가3456', '34나5678')
    option, name, origin, why = m.choose_vehicle({'mileage_default_vehicle': '34나5678'}, VEHICLES)
    assert option == {'id': '22', 'value': '34나5678'} and name == '34나5678'
    assert origin == '설정(mileage_default_vehicle)' and why == '선택지와 유일하게 맞음'


def test_choose_vehicle_explicit_setting_that_does_not_match_still_refuses(monkeypatch):
    _registered(monkeypatch, '12가3456')
    option, _, origin, why = m.choose_vehicle({'mileage_default_vehicle': '99다0000'}, VEHICLES)
    assert option is None and origin == '설정(mileage_default_vehicle)' and '0개와 맞습니다' in why


def test_choose_vehicle_two_registered_first_matches(monkeypatch):
    _registered(monkeypatch, '12가3456', '34나5678')
    option, name, origin, _ = m.choose_vehicle({}, VEHICLES)
    assert option['id'] == '11' and name == '12가3456' and '(1번째)' in origin and '12가3456' not in origin


def test_choose_vehicle_first_ambiguous_second_unique(monkeypatch):
    _registered(monkeypatch, '12가3456', '34나5678')
    options = VEHICLES + [{'id': '33', 'value': '12가3456'}]          # 첫 차량은 선택지 둘과 맞는다
    option, name, origin, _ = m.choose_vehicle({}, options)
    assert option['id'] == '22' and name == '34나5678' and '(2번째)' in origin


def test_choose_vehicle_none_unique_refuses(monkeypatch):
    _registered(monkeypatch, '12가3456', '99다0000')
    options = VEHICLES + [{'id': '33', 'value': '12가3456'}]
    option, name, origin, why = m.choose_vehicle({}, options)
    assert option is None and name is None and origin == '등록된 차량 2대'
    assert '하나와만 맞는 것이 없습니다' in why and '1번째' in why and '2번째' in why
    assert '12가3456' not in why and '99다0000' not in why


def test_choose_vehicle_no_registered_or_unreadable_refuses(monkeypatch):
    _registered(monkeypatch)
    assert m.choose_vehicle({}, VEHICLES)[0] is None

    def broken():
        raise ValueError('bad json')
    monkeypatch.setattr(m, 'registered_vehicles', broken)
    option, _, _, why = m.choose_vehicle({}, VEHICLES)
    assert option is None and '읽지 못했습니다' in why


def test_delete_is_not_confirmed_outside_a_verified_dialog(monkeypatch, capsys):
    page = Concur(monkeypatch, confirm_dialog=False)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    assert test['saved'] and not test['deleted'] and 'CONFIRM' not in page.clicked
    assert '확인 단추를 누르지 않았습니다' in test['stopped'] and test['failed_at'] == '지우기'
    assert page.keys == ['Escape'] and test['left_behind'] == 1
    assert test['manual_steps'] == list(m.CLEANUP_STEPS)
    shown = capsys.readouterr().out
    assert '손으로 지워 주세요' in shown and m.MARK in shown


def test_leftover_that_is_not_provably_ours_blocks_a_new_one(monkeypatch):
    page = Concur(monkeypatch)
    page.comments['M1'] = m.MARK                      # 코멘트는 같지만 유형 코드가 PCARMILE 이 아니다
    monkeypatch.setattr(console, 'confirm_action', never)
    out = m.run(survey_of(page))
    assert '지난 시험 경비가 1건' in out['test']['skipped'] and out['test']['manual_steps'] == list(m.LEFTOVER_STEPS)
    assert out['test']['leftover_cleanup'] == {'found': 1, 'deleted': False,
                                               'not_attempted': '유형 코드가 PCARMILE 가 아닙니다'}
    assert page.removed == [] and '[data-auto-m-tick="1"]' not in page.clicked


# --- 열한 번째 실측: 지난 시험 경비 한 건이 남아 시험을 건너뛰었다 -> 확실할 때만 그것부터 지운다 ------------
def leftover(page, eid='OLD', day='2026-12-09', amount=280, code='PCARMILE'):
    page.rows.append(summary(eid, code, day=day, amount=amount))
    page.comments[eid] = m.MARK


def test_single_leftover_is_cleaned_up_through_the_list_and_the_test_continues(monkeypatch, capsys):
    page = Concur(monkeypatch)
    leftover(page)
    asked = []
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: asked.append(message) or True)
    out = m.run(survey_of(page))
    test = out['test']
    assert len(asked) == 1 and '0. 먼저 지난 시험 경비 한 건' in asked[0] and '2026-12-09 · KRW 280' in asked[0]
    clean = test['leftover_cleanup']
    assert clean['found'] == 1 and clean['deleted'] is True and clean['pressed_delete'] and 'stopped' not in clean
    assert clean['delete_row']['matching'] == 1 and 'selector' not in clean['delete_row']
    assert clean['count_before'] == 3 and clean['count_after'] == 2
    assert page.row_args[0] == {'date': '2026-12-09', 'amounts': ['KRW 280'], 'types': ['Personal Car Mileage']}
    remove = clean['delete_requests'][0]
    assert remove['call'] == 'RemoveEntries' and remove['variables'] == {'ids': {'[n]': 1, '[*]': '=leftoverExpenseId'}}
    assert clean['calls_by_phase'] == {'cleanup_delete': ['RemoveEntries']}
    # 지난 것을 먼저 지우고(체크 -> 삭제 -> 확인), 그 다음에 새로 만들고 지웠다. 사람 것은 그대로다
    assert page.removed == ['OLD', 'NEW1'] and [r['expenseId'] for r in page.rows] == ['M1', 'P1']
    first_delete = page.clicked.index('CONFIRM')
    assert page.clicked[first_delete - 2:first_delete + 1] == ['[data-auto-m-tick="1"]', '[data-auto-m-del="1"]', 'CONFIRM']
    assert 'SAVEBTN' not in page.clicked[:first_delete] and page.clicked.count('CONFIRM') == 2
    assert test['saved'] and test['deleted'] and test['count_before'] == test['count_after'] == 2
    assert 'skipped' not in test and 'manual_steps' not in test
    shown = capsys.readouterr().out
    assert '지난 시험 경비를 지웠습니다' in shown and '시험 경비를 만들었습니다' in shown
    text = json.dumps(out, ensure_ascii=False)
    for secret in ('OLD', 'KRW 280', '2026-12-09', '12가3456'):
        assert secret not in text


def test_single_leftover_is_not_touched_without_start(monkeypatch):
    page = Concur(monkeypatch)
    leftover(page)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    test = m.run(survey_of(page))['test']
    assert test['confirmed'] is False and test['leftover_cleanup'] == {'found': 1, 'deleted': False}
    assert page.removed == [] and '[data-auto-m-tick="1"]' not in page.clicked


@pytest.mark.parametrize('more, word', [
    (lambda page: leftover(page, 'OLD2', day='2026-12-08'), '2건입니다'),                         # 둘 이상
    (lambda page: page.rows.append(summary('H1', 'PCARMILE', day='2026-12-09', amount=280)),      # 사람 것과 가를 수 없다
     '날짜와 금액이 같은 마일리지 경비가 또 있습니다'),
])
def test_ambiguous_leftovers_stop_without_asking_or_deleting(monkeypatch, more, word):
    page = Concur(monkeypatch)
    leftover(page)
    more(page)
    monkeypatch.setattr(console, 'confirm_action', never)
    test = m.run(survey_of(page))['test']
    assert test['ready'] is False and '지난 시험 경비' in test['skipped']
    assert test['manual_steps'] == list(m.LEFTOVER_STEPS) and word in test['leftover_cleanup']['not_attempted']
    assert page.removed == [] and '[data-auto-m-tick="1"]' not in page.clicked


def test_failed_leftover_cleanup_stops_before_creating_anything(monkeypatch, capsys):
    rows = {'tables': 1, 'checkboxes': 3, 'type_match': 2, 'amount_match': 0, 'date_match': 1, 'matching': 0,
            'checked_before': 0, 'how': 'checkbox_label'}
    page = Concur(monkeypatch, list_rows=rows)
    leftover(page)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    clean = test['leftover_cleanup']
    assert clean['found'] == 1 and clean['deleted'] is False and clean['pressed_delete'] is False
    assert clean['failed_at'] == '지우기 준비' and clean['delete_row'] == rows and clean['delete_requests'] == []
    assert '새로 만들지 않았습니다' in test['skipped'] and test['manual_steps'] == list(m.LEFTOVER_STEPS)
    assert 'saved' not in test and page.filled == [] and 'SAVEBTN' not in page.clicked and page.removed == []
    assert 'OLD' in [r['expenseId'] for r in page.rows]
    assert '지난 시험 경비가 남아 있어 새로 만들지 않습니다' in capsys.readouterr().out


def test_leftover_whose_comment_changed_since_planning_is_not_deleted(monkeypatch):
    page = Concur(monkeypatch)
    leftover(page)

    def confirm(message, action):
        page.comments['OLD'] = '사람이 고친 코멘트'        # 묻는 사이에 누가 그 경비를 고쳤다
        return True
    monkeypatch.setattr(console, 'confirm_action', confirm)
    test = m.run(survey_of(page))['test']
    assert test['leftover_cleanup']['failed_at'] == '지난 시험 경비 다시 확인'
    assert '아무것도 지우지 않았습니다' in test['leftover_cleanup']['stopped']
    assert page.removed == [] and '[data-auto-m-tick="1"]' not in page.clicked and 'SAVEBTN' not in page.clicked


def test_leftover_doubt_and_comment_of():
    old = {'expenseId': 'OLD', 'transactionDate': '2026-12-10T00:00:00', 'expenseType': {'code': 'PCARMILE'},
           'transactionAmount': {'value': 280, 'currencyCode': 'KRW'}}
    other = dict(old, expenseId='H1', transactionAmount={'value': 4700, 'currencyCode': 'KRW'})
    assert m.leftover_doubt([old], [old, other]) is None
    assert '2건' in m.leftover_doubt([old, other], [old, other])
    assert 'PCARMILE' in m.leftover_doubt([dict(old, expenseType={'code': 'MILEG'})], [old])
    assert '읽지 못했습니다' in m.leftover_doubt([dict(old, transactionAmount=None)], [old])
    assert '읽어 보지 못한' in m.leftover_doubt([old], [old, other], unread=1)
    assert '읽어 보지 못한' in m.leftover_doubt([old], [old] + [other] * m.LEFTOVER_SCAN)
    assert '또 있습니다' in m.leftover_doubt([old], [old, dict(old, expenseId='H2')])
    # 실측한 기존 경비의 코멘트 칸: {'__typename': 'StringValue', 'stringValue': ...} (키 순서는 문서마다 다르다)
    for value in ({'__typename': 'StringValue', 'stringValue': m.MARK}, {'stringValue': m.MARK, '__typename': 'StringValue'},
                  {'isValid': None, 'stringValue': m.MARK}, m.MARK):
        assert m.comment_of([{'id': 'other', 'value': 'x'}, {'id': 'comment', 'value': value}]) == m.MARK
    assert m.comment_of([{'id': 'comment', 'value': None}]) is None and m.comment_of([]) is None


def test_submitted_report_is_never_written(monkeypatch):
    page = Concur(monkeypatch)
    original = page.call

    def submitted(ctx, name, query, variables):
        if name == 'SurveyReportPage':
            return {'employee': {'expenseReport': {'reportDetails': {'id': 'D', 'meta': {'isSubmitted': True}}}}}
        return original(ctx, name, query, variables)
    monkeypatch.setattr(gq, 'call', submitted)
    monkeypatch.setattr(console, 'confirm_action', never)
    out = m.run(survey_of(page))
    assert '제출된 것으로' in out['test']['skipped'] and page.filled == []


def test_module_never_writes_by_api():
    from pathlib import Path
    text = Path(m.__file__).read_text(encoding='utf-8')
    body = text.split('"""', 2)[2]
    assert 'mutation' not in body
    for name in ('gq._write', 'save_fields', 'create_mileage', 'save_attendees', 'CREATE_EXPENSE', 'request.post'):
        assert name not in body
    source = Path(s.__file__).read_text(encoding='utf-8')
    assert source.count('api_survey_mileage.run(') == 1


# --- 화면 안 JS (머리 없는 브라우저) ---------------------------------------------
@pytest.fixture(scope='module')
def browser():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        chrome = pw.chromium.launch()
    except Exception as exc:
        pytest.skip(f'브라우저를 띄우지 못했습니다: {type(exc).__name__}')
    yield chrome
    chrome.close()
    pw.stop()


@pytest.fixture
def show(browser):
    page = browser.new_page()

    def render(body):
        page.set_content('<html><body>' + body + '</body></html>')
        return page
    yield render
    page.close()


BOX = 'style="position:fixed;top:10px;left:10px;width:400px;height:200px"'


def test_confirm_only_inside_a_new_delete_dialog(show):
    page = show(f'<div role="dialog" {BOX}><p>Delete this expense?</p><button>Cancel</button></div>'
                '<button>Delete</button>')
    page.evaluate(m.MARK_OLD_DIALOGS_JS)
    assert page.evaluate(m.CONFIRM_JS) is None                         # 원래 떠 있던 창, 단추도 창 밖
    page = show(f'<div role="dialog" {BOX}><p>Delete this expense?</p><button>Cancel</button></div>'
                '<button>Delete</button>')
    assert page.evaluate(m.CONFIRM_JS) is None                         # 창 안에 삭제 단추가 없다
    page = show(f'<div role="dialog" {BOX}><p>Delete?</p><textarea name="comment"></textarea>'
                '<button>Delete</button></div>')
    assert page.evaluate(m.CONFIRM_JS) is None                         # 경비 상세 폼을 품은 창
    page = show(f'<div role="dialog" {BOX}><p>Delete this expense?</p><button>Cancel</button>'
                '<button>Delete</button></div>')
    found = page.evaluate(m.CONFIRM_JS)
    assert found['button'] == 'Delete'
    assert page.locator(found['selector']).inner_text() == 'Delete'


def test_type_pick_skips_existing_rows_and_old_text(show):
    types = {'names': list(m.TYPE_NAMES), 'many': True}
    page = show('<table><tr><td><a href="#">Personal Car Mileage</a></td></tr></table>'
                f'<div role="dialog" {BOX}><button>Parking</button></div>')
    page.evaluate(m.MARK_OLD_TEXT_JS, list(m.TYPE_NAMES))
    assert page.evaluate(m.PICK_TEXT_JS, types) is None                 # 목록의 기존 경비 행은 누르지 않는다
    add = ("() => { const b = document.createElement('button'); b.innerText = 'Personal Car Mileage';"
           " document.querySelector('[role=dialog]').appendChild(b); }")
    page.evaluate(add)
    found = page.evaluate(m.PICK_TEXT_JS, types)
    assert found['name'] == 'Personal Car Mileage' and found['count'] == 1
    assert page.locator(found['selector']).inner_text() == 'Personal Car Mileage'
    page.evaluate(add)                                                  # 최근 사용 + 전체 목록: 같은 유형이다
    assert page.evaluate(m.PICK_TEXT_JS, types)['count'] == 2


def test_menu_item_must_be_unique_and_new(show):
    menu = {'names': list(m.NEW_EXPENSE_TEXTS)}
    page = show('<h1>New Expense</h1>')
    page.evaluate(m.MARK_OLD_TEXT_JS, list(m.NEW_EXPENSE_TEXTS))
    page.evaluate("() => document.body.insertAdjacentHTML('beforeend',"
                  " '<div role=\"menu\"><button>New Expense</button><button>New Expense</button></div>')")
    assert page.evaluate(m.PICK_TEXT_JS, menu) == {'ambiguous': 'New Expense', 'count': 2}


def test_add_and_delete_buttons_must_be_unique(show):
    page = show('<button data-nuiexp="add-expense-menu-button">Add</button>'
                '<button data-nuiexp="delete-expense">Delete</button><button data-nuiexp="delete-expense">Delete</button>')
    assert page.evaluate(m.ADD_BUTTON_JS) == '[data-auto-m-add="1"]'
    assert page.evaluate(m.DELETE_BUTTON_JS) == {'count': 2}
    dump = page.evaluate(m.FORM_DUMP_JS)
    assert 'add-expense-menu-button' in dump['hooks']


def test_screen_error_in_read_only_still_checks_the_count(monkeypatch):
    page = Concur(monkeypatch)
    real = page.click

    def broken(selector):
        if selector == 'NEW':
            raise RuntimeError('Timeout 15000ms exceeded')
        real(selector)
    page.click = broken
    monkeypatch.setattr(console, 'confirm_action', never)
    ro = m.run(survey_of(page))['read_only']
    assert 'RuntimeError' in ro['stopped'] and ro['opened'] is False
    assert ro['count_unchanged'] is True and page.visited[-1] == URL      # 리포트로 돌아와 경비 수를 대조했다


# --- 일곱 번째 실측: 화면이 스스로 보내는 MatchAvailableExpensesToReport ----------------
def test_page_sent_match_available_expenses_is_allowed_and_recorded(monkeypatch):
    page = Concur(monkeypatch, auto_match=True)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: False)
    out = m.run(survey_of(page))
    ro = out['read_only']
    assert ro['page_auto_writes'] == ['MatchAvailableExpensesToReport'] and ro['writes_seen'] == []
    assert out['test']['ready'] is True and out['test']['confirmed'] is False     # 막지 않고 물었다


def test_any_other_write_in_read_only_is_still_refused(monkeypatch):
    page = Concur(monkeypatch, auto_match=True)
    real = page.click

    def click(selector):
        real(selector)
        if selector == 'TYPE':  # 폼이 뜰 때 다른 쓰기
            page.emit({'operationName': 'SaveDraftEntry', 'query': SAVE_DOC.replace('SaveNewExpenseEntry', 'SaveDraftEntry'),
                       'variables': {'fields': {}}}, {'data': {}})
    page.click = click
    monkeypatch.setattr(console, 'confirm_action', never)
    out = m.run(survey_of(page))
    assert out['read_only']['writes_seen'] == ['SaveDraftEntry']
    assert out['read_only']['page_auto_writes'] == ['MatchAvailableExpensesToReport']
    assert 'SaveDraftEntry' in out['test']['skipped'] and 'Match' not in out['test']['skipped']


def test_match_available_expenses_is_allowed_only_as_that_one_mutation_while_navigating():
    docs = {'A': s.strip_literals(MATCH_DOC),
            'B': s.strip_literals(MATCH_DOC + '\n' + SAVE_DOC),                       # 다른 쓰기가 같은 문서에
            'C': s.strip_literals(MATCH_DOC.replace('MatchAvailableExpensesToReport(', 'Other('))}
    row = {'kind': 'graphql', 'is_read': False, 'call': 'MatchAvailableExpensesToReport', 'phase': 'leave', 'document': 'A'}
    assert m._is_page_auto_write(row, docs) is True
    assert m._is_page_auto_write(dict(row, phase='fill'), docs) is False                # 우리가 치는 동안이면 아니다
    assert m._is_page_auto_write(dict(row, phase='save'), docs) is False
    assert m._is_page_auto_write(dict(row, document='B'), docs) is False
    assert m._is_page_auto_write(dict(row, document='C'), docs) is False
    assert m._is_page_auto_write(dict(row, call='SaveNewExpenseEntry'), docs) is False


def test_screen_vehicle_list_that_does_not_match_uniquely_refuses_before_saving(monkeypatch, capsys):
    page = Concur(monkeypatch, screen_cars=('12가3456', '12가3456'))
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    assert test['saved'] is False and test['pressed_save'] is False and 'SAVEBTN' not in page.clicked
    assert '차량 선택지 2개' in test['stopped'] and test['failed_at'] == '입력' and page.keys == ['Escape']
    assert test['left_behind'] == 0 and 'manual_steps' not in test and page.filled == []


def test_missing_save_hook_never_presses_save(monkeypatch):
    page = Concur(monkeypatch)
    page.answers[m.SAVE_BUTTON_JS] = lambda a: {'count': 2}
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    assert test['pressed_save'] is False and 'exp-save-expense' in test['stopped'] and 'SAVE' not in page.clicked


FORM_HTML = (
    '<div data-nuiexp="field-transactionDate"><input id="transactionDate-date-input-field-input" type="text">'
    '<button>달력</button></div>'
    '<div data-nuiexp="field-fromLocation"><input type="text"></div>'
    '<div data-nuiexp="field-comment"><label>설명</label><textarea></textarea></div>'
    '<div data-nuiexp="field-twice"><input type="text"><input type="text"></div>'
    '<div data-nuiexp="field-carKey"><input data-nuiexp="field-carKey__input" aria-controls="cars" type="text"></div>'
    '<ul id="cars" role="listbox"><li role="option">12가3456</li><li role="option">34나5678 (회사)</li>'
    '<li role="option">34나5678 (개인)</li></ul>'
    '<ul role="listbox"><li role="option">99다0000</li></ul>'
    '<button data-nuiexp="exp-save-expense">Save</button>')


def test_form_hooks_find_one_input_each(show):
    page = show(FORM_HTML)
    date_box = page.evaluate(m.HOOK_INPUT_JS, {'hook': m.DATE_HOOK[0], 'id': m.DATE_HOOK[1]})
    assert page.locator(date_box['selector']).get_attribute('id') == 'transactionDate-date-input-field-input'
    assert page.evaluate(m.HOOK_INPUT_JS, {'hook': 'field-comment', 'id': None})['tag'] == 'textarea'
    assert page.evaluate(m.HOOK_INPUT_JS, {'hook': 'field-twice', 'id': None}) == {'hooks': 1, 'inputs': 2}
    assert page.evaluate(m.HOOK_INPUT_JS, {'hook': 'field-toLocation', 'id': None}) == {'hooks': 0}
    assert page.evaluate(m.SAVE_BUTTON_JS, m.SAVE_HOOK)['count'] == 1


def test_vehicle_option_must_match_uniquely_inside_the_linked_list(show):
    page = show(FORM_HTML)
    box = page.evaluate(m.VEHICLE_BOX_JS, list(m.VEHICLE_HOOKS))
    assert box['hook'] == 'field-carKey__input'
    pick = page.evaluate(m.VEHICLE_OPTION_JS, {'name': '12가3456', 'popper': m.VEHICLE_POPPER})
    assert pick['options'] == 3 and page.locator(pick['selector']).inner_text() == '12가3456'
    two = page.evaluate(m.VEHICLE_OPTION_JS, {'name': '34나5678', 'popper': m.VEHICLE_POPPER})
    assert 'selector' not in two and two['prefix'] == 2                       # 둘과 맞으면 고르지 않는다
    other = page.evaluate(m.VEHICLE_OPTION_JS, {'name': '99다0000', 'popper': m.VEHICLE_POPPER})
    assert 'selector' not in other                                             # 차량 칸과 이어지지 않은 목록


# --- 아홉 번째 실측: 지우기는 리포트 목록에서 그 줄 하나만 체크하고 ----------------------------
def test_ambiguous_rows_in_the_list_stop_before_ticking_anything(monkeypatch, capsys):
    rows = {'tables': 1, 'checkboxes': 4, 'type_match': 2, 'amount_match': 2, 'date_match': 2, 'matching': 2,
            'checked_before': 0, 'how': 'checkbox_label'}
    page = Concur(monkeypatch, list_rows=rows)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    assert test['saved'] and not test['deleted'] and not test['pressed_delete']
    assert '[data-auto-m-tick="1"]' not in page.clicked and '[data-auto-m-del="1"]' not in page.clicked
    assert test['failed_at'] == '지우기 준비' and '모두 맞는 것 2개' in test['stopped']
    assert test['delete_row'] == rows and test['left_behind'] == 1 and test['manual_steps'] == list(m.CLEANUP_STEPS)
    assert '손으로 지워 주세요' in capsys.readouterr().out


def test_missing_delete_button_after_ticking_stops_without_deleting(monkeypatch, capsys):
    page = Concur(monkeypatch, delete_button=False)
    monkeypatch.setattr(console, 'confirm_action', lambda message, action: True)
    test = m.run(survey_of(page))['test']
    assert '[data-auto-m-tick="1"]' in page.clicked and '[data-auto-m-del="1"]' not in page.clicked
    assert 'CONFIRM' not in page.clicked and not test['deleted'] and not test['pressed_delete']
    assert test['failed_at'] == '줄 체크' and '지우기 단추(delete-expense)를 하나로 찾지 못했습니다(0개)' in test['stopped']
    assert test['left_behind'] == 1 and test['manual_steps'] == list(m.CLEANUP_STEPS)
    assert '손으로 지워 주세요' in capsys.readouterr().out


def test_amount_texts():
    assert m._amount_texts({'value': 280, 'currencyCode': 'KRW'}) == ['KRW 280']
    assert m._amount_texts({'value': 28000.0, 'currencyCode': 'KRW'}) == ['KRW 28,000']
    assert m._amount_texts({'value': 1234.5, 'currencyCode': 'USD'}) == ['USD 1,234.50']
    assert m._amount_texts({'value': 280}) == [] and m._amount_texts(None) == [] and m._amount_texts({'value': True,
                                                                                                    'currencyCode': 'KRW'}) == []


def test_type_names_take_the_entry_name_and_the_screen_name():
    entry = {'expenseType': {'name': 'Personal Car Mileage'}}
    assert m._type_names(entry, {'type_item': '자동차 마일리지'}) == ['Personal Car Mileage', '자동차 마일리지']
    assert m._type_names({'expenseType': {'name': '자동차 마일리지'}}, {'type_item': '자동차 마일리지'}) == ['자동차 마일리지']
    assert m._type_names({}, {}) == []


# 실측 모양: 행 틀 없이 체크박스만(라벨로 무엇인지 안다). 모두 선택은 exp-chk-all-entries 안.
def _box(label, extra=''):
    return f'<div class="cell"><input type="checkbox" aria-label="{label}" {extra}></div>'


def _table(*boxes, all_on=False, all_hook=True):
    head = (f'<span {"data-nuiexp=exp-chk-all-entries" if all_hook else ""}><input type="checkbox"'
            f'{" checked" if all_on else ""} aria-label="모든 행 선택"></span>')
    return ('<button data-nuiexp="delete-expense" disabled>삭제</button>'
            '<div data-nuiexp="report-entries-table">' + head + ''.join(boxes) + '</div>')


NEW_BOX = '경비, 자동차 마일리지, KRW 280, 날짜, 2026-12-10 선택'
Q = {'date': '2026-12-10', 'amounts': ['KRW 280'], 'types': ['Personal Car Mileage', '자동차 마일리지']}


def test_checkbox_pick_ticks_only_the_new_mileage_checkbox(show):
    page = show(_table(_box('경비, 주차비, KRW 280, 날짜, 2026-12-10 선택'), _box(NEW_BOX),
                       _box('경비, 자동차 마일리지, KRW 2,800, 날짜, 2026-12-10 선택'),
                       _box('경비, 자동차 마일리지, KRW 280.50, 날짜, 2026-12-10 선택'),
                       _box('경비, 자동차 마일리지, KRW 28,000, 날짜, 2026-11-03 선택')))
    found = page.evaluate(m.ROW_PICK_JS, Q)
    assert found['selector'] == '[data-auto-m-tick="1"]' and found['how'] == 'checkbox_label'
    assert found['tables'] == 1 and found['checkboxes'] == 5 and found['labelled'] == 5   # 모두 선택은 뺐다
    assert found['type_match'] == 4 and found['amount_match'] == 2 and found['date_match'] == 4
    assert found['matching'] == 1 and found['checked_before'] == 0 and found['page_matching'] == 1
    assert page.locator('[data-auto-m-box="1"]').get_attribute('aria-label') == NEW_BOX
    assert page.evaluate(m.ROW_CHECKED_JS)['ok'] is False                  # 아직 아무것도 체크하지 않았다
    page.click(found['selector'])
    assert page.evaluate(m.ROW_CHECKED_JS) == {'ok': True, 'checked': 1, 'ours': True, 'all': False}
    page.click('[aria-label="경비, 주차비, KRW 280, 날짜, 2026-12-10 선택"]')  # 다른 것도 체크되면 지우지 않는다
    assert page.evaluate(m.ROW_CHECKED_JS)['ok'] is False


def test_checkbox_pick_matches_the_english_type_name_and_label_element(show):
    page = show(_table('<label><input type="checkbox" id="c1"> Expense, Personal Car Mileage, KRW 1,280, '
                       'Date, 2026-12-10 select</label>'))
    q = dict(Q, amounts=['KRW 1,280'])
    found = page.evaluate(m.ROW_PICK_JS, q)
    assert found['matching'] == 1 and found['selector']


def test_select_all_is_excluded_even_without_its_hook(show):
    page = show(_table(_box(NEW_BOX), all_hook=False))
    found = page.evaluate(m.ROW_PICK_JS, Q)
    assert found['checkboxes'] == 1 and found['selector']
    page.click('[aria-label="모든 행 선택"]')
    page.click(found['selector'])
    assert page.evaluate(m.ROW_CHECKED_JS)['ok'] is False                  # 모두 선택이 켜지면 지우지 않는다


@pytest.mark.parametrize('body', [
    _table(_box(NEW_BOX), _box(NEW_BOX)),                                    # 같은 라벨이 둘
    _table(_box('경비, 자동차 마일리지, KRW 300, 날짜, 2026-12-10 선택')),      # 금액이 다르다
    _table(_box('경비, 주차비, KRW 280, 날짜, 2026-12-10 선택')),              # 유형이 다르다
    _table(_box('경비, 자동차 마일리지, KRW 280, 날짜, 2026-12-09 선택')),      # 날짜가 다르다
    _table(_box(NEW_BOX), all_on=True),                                      # 모두 선택이 이미 켜져 있다
    _table(_box(NEW_BOX)) + _table(_box(NEW_BOX)),                           # 목록 표가 둘
    _box(NEW_BOX),                                                           # 목록 표 밖의 체크박스
])
def test_checkbox_pick_refuses_when_not_unique(show, body):
    page = show(body)
    found = page.evaluate(m.ROW_PICK_JS, Q)
    assert 'selector' not in found and page.locator('[data-auto-m-tick]').count() == 0


def test_checkbox_pick_refuses_when_something_is_already_checked(show):
    page = show(_table(_box(NEW_BOX), _box('경비, 주차비, KRW 1, 날짜, 2026-12-01 선택', 'checked')))
    found = page.evaluate(m.ROW_PICK_JS, Q)
    assert found['checked_before'] == 1 and found['matching'] == 1 and 'selector' not in found


def test_차량_요율_관계는_이름과_금액_없이_남긴다():
    """2026-12-10: 계획 470원/km 인데 Concur 는 280원/km. 어느 차량이 어느 요율인지 관계만 남긴다."""
    def car(key, rate):
        return {'CarKey': key, 'DistanceToDate': 1, 'IsDeleted': 'N',
                'CarRateTypes': {'CarRateType': {'CarRates': {'CarRate': {'Rate': rate, 'StartDate': None}}}}}
    configs = {'Car_GetCarConfigs': {'CarConfigs': {'CarConfig': {'CarDetails': {'CarDetail': [
        car(11, '280'), car(22, '999'), {'CarKey': 33, 'CarRateTypes': {'CarRateType': '?'}}]}}}}}
    fields = [{'id': 'carKey', 'options': VEHICLES + [{'id': '33', 'value': '비밀차'}]}]
    registered = [{'vehicle': '12가3456', 'kind': 'long', 'rate': '470'}]
    got = m.vehicle_rate_relations(configs, fields, registered)
    assert got['car_count'] == 3
    first, second, third = got['cars']
    assert first['registered_kind'] == ['long'] and first['rates_parsed'] == ['=long']
    assert second['registered_kind'] is None and second['rates_parsed'] == ['other']
    assert third['rates_parsed'] is None and third['option_found'] is True
    assert first['rate_types_shape']['CarRateType']['CarRates']['CarRate']['Rate'] == '=long'
    text = json.dumps(got, ensure_ascii=False)
    assert '12가3456' not in text and '비밀차' not in text and '999' not in text
