"""참석자 검색을 화면이 보내는 문서 그대로 보낸다 (2026-12-10 여섯 번째 실측).

우리가 줄여 만든 문서는 실제 계정에서 HTTP 400 이었다. 검색은 읽기이고, 실패는 전부
NotSent 다 - 화면 경로가 이어받는다. 고르기는 유일할 때만 한다.
"""
import hashlib

import pytest

from src import concur_attendee_search_document as doc
from src import concur_graphql as gq


class Res:
    def __init__(self, body, status=200):
        self._body, self.status = body, status

    @property
    def ok(self):
        return 200 <= self.status < 300

    def json(self):
        return self._body

    def text(self):
        return ''


class Page:
    url = 'https://eu2.concursolutions.com/nui/expense/reports/R1/expenses'

    def __init__(self, replies):
        sent = self.sent = []
        self.replies = replies

        class Req:
            @staticmethod
            def post(url, **kw):
                sent.append((url, kw))
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        self.context = type('C', (), {'request': Req()})()

    def searches(self):
        return [kw['data'] for _, kw in self.sent
                if kw['data'].get('operationName') == 'GetAttendeesByPredictiveSearch']


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    gq.forget()
    gq._TOLD.clear()
    gq._IDS.clear()
    gq._EMP_KEYS.clear()
    gq._NARROWED.clear()
    monkeypatch.setattr(gq, 'ATTENDEE_TYPE_KEYS', ())
    monkeypatch.setattr(gq, 'ids', lambda page: ('R1', 'U1', 'TRAVELER'))
    monkeypatch.setattr(gq, 'emp_key', lambda page: 'EK1')


def compact(key, **over):
    """화면 문서가 주는 CompactAttendee 한 건 (2026-12-10 응답 모양)."""
    one = {'atnKey': key, 'atnTypeKey': 2, 'atnTypeId': 'T2', 'atnTypeName': 'Employee',
           'atnTypeCode': 'SYSEMP', 'id': 'ID-' + key, 'lastName': None, 'company': None,
           'firstName': None, 'mi': None, 'preferredName': None, 'emailAddress': None,
           'title': None, 'suffix': None, 'isFavorite': False, 'isPreEmp': False,
           'instanceCount': 1, 'versionNumber': 7, '__typename': 'CompactAttendee'}
    one.update(over)
    return one


GROUP = {'id': 'G1', 'name': 'My Team', 'category': 'TEAM', '__typename': 'AttendeeGroup'}


def found(*people):
    return Res({'data': {'attendeesByPredictiveSearch': {'attendees': list(people)}}})


REFUSED = Res({'errors': [{'message': 'An error occurred'}]}, 400)
TEN = [1, 2, 3, 2000, 2001, 2003, 2004, 2005, 2006, 2007]


def types(*records):
    return Res({'attendee_GetAttendeeTypes': {'records': list(records)}})


TYPES = types(
    {'atnTypeKey': 1, 'atnTypeCode': 'BUSGUEST', 'name': 'Business Guest', 'isIncluded': 'Y'},
    {'atnTypeKey': 2, 'atnTypeCode': 'SYSEMP', 'name': 'Employee', 'isIncluded': 'Y'},
    {'atnTypeKey': 3, 'atnTypeCode': 'SPOUSE', 'name': 'Spouse', 'isIncluded': 'Y'},
    {'atnTypeKey': 2000, 'atnTypeCode': 'HCP', 'name': 'Health Care', 'isIncluded': 'Y'},
    {'atnTypeKey': 2001, 'atnTypeCode': 'EMPL2', 'name': 'Staff', 'isIncluded': True},
    {'atnTypeKey': 2003, 'atnTypeCode': 'EMPOLD', 'name': 'Old staff', 'isIncluded': 'N'},
    {'atnTypeKey': 2004, 'atnTypeCode': 'GUEST9', 'name': 'Gone', 'isDeleted': 'Y'},
)


# --- 문서 ------------------------------------------------------------------

def test_문서는_화면이_보낸_그대로다():
    digest = hashlib.sha256(doc.DOCUMENT.encode()).hexdigest()
    assert digest == doc.SHA256 == '6e735ca78cd168f80ba229a19642155709b2acff2343a61fc127e2e1cad759c1'
    assert len(doc.DOCUMENT) == 2926
    assert doc.DOCUMENT.startswith('fragment AttendeeDetailsFragment on AttendeeDetails {')
    assert gq.SEARCH_ATTENDEES is doc.DOCUMENT


# --- 보내는 변수 ------------------------------------------------------------

