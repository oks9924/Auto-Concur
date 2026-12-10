"""화면이 보내는 SaveExpenseAttendees 문서 그대로 (2026-12-10 survey11 실측, 275자).

참석자 저장(`concur_graphql.save_attendees`)이 쓴다. 출처는 inspect-out/survey11.json 의
`test_data.attendee.add.calls.documents` 다(넣기·빼기 두 번 모두 같은 문서였다).
**한 글자도 고치지 않는다.** `@skip(if: $skip)` 가 없으므로 사전검증(dry run)은 못 한다 - 대신
보내기 전에 값을 전부 정하고, 하나라도 못 정하면 보내지 않는다.

`saveAttendeesLegacy` 는 참석자 목록을 **통째로 교체한다**(빼기에서 화면이 `attendees: []` 를 보냈다).
고쳐지면 tests/test_graphql_attendees.py 의 해시가 잡는다.
"""

SHA256 = '44b226d3c3e5dceb0b25de167cf66ba75052d3367c9b332e9a815be86e36261e'

DOCUMENT = '''mutation SaveExpenseAttendees($userId: String!, $contextRole: ContextRoleType!, $params: SaveAttendeesLegacyParams!) {
  employee(userId: $userId, contextRole: $contextRole) {
    saveAttendeesLegacy(params: $params) {
      status
      __typename
    }
    __typename
  }
}'''
