"""화면이 보내는 GetAttendeesByPredictiveSearch 문서 그대로 (2026-12-10 여섯 번째 실측, 2926자).

참석자 검색(`concur_graphql.search_attendees`)이 쓴다. 출처는 inspect-out/survey6-search.json 이다
(inspect-out 은 git 에 넣지 않으므로 문서를 여기에 옮겨 둔다).
**한 글자도 고치지 않는다.** 우리가 줄여 만든 문서는 실제 계정에서 HTTP 400 이었다.
고쳐지면 tests/test_graphql_attendee_search.py 의 해시가 잡는다.

`$userId` 의 기본값 `"<str>"` 은 조사가 실제 값을 가린 자리다. 그 글자 그대로 둔다 -
그래서 **userId 는 반드시 변수로 넘긴다**(기본값에 기대면 가린 글자가 간다).
"""

SHA256 = '6e735ca78cd168f80ba229a19642155709b2acff2343a61fc127e2e1cad759c1'

DOCUMENT = '''fragment AttendeeDetailsFragment on AttendeeDetails {
  atnKey
  atnTypeKey
  atnTypeId
  atnTypeName
  atnTypeCode
  id
  lastName
  company
  firstName
  mi
  preferredName
  emailAddress
  rowKey
  title
  suffix
  crnKey
  isDeleted
  externalId
  hasExceptionsYtd
  hasExceptionsPrevYear
  totalAmountYtd
  totalAmountPrevYear
  isAllowedOnExpenseType(allowedAtnTypeKeys: $allowedAtnTypeKeys)
  ownerId
  custom1
  custom1Name
  custom1ListItemId
  custom2
  custom2Name
  custom2ListItemId
  custom3
  custom3Name
  custom3ListItemId
  custom4
  custom4Name
  custom4ListItemId
  custom5
  custom5Name
  custom5ListItemId
  custom6
  custom6Name
  custom6ListItemId
  custom7
  custom7Name
  custom7ListItemId
  custom8
  custom8Name
  custom8ListItemId
  custom9
  custom9Name
  custom9ListItemId
  custom10
  custom10Name
  custom10ListItemId
  custom11
  custom11Name
  custom11ListItemId
  custom12
  custom12Name
  custom12ListItemId
  custom13
  custom13Name
  custom13ListItemId
  custom14
  custom14Name
  custom14ListItemId
  custom15
  custom15Name
  custom15ListItemId
  custom16
  custom16Name
  custom16ListItemId
  custom17
  custom17Name
  custom17ListItemId
  custom18
  custom18Name
  custom18ListItemId
  custom19
  custom19Name
  custom19ListItemId
  custom20
  custom20Name
  custom20ListItemId
  custom21
  custom21Name
  custom21ListItemId
  custom22
  custom22Name
  custom22ListItemId
  custom23
  custom23Name
  custom23ListItemId
  custom24
  custom24Name
  custom24ListItemId
  custom25
  custom25Name
  custom25ListItemId
  __typename
}

fragment CompactAttendeeFragment on CompactAttendee {
  atnKey
  atnTypeKey
  atnTypeId
  atnTypeName
  atnTypeCode
  id
  lastName
  company
  firstName
  mi
  preferredName
  emailAddress
  title
  suffix
  isFavorite
  isPreEmp
  instanceCount
  versionNumber
  details(userId: $userId) @include(if: $includeAttendeeDetails) {
    ...AttendeeDetailsFragment
    __typename
  }
  __typename
}

fragment AttendeeGroupDetailsFragment on GroupDetails {
  id
  category
  name
  count
  grpKey
  rowKey
  attendeeDetails {
    ...AttendeeDetailsFragment
    __typename
  }
  __typename
}

fragment AttendeeGroupFragment on AttendeeGroup {
  id
  name
  category
  details(userId: $userId) @include(if: $includeAttendeeDetails) {
    ...AttendeeGroupDetailsFragment
    __typename
  }
  __typename
}

query GetAttendeesByPredictiveSearch($searchTerms: String!, $includeInactiveEmp: Boolean!, $includeAtnTypeKeys: [Int!]!, $allowedAtnTypeKeys: [Int!]!, $excludeKeys: [String!]!, $includeAttendeeDetails: Boolean = false, $userId: String = "<str>") {
  attendeesByPredictiveSearch(
    searchTerms: $searchTerms
    includeInactiveEmp: $includeInactiveEmp
    includeAtnTypeKeys: $includeAtnTypeKeys
    excludeKeys: $excludeKeys
  ) {
    attendees {
      ...CompactAttendeeFragment
      ...AttendeeGroupFragment
      __typename
    }
    __typename
  }
}'''