def test_화면이_보낸_변수_꼴_그대로_보낸다():
    page = Page([found(compact('K1'))])
    assert [a['atnKey'] for a in gq.search_attendees(page, 'kyungsik', [2, 2001])] == ['K1']
    url, kw = page.sent[0]
    assert url == gq.ENDPOINT and len(page.sent) == 1
    assert kw['data'] == {
        'operationName': 'GetAttendeesByPredictiveSearch', 'query': doc.DOCUMENT,
        'variables': {'includeAttendeeDetails': False, 'userId': 'U1', 'searchTerms': 'kyungsik',
                      'includeInactiveEmp': False, 'includeAtnTypeKeys': [2, 2001],
                      'excludeKeys': [], 'allowedAtnTypeKeys': [2, 2001]}}


def test_정해_둔_유형_키가_먼저다(monkeypatch):
    monkeypatch.setattr(gq, 'ATTENDEE_TYPE_KEYS', (2, 2001))
    monkeypatch.setattr(gq, 'attendee_type_keys',
                        lambda page, uid: pytest.fail('정해 둔 키가 있으면 유형 목록을 묻지 않는다'))
    page = Page([found()])
    assert gq.search_type_keys(page, 'U1') == [2, 2001]
    assert gq.search_attendees(page, 'a', TEN) == []
    sent = page.searches()[0]['variables']
    assert sent['includeAtnTypeKeys'] == sent['allowedAtnTypeKeys'] == [2, 2001]


def test_정해_둔_키가_없으면_유형_목록의_키를_쓴다(monkeypatch):
    monkeypatch.setattr(gq, 'attendee_type_keys', lambda page, uid: TEN)
    assert gq.search_type_keys(None, 'U1') == TEN


def test_묶음은_후보가_아니다():
    page = Page([found(GROUP, compact('K1'), {'atnKey': None})])
    assert [a['atnKey'] for a in gq.search_attendees(page, 'a', [2])] == ['K1']


# --- 400 이면 한 번 좁혀서 다시 ----------------------------------------------

def test_전체_목록이_400_이면_직원_손님_유형으로_한_번_다시_묻는다():
    page = Page([REFUSED, TYPES, found(compact('K1'))])
    assert [a['atnKey'] for a in gq.search_attendees(page, 'a', TEN)] == ['K1']
    first, second = page.searches()
    assert first['variables']['includeAtnTypeKeys'] == TEN
    # 코드에 EMP·GUEST 가 있고, isIncluded 가 'N' 이 아니고, 지워지지 않은 것
    assert second['variables']['includeAtnTypeKeys'] == [1, 2, 2001]
    assert second['variables']['allowedAtnTypeKeys'] == [1, 2, 2001]
    assert second['query'] == doc.DOCUMENT
    # 다시 묻는 것도 읽기뿐이다 - 검색 둘과 유형 목록 하나
    assert len(page.sent) == 3 and page.sent[1][1]['data']['method'] == 'GetAttendeeTypes'


def test_좁혀서_된_세션은_다음_사람부터_바로_좁힌_키로_묻는다():
    page = Page([REFUSED, TYPES, found(compact('K1')), found(compact('K2'))])
    gq.search_attendees(page, 'a', TEN)
    assert [a['atnKey'] for a in gq.search_attendees(page, 'b', TEN)] == ['K2']
    assert [s['variables']['includeAtnTypeKeys'] for s in page.searches()] == [TEN, [1, 2, 2001], [1, 2, 2001]]


def test_좁힌_것도_400_이면_NotSent_이고_더_묻지_않는다():
    page = Page([REFUSED, TYPES, REFUSED])
    with pytest.raises(gq.NotSent, match='모두 안 됐습니다'):
        gq.search_attendees(page, 'a', TEN)
    assert len(page.searches()) == 2 and gq._NARROWED == {}


def test_좁힐_것이_없으면_다시_묻지_않는다():
    page = Page([REFUSED, types({'atnTypeKey': 3, 'atnTypeCode': 'SPOUSE'})])
    with pytest.raises(gq.NotSent, match='좁히지 못했습니다'):
        gq.search_attendees(page, 'a', TEN)
    page = Page([REFUSED, TYPES])            # 좁혀도 같은 목록이면 같은 400 이다
    with pytest.raises(gq.NotSent, match='좁히지 못했습니다'):
        gq.search_attendees(page, 'a', [1, 2, 2001])
    assert len(page.searches()) == 1


def test_정해_둔_키가_400_이면_다시_묻지_않는다(monkeypatch):
    monkeypatch.setattr(gq, 'ATTENDEE_TYPE_KEYS', (2, 2001))
    page = Page([REFUSED])
    with pytest.raises(gq.NotSent, match='HTTP 400'):
        gq.search_attendees(page, 'a', TEN)
    assert len(page.sent) == 1


# --- 실패는 전부 NotSent ----------------------------------------------------

@pytest.mark.parametrize('reply', [
    Res({}, 500),                                                   # 400 이 아닌 거절
    Res({'errors': [{'message': 'no'}]}),                           # 200 인데 오류
    Res({'data': {'attendeesByPredictiveSearch': None}}),           # 모르는 모양
    Res({'data': {'attendeesByPredictiveSearch': {'attendees': None}}}),
    RuntimeError('network'),
])
def test_실패는_NotSent_이고_다시_묻지_않는다(reply):
    page = Page([reply])
    with pytest.raises(gq.NotSent):
        gq.search_attendees(page, 'a', TEN)
    assert len(page.sent) == 1


def test_유형_키가_없으면_보내지_않는다():
    page = Page([])
    with pytest.raises(gq.NotSent, match='유형 키가 없습니다'):
        gq.search_attendees(page, 'a', [])
    assert page.sent == []


def test_userId_를_못_읽으면_보내지_않는다(monkeypatch):
    def fail(page):
        raise gq.NotSent('지금 화면에서 리포트 ID를 알 수 없습니다')
    monkeypatch.setattr(gq, 'ids', fail)
    page = Page([])
    with pytest.raises(gq.NotSent):
        gq.search_attendees(page, 'a', TEN)
    assert page.sent == []


def test_유형_목록을_못_읽어도_NotSent(monkeypatch):
    page = Page([REFUSED, Res({}, 500), Res({}, 500), Res({}, 500), Res({}, 500)])
    with pytest.raises(gq.NotSent, match='참석자 유형 목록이 비어 있습니다'):
        gq.search_attendees(page, 'a', TEN)
    assert len(page.searches()) == 1


# --- 새 응답 모양에서 고르기 --------------------------------------------------

OH = compact('K1', firstName='Kyungsik', lastName='Oh', emailAddress='Kyungsik.Oh@example.com')
OH_PREFERRED = compact('K4', preferredName='Oh, Kyungsik')           # 이름이 preferredName 에만
HONG = compact('K2', firstName='Gildong', lastName='Hong', preferredName='Hong Gildong',
               emailAddress='hong.gildong@example.com')
OTHER_OH = compact('K3', firstName='Kyungsoo', lastName='Oh', emailAddress='kyungsoo.oh@example.com')


def test_메일은_emailAddress_로_맞춘다():
    assert gq.pick_attendee('kyungsik.oh@example.com', [OH, HONG, OTHER_OH]) is OH
    assert gq.pick_attendee('kyungsik.oh', [OH, HONG, OTHER_OH]) is OH


def test_이름이_preferredName_에만_있어도_고른다():
    assert gq.pick_attendee('Oh Kyungsik', [OH_PREFERRED, HONG]) is OH_PREFERRED
    assert gq.pick_attendee('kyungsik.oh', [OH_PREFERRED, HONG]) is OH_PREFERRED


def test_이름이_firstName_lastName_에만_있어도_고른다():
    only_names = compact('K5', firstName='Gildong', lastName='Hong')
    assert gq.pick_attendee('Hong Gildong', [only_names, OH]) is only_names


def test_여럿이_맞으면_고르지_않는다():
    assert gq.pick_attendee('Oh', [OH, OTHER_OH]) is None                       # 이름 둘
    assert gq.pick_attendee('Oh Kyungsik', [OH, OH_PREFERRED]) is None          # 같은 이름, 다른 사람
    twin = compact('K6', emailAddress='kyungsik.oh@other.com')
    assert gq.pick_attendee('kyungsik.oh', [OH, twin]) is None                  # 메일 계정 이름 둘
    assert gq.pick_attendee('kyungsik.oh@example.com', [OH, twin]) is None


def test_이름도_메일도_없는_후보는_고르지_않는다():
    assert gq.pick_attendee('Oh', [compact('K7')]) is None
    assert gq.pick_attendee('Oh', [compact('K8', firstName=7, preferredName=['Oh'])]) is None
    assert gq.pick_attendee('없는사람', [OH, HONG]) is None
    assert gq.pick_attendee('', [OH]) is None


def test_고른_사람은_저장이_쓰는_값을_들고_있다():
    """저장 경로는 건드리지 않았다. 그쪽이 읽는 키가 새 모양에도 있는지만 본다."""
    one = gq.pick_attendee('kyungsik.oh', [OH])
    assert (one['atnKey'], one['atnTypeCode'], one['versionNumber']) == ('K1', 'SYSEMP', 7)
