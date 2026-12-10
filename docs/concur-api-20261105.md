# Concur가 실제로 쓰는 계층 (2026-11-05 실측)

`python -m src.record_calls` 1회차 기록(168줄 / 호출 162건)에서 나온 것. 값은 기록하지
않았고 모양만 봤다. 원본은 각자 PC의 `inspect-out/calls-*.jsonl`(커밋하지 않는다).

## 한 줄 결론

**찾던 JSON 계층이 있다. GraphQL이다.** 지금 C단계가 화면에서 긁어내려고 쓰는 코드의
대부분은 한 계층 아래에서 기계값으로 그냥 온다.

| | |
|---|---|
| 경비 데이터 | `www-eu2.api.concursolutions.com/spend-graphql/graphql` (78회) |
| 공통 데이터 | `/cds/graphql` (5회) |
| 영수증 업로드 | `/spend-graphql/upload` → 202 (1회) |
| 카드 피드 목록 | `/smartexpense/v4/users/{id}/context/TRAVELER/smartexpenses` |
| **구형 .NET** | `eu2.concursolutions.com/expense/expenseDotNet/Proxy/expenseRouter.ashx` (17회) |

## 날짜는 ISO다 — 추론 기계가 필요 없다

| 키 | 관측 | 종류 |
|---|---|---|
| `transactionDate` | 43회 | `date-iso` |
| `hotelCheckinDate` | 7회 | `date-iso` |
| `hotelCheckoutDate` | 7회 | `date-iso` |
| `reportDate` | 1회 | `date-iso` |

**168줄 전체에 `date-slash`·`date-dot`이 하나도 없다.** `10/09/2026` 모호성은 표현
계층에서만 생긴다. 숙박 입실·퇴실도 `hotelCheckinDate`/`hotelCheckoutDate` 라는
독립 필드로, 날짜 범위 입력칸 하나에 서식 맞춰 넣는 일이 아니다.

## 금액은 정수 + 통화코드다

`{"value": int, "currencyCode": "KRW"}` 꼴. `value: int` 109회, `currencyCode` 122회.
**`number-grouped`(`1,234.00` 꼴)가 0건이다.** `1,234.00` vs `1.234,00` 설정이 무의미해진다.

## 작전 목록 (응답 `data` 하위 키 = 작전 이름)

읽기: `reportEntriesDetails`, `employee.expenseReport.entry`, `existingExpenseForm`,
`newExpenseForm`, `expenseTypesForReport`, `expenseTypeFilters`, `receiptTypes`,
`paymentTypes`, `currencies`, `countries`, `siteSettings`, `userPermissions`,
`attendeeSettings`, `attendeesMetaData`, `mruAttendees`, `processingReceipts`,
`combineRoomRateAndTaxes`, `reportExceptions`, `entryExceptions`

쓰기: **`updateExpense`**, `createExpense`, **`createSameRoomRateItemizations`**,
`CDS_addRecentExpenseTypes`, `CDS_addRecentLocation`, `CDS_addMultipleRecentLists`

검색: **`attendeesByPredictiveSearch`**

## 경비 목록 한 행 (`reportEntriesDetails.entries[]`)

```
expenseId, summary {
  id, transactionDate(date-iso), transactionAmount{value:int, currencyCode},
  postedAmount, approvedAmount, claimedAmount,
  vendor{description}, expenseType{id, code, name},
  attendeeCount:int, parentExpenseId, receiptImageId, eReceiptImageId, rpeKey,
  isImageRequired, isPaperReceiptRequired, isPersonalExpense,
  meta { hasReceiptImage, hasItemizations, hasAttendees, hasExceptions,
         hasBlockingExceptions, hasComments, hasAllocation, canDelete,
         hasSourceCreditCard, hasSourceEReceipt, hasSourceExpenseIt, ... }
}
```

이 한 응답이 `concur_rows.READ_ROWS_JS`(90줄 JS)와 그 뒤의 것들을 대신한다.

- 행 탐색·셀 위치 추정 → 배열 순회
- 금액을 스크린리더 요약에서 긁던 것 → `transactionAmount.value`
- `aria-rowcount` vs 보이는 행 수 경쟁, `경비 ID 누락/중복` → 응답은 다 왔거나 안 왔거나
- 영수증 유무 판정(`rcpt-btn-attach-receipt` vs `receipt-thumbnail-button-*` 오판) →
  `meta.hasReceiptImage` + `receiptImageId`
- 명세 자식 행 구분 → `parentExpenseId`

## 저장은 희소 업데이트다 (`updateExpense`)

실측된 두 번의 `fields`:

```
{ expenseTypeId, receiptTypeId, custom14{listItemId, value} }   # 유형 변경
{ businessPurpose, comment }                                     # 목적·코멘트
```

**보낸 필드만 바뀐다.** 저장소의 "빈칸은 Concur의 현재 값을 유지한다는 뜻" 정책이
API에 그대로 있다. 같은 variables에 `attendees`, `taxFields`가 최상위로 들어가고
`shouldCopyDownFields`, `updateRecentExpenseType` 같은 스위치가 붙는다.

## 응답이 곧 검증이다

`updateExpense` 응답이 `entry` 와 `entryExceptions` 를 **같이** 준다. 별도로
`reportExceptions.entryExceptions[]` 도 있다. 즉 "저장했는가"와 "Concur가 퇴짜를
놨는가"가 한 응답에 있다. 지금처럼 저장 누른 뒤 화면을 다시 읽어 추측할 필요가 없다.
`날짜 범위 닫기`·`유효한 정보를 제공해야 합니다` 류가 구조화된 예외로 온다.

## 숙박 명세

`createSameRoomRateItemizations` — **"가격 동일"이 작전 이름에 박혀 있다.** 응답은
`entry.itemizations[]` + `itemizationsExceptions[]`. `combineRoomRateAndTaxes` 조회도
따로 있다. 콤보박스·1박 예외·숨은 저장 버튼·패널 클릭 가로채기가 전부 사라지는 자리다.

## 참석자

`attendeesByPredictiveSearch` → `attendees[]`:

```
atnKey, id, atnTypeKey, atnTypeId, atnTypeName, atnTypeCode,
firstName, lastName, mi, preferredName, emailAddress,
company, title, suffix, isFavorite, versionNumber
```

- **`emailAddress` 가 필드로 온다.** 지금은 `kyungsik.oh@example.com` 에서 도메인을
  떼고 화면 이름과 토막 대조(`name_matches`)를 하는데, 여기서는 메일 주소로 정확히
  대조할 수 있다. 토막 대조가 필요 없어진다.
- `isFavorite` — `attendee_favorites.json` 이 흉내내던 것이 원래 있다.
- **`versionNumber` 가 있다.** 낙관적 동시성 제어다. "참석자가 통째로 지워진" 사고
  (실제로 한 번 냈다)를 구조적으로 막을 수 있는 수단이다.

## 영수증 첨부

```
POST /spend-graphql/upload   FormData{file}  -> 202 {imageId, href, id}
```

그 다음 `imageId` 를 엔트리에 붙이는 mutation(1회차에서 이름 미확정). 깨끗한 두 단계다.
"영수증이 제일 안 깨끗할 것"이라던 예상은 틀렸다.

## 좋은 소식 둘

1. **persisted query가 아니다.** 질의문을 통째로 보낸다(`persistedQuery` 0건,
   `sha256Hash` 0건). 해시만 보내면 같은 호출을 만들기가 훨씬 어려웠다.
2. GraphQL은 스스로를 설명한다. `operationName` + 타입 붙은 질의문이 호출마다 붙어
   다니고, 변경은 `mutation` 으로 명시되고, 오류가 구조화돼서 온다.

## 작전 이름 전체 (2회차 실측, 2026-11-05)

C단계가 하는 일에 **전부 대응되는 작전이 있다.**

| C단계가 하는 일 | 지금 (DOM) | GraphQL 작전 |
|---|---|---|
| 경비 목록 읽기 | `READ_ROWS_JS` 90줄 | `GetExistingExpenseEntries`, `GetReportExceptionsAndEntries` |
| 경비 하나 상세 | `concur_detail.DETAIL_JS` | `GetExistingExpenseEntry` (5회) |
| 목적·코멘트·유형 저장 | 저장 버튼 찾기·클릭 | **`UpdateExistingExpenseEntry`** |
| 참석자 검색 | 콤보박스 + 토막 이름 대조 | `GetAttendeesByPredictiveSearch`, `GetMRUAttendees` |
| 참석자 저장 | 추가 버튼·저장 (삭제 사고 낸 자리) | **`SaveExpenseAttendees`** |
| 숙박 명세 | 콤보박스·1박 예외·숨은 저장버튼 | `GetNewItemizationForm` → **`CreateSameRoomRateMutation`** |
| 영수증 첨부 | `set_input_files` + 저장 | `upload`(202) → **`AttachImage`** |
| 영수증 붙었나 확인 | 썸네일 버튼 탐색 | `GetLineItemImage`, `GetLineItemImages` |
| 예외(퇴짜) 확인 | 안내창 글자 읽기 | `GetExistingEntryExceptions` |

곁다리로 나온 것: `SaveNewExpenseEntry`(경비 생성 — 2회차에서 사람이 수동 생성),
`MatchAvailableExpensesToReport`·`GetAvailableExpenses`·`FindMatchingAvailableExpenses`
(카드 피드 경비를 리포트에 붙이는 경로), `GetAvailableReceipts`·`GetProcessingReceipts`
(영수증 풀), 그리고 폼·목록 조회들: `GetExpenseFormExpenseTypes`, `GetExpenseTypesForReport`,
`GetRecentExpenseTypes`, `GetReceiptTypes`, `GetPaymentTypes`, `GetCurrencies`,
`GetCountries`, `GetSiteSettings`, `GetUserPermissions`, `GetGroupSettingsForReceipts`,
`GetReportPageData`, `GetReportPageSecondaryData`, `GetReportIdAndKey`,
`GetRecentLists`, `GetRecentLocations`, `AddMultipleRecentLists`.

### 구형 .NET 라우터는 우리 경로가 아닐 것이다

`expenseRouter.ashx` 17회는 2회차에서도 이름이 안 붙었다(그 기록은 `action`/`method`
를 남기기 전 코드로 받았다). 다만 **위 표의 아홉 가지가 전부 GraphQL 로 덮인다** —
그래서 이 17회는 리포트 화면 껍데기나 여행(Travel) 쪽일 가능성이 높다. 같은 회차에
`services/travel/savelog.asp` 7회가 함께 나온 것도 그 방향이다. 확정은 아니다.

### 2회차에서 관측된 실패

`GetNewItemizationExpenseTypesForm` 1회 `network-failed`.
`nui/expense/nui-shell/api/logs` 500 5회 (Concur 자기 로그 전송, 우리 것 아님).

## 아직 모르는 것

- **구형 `expenseRouter.ashx` 17회가 무엇을 하는가.** `{action, method, data}` 꼴
  (Ext.Direct). 1·2회차 모두 이름을 못 받았다 — 그 기록을 받은 코드가 아직 그 자리를
  가리고 있었다. 위 표가 다 덮이므로 우리 경로가 아닐 가능성이 높지만, 확인은 남았다.
- ~~영수증 `imageId` 를 엔트리에 붙이는 mutation 이름~~ → `AttachImage` (2회차).
- 1회차는 사람이 **수동 생성한** 숙박 경비로 명세를 시험했다. 카드 피드로 들어온
  경비는 `createExpense` 가 아니라 기존 엔트리 수정 경로를 탄다 — 실제 경로는
  카드 피드 숙박 건으로 다시 봐야 한다.
- 스키마 introspection 이 열려 있는지.
- 약관: 자기 세션 자동화가 사내에서 허용되는지는 **사람이 관리자에게 확인할 일**이다.

## 그래서 순서

1. **읽기부터.** `reportEntriesDetails` 로 목록을 읽고, 한동안 `READ_ROWS_JS` 와
   **둘 다 돌려 비교**한다. 어긋나면 DOM을 믿고 기록한다. 부수효과가 없어 위험이 0이다.
2. 읽기가 계속 일치한 뒤에 **쓰기**를 필드 종류별로 하나씩. `updateExpense` 의
   `fields` 가 희소 업데이트라 지금 정책과 그대로 맞는다.
3. **DOM 경로는 지우지 않는다.** 죽은 코드가 아니라 응답 모양이 예상과 다를 때의
   폴백이다. 문서 없는 의존을 버티게 하는 건 그것 하나다.
4. 지금의 저장 후 읽기 재확인은 **남긴다.** 응답은 "저장됐다"를 말하고, 재확인은
   "맞는 걸 저장했다"를 말한다. 둘은 다른 질문이고, 엉뚱한 경비를 건드리면 감사 문제다.
5. 1단계에서 **생성·삭제는 HTTP로 하지 않는다.** 기존 엔트리 수정만. 되돌릴 수 없는
   것이 거기 있다.


## 진행 기록

- **2026-11-05 1단계 푸시.** `src/concur_graphql.py`(읽기만) + `python -m src.compare_rows`.
  목록을 화면과 GraphQL로 둘 다 읽어 비교한다. 아직 **옮기지 않고 잰다.**
  - 질의문은 실측에서 받은 것을 쓴다. 지어낸 것이 아니다.
  - 인증은 `ctx.request` 가 브라우저 컨텍스트 쿠키를 공유하는 것으로 끝난다.
    실측에서 이 호출에 `authorization` 헤더가 없었다. 그 가정은 실제 Chromium으로
    검증한다(`tests/test_graphql_session.py::test_브라우저_쿠키로_나간다`).
  - 출발점은 `GetReportIdAndKey` 다. `userId`/`contextRole` 이 nullable 이고
    `employee` 가 자기 `userId` 를 돌려주므로 reportId 하나로 시작한다.
  - **모르는 것을 추측으로 메우지 않는다.** ISO가 아닌 날짜, KRW가 아닌 통화,
    소수 금액은 값을 비우고 사유를 남긴다. 응답 모양이 다르면 예외다.
  - 명세 자식 행(`parentExpenseId` 있음)은 비교에서 뺀다. 화면 목록에는 부모만 나온다.
  - mutation 을 부르지 않는 것을 테스트로 강제한다.
  - 다음: 실측 비교가 한동안 0건이면 목록 읽기를 GraphQL로 바꾸고 화면 경로를
    폴백으로 남긴다. 쓰기는 그 뒤, 그리고 약관 답을 받은 뒤.

- **2026-11-05 실측 1회차 비교: 차이 0건.** 10월 리포트(`02FD45A768AB43F686BF`), 화면
  19행 · GraphQL 19행, 양쪽 못 읽은 값 0행, 날짜·금액·영수증 유무 전부 일치.
  주소창의 리포트 ID가 GraphQL의 `reportId` 였고(`rptKey` 아님), `contextRole=TRAVELER`,
  `userId` 를 null로 넘겨 받아오는 출발점이 실제로 동작했다.
  남은 미검증: 명세 자식 행(이 리포트엔 0건), 화면이 날짜를 못 읽는 경우.

- **2026-11-05 2단계 푸시: 교차검증을 켰다.** 대체가 아니다.
  - **경비는 한 달에 한 번 쓴다.** "표본을 쌓아 판단" 하면 몇 달짜리가 되고, 그동안
    청산·주문 경로가 미검증으로 남는다. 그래서 지금 붙이되 **더 보수적으로** 붙였다.
  - 빈 자리만 채우고, 어긋나면 **어느 쪽도 고르지 않고 비운다** → 기존 대상별 보류가
    그 거래만 붙잡는다. 화면 혼자 결정하던 이전보다 보수적이다.
  - **빈 자리가 있을 때만 묻지 않는다.** 그러면 값이 다 찬 행의 어긋남을 놓치고
    교차검증이라는 목적이 없어진다. 비용은 리포트별 20초 캐시가 막는다.
  - 캐시 TTL(20초)은 `ready_report` 의 '3회 연속 같은 결과'(500ms×3=1.5초)보다 훨씬
    길어야 한다. 짧으면 폴링 중에 결과가 바뀌어 목록이 영원히 안정되지 않는다.
  - `fill_gaps` 는 **어떤 예외도 올려보내지 않는다.** 모든 접근을 다 감쌌겠지로
    믿지 않고 바깥에서 한 번 막는다 - 보완이 본 작업을 막으면 되던 것이 안 된다.
  - 끄는 스위치: `AUTO_CONCUR_NO_GRAPHQL=1`.
  - 쓰기는 여전히 없다. mutation 을 부르지 않는다.

- **2026-11-05 3단계 푸시: 저장·첨부를 GraphQL로.** 목적·코멘트 저장과 영수증 첨부만.
  - **질의문을 직접 썼다.** `UpdateExistingExpenseEntry` 기록이 정확히 4000자에서
    잘려서(`gqlDoc` 상한) 재생할 수 없었다. 관측된 필드 이름만으로 최소 문서를
    만들었고, 원본이 끌어오는 거대 프래그먼트와 `CDS_addRecentExpenseTypes`
    (policyId 필요)는 덜어냈다. 보강 근거: DOM 셀렉터가 `#businessPurpose` /
    `textarea#comment` 이고 GraphQL `fields` 도 같은 이름이다.
  - **보내기 전 검증.** `@skip(if: $skip)` 로 같은 문서·같은 변수를 보내면 문서와
    변수는 검증되고 resolver 는 실행되지 않는다. 내 문서가 틀렸으면 아무것도
    건드리기 전에 안다.
  - **NotSent / MaybeSent.** 보내기 전에 막힌 것만 화면 경로로 넘어간다. 보낸 뒤
    결과를 모르면 재시도도 폴백도 하지 않는다 - 둘 다 이중 저장이 된다.
    업로드 실패는 NotSent 다(업로드는 경비를 건드리지 않는다).
  - 저장 응답의 `entryExceptions` 를 읽어 차단 예외·메시지·빈 필드 이름을 보고한다.
  - 저장 뒤 목록 캐시를 버린다(`forget`). 묵은 값으로 재확인하지 않는다.
  - **화면에 남긴 것:** 유형 변경(policyId 미확보), 참석자(versionNumber 필요),
    숙박 명세(roomRateExpenseTypeId 필요). 참석자는 전에 실제로 데이터를 날린
    자리라 더 신중해야 한다.
  - 다음에 필요한 것: policyId 를 주는 작전, `GetAttendeesByPredictiveSearch` 의
    versionNumber 를 들고 `SaveExpenseAttendees` 로 가는 경로.

- **2026-11-05 4단계 푸시: 유형 변경 이관 + 스키마 조회 도구.**
  - **유형 변경은 `policyId` 가 필요 없었다.** 그걸 쓰던 `CDS_addRecentExpenseTypes`
    를 우리 최소 문서에서 이미 뺐기 때문이다. `fields.expenseTypeId` 하나면 된다.
    저장소의 코드(`PARKG`·`01143`·`LODNG`)가 실측 `expenseTypeId` 모양(digits /
    1-8자)과 같다. 저장 뒤 `verify_edit` 가 화면에서 유형을 다시 읽어 대조하므로
    독립 확인이 남는다.
  - **남은 둘의 구멍이 무엇인지 확정했다.**
    - 참석자: `GetAttendeesByPredictiveSearch` 가 `atnKey`·`atnTypeCode`·
      `versionNumber` 를 주고 `SaveExpenseAttendees` 가 그걸 받는다. 경로는 다 있다.
      구멍은 참석자별 `transactionAmount`·`instanceCount` 다 - 화면이 보낸 것은
      봤지만 **필수인지, 값을 어떻게 나누는지** 모른다. 그리고 `saveAttendeesLegacy`
      는 목록을 통째로 교체한다 - 전에 참석자가 다 지워진 사고가 이 성질이다.
    - 숙박 명세: `roomRateExpenseTypeId` 의 출처인
      `GetNewItemizationExpenseTypesForm` 응답이 2회차에서 `network-failed` 라 비었다.
  - **`python -m src.inspect_schema` 를 만들었다.** 두 구멍 다 "어떤 필드가 필수인가"
    여서, 화면이 보낸 것을 더 모으는 것보다 스키마에 직접 묻는 쪽이 확정적이다.
    읽기 전용이고 mutation 을 부르지 않는다. introspection 이 꺼져 있으면 한 번
    돌려서 그걸 알게 된다.

- **2026-11-05 introspection 은 막혀 있다(확정).** `__type` 조회가 전부 HTTP 400 에
  `{"message":"An error occurred","extensions":{}}` — 일부러 뭉갠 운영용 메시지다.
  원인을 가르려고 같은 내용을 Concur 가 아는 작전 이름(`GetSiteSettings`)으로 다시
  보냈는데 같은 400 이었다. **즉 거부 대상은 작전 이름이 아니라 `__type` 이다.**
  (첫 시도는 `operationName` 만 바꾸고 문서 안의 `query AutoConcurType` 을 그대로
  둬서 실험이 성립하지 않았다 - GraphQL 에서 그건 "그런 작전 없음" 이라 정책과
  무관하게 400 이다. 문서 안까지 바꿔야 한다.)
  덤으로 확인된 것: **서버는 아는 작전 이름만 받는 게 아니다.** 우리 쓰기 경로가
  실제 이름에 줄인 문서를 싣는 방식이라 그 점이 중요했다.

- **2026-11-05 5단계 푸시: `python -m src.probe_fields`.** 스키마를 못 물으니
  시험한다. `@skip(if: true)` 는 **변수 검사는 하고 resolver 는 실행하지 않는다** -
  필드를 하나씩 빼서 보내면 어느 것이 필수인지 드러나고 아무것도 쓰이지 않는다.
  ID 는 가짜를 쓴다(검증은 타입과 존재만 보고, 어차피 실행되지 않는다).
  시험 7건: 참석자 다섯 필드 그대로 / `transactionAmount` 빼고 / `instanceCount`
  빼고 / `versionNumber` 빼고 / 금액·수량 둘 다 빼고, 숙박 명세
  `roomRateExpenseTypeId` 주고 / 빼고.
  **안전 성질을 테스트로 묶었다** - 실제 실행 경로에서 나가는 모든 호출의
  `skip` 이 `True` 인지 본다. 하나라도 빠지면 실제 저장이 일어난다.

- **2026-11-05 시험 1회차: 7건 전부 통과. 그런데 해석할 수 없다.**
  참석자의 `versionNumber` 까지 빼도 통과했다. 가능성이 둘인데 가릴 수가 없다 -
  정말 전부 선택이거나, **이 서버가 `@skip` 붙은 호출을 아예 검사하지 않거나.**
  **대조군을 안 넣은 것이 설계 잘못이다.** 반드시 거부돼야 하는 것을 같이 보내지
  않으면 "전부 통과" 는 정보가 0이다.
  대조군 4건 추가: 없는 입력 필드(`atnKeyNOPE`), 없는 mutation 필드
  (`saveAttendeesLegacyNOPE`), 숫자 자리에 글자, 필수 변수 통째로 누락.
  이게 전부 거부돼야 시험 결과가 뜻을 갖는다. 하나라도 통과하면 그렇게 말한다.

- **2026-11-05 시험 2회차(대조군 포함): 결과가 뜻을 갖는다.**
  대조군 4건 전부 거부, 시험 7건 전부 통과. 두 가지가 확정됐다.
  1. **`@skip(if: true)` 사전검증이 진짜로 검사한다.** 저장·첨부에 붙여둔 안전장치가
     실제로 작동한다는 뜻이다 - 이게 확인 안 됐으면 그 장치는 장식이었다.
  2. 참석자의 `versionNumber`·`transactionAmount`·`instanceCount` 와 명세의
     `roomRateExpenseTypeId` 가 **전부 선택**이다.
  다만 "검증을 지난다" 와 "업무 규칙에 맞다" 는 다르다. 예를 들어
  `transactionAmount` 를 안 보냈을 때 Concur 가 알아서 나누는지 0으로 두는지는
  이걸로 알 수 없다.

- **2026-11-05 숙박 `fields` 키가 드러났다.** `SaveNewExpenseEntry` 의 실제 요청에
  `fields: {expenseTypeId, hotelCheckinDate, hotelCheckoutDate, transactionDate,
  vendorName, locationId, paymentTypeId, custom10{listItemId, value}, ...}` 가 있다.
  즉 **숙박 날짜는 `updateExpense` 의 `fields` 로 넣을 수 있다** - 달력 위젯도
  날짜 범위 입력칸도 필요 없다. 다만 숙박위치는 `locationId`(hex), Booking Channel 은
  `custom10{listItemId, value}`(hex) 라 **이름→ID 조회가 따로 필요하다.**

- **2026-11-05 기록기 상한이 진짜 병목이었다.** 질의문을 4000자에서 자르고 있었는데,
  GraphQL 문서는 **프래그먼트가 앞에 오고 작전 정의가 뒤에 와서** 자르면 정작 필요한
  작전 서명이 날아간다. 우리가 쓸 문서 둘이 정확히 거기 걸렸다:
  `GetAttendeesByPredictiveSearch`(프래그먼트가 4000자를 다 먹음),
  `CreateSameRoomRateMutation`. `UpdateExistingExpenseEntry` 도 그래서 직접 썼다.
  상한을 20000 으로 올리고, 잘리면 `/* …잘림 N자 */` 를 적는다 - 조용히 자르면
  그게 Concur 탓인 줄 안다.

- **2026-11-05 3회차 기록: 잘렸던 문서 둘이 온전히 들어왔다.**
  `GetAttendeesByPredictiveSearch` 2547자, `CreateSameRoomRateMutation` 10599자.
  상한을 올린 것이 맞았다. 그리고 구형 라우터 이름도 드디어 나왔다 -
  `Attendee.GetAttendeeTypes`, `Attendee.GetAttendeeData`,
  `FormsAndFields.GetFormFields`, `FormsAndFields.GetAttendeeListFieldsForEntry`.
  **구형 .NET 라우터는 참석자 메타데이터 경로였다.** "우리 경로가 아닐 것" 이라던
  추측은 틀렸다.

- **2026-11-05 6단계 푸시: 숙박 항목별 명세를 GraphQL로.**
  `createSameRoomRateItemizations(reportId, expenseId, userId, contextRole,
  roomRateObject: {roomRate})`. `roomRateExpenseTypeId` 는 뺐다 - 원본 문서에선
  `String!` 이지만 필드 인자 자체는 선택임을 시험으로 확인했다.
  **세 조건을 다 만족할 때만 쓴다.** 1박 요금이 전부 같을 것('가격 동일'), 이미
  명세가 없을 것, 그리고 **있는지 모르면 만들지 않을 것** - 이 mutation 은
  명세를 '만들어서' 중복이 되돌리기 어렵다. 판단 근거는 목록 질의의
  `meta.hasItemizations` 다(`Entry.has_itemizations`).
  명세 전에 상세를 저장한다. 날짜 범위·위치·채널을 화면에서 넣어둔 상태라
  저장하지 않으면 그 값이 날아간다.
  이 한 호출이 콤보박스·1박 예외·숨은 저장 버튼·패널 클릭 가로채기를 대체한다.

- **참석자는 아직 못 간다.** 검색 서명이 드러났지만
  `attendeesByPredictiveSearch(searchTerms, includeInactiveEmp,
  includeAtnTypeKeys: [Int!]!, excludeKeys: [String!]!)` 에서
  **`includeAtnTypeKeys` 값의 출처**가 남는다. 실측에서 정수 2개가 갔는데 그 값이
  어디서 오는지는 구형 라우터의 `Attendee.GetAttendeeTypes` 로 보이고, 그
  요청 `data` 모양은 아직 모른다. 빈 배열로 보내면 검증은 지나지만 결과가
  비어 올 수 있다 - 참석자는 전에 실제로 데이터를 날린 자리라 그렇게 넘기지 않는다.

- **1박 요금이 다른 경우가 흔하다(사용자 지적).** 20만원 3박이면
  `nightly_split` 이 `[66667, 66667, 66666]` 을 준다 - 합은 정확히 20만원이지만
  요금이 같지 않다. `createSameRoomRateItemizations` 는 **'가격 동일' 전용**이라
  66667 을 보내면 3박 합이 200,001원이 되어 경비 총액을 넘긴다. 즉 쓰면 안 되는
  호출이고, 막아둔 조건이 맞았다. 다만 조용히 넘어가면 "이관이 안 되네" 로
  보이므로 사유를 화면에 적는다.
  **남은 것: '가격 다름' 쪽 작전.** 세 번의 기록 모두 `CreateSameRoomRateMutation`
  뿐이고(사용자가 '가격 동일' 로만 해봤다), 요금이 제각각인 명세를 만드는 작전은
  아직 본 적이 없다. 그것 하나면 숙박이 완전히 넘어간다.

- **2026-11-05 4회차 기록: 두 구멍이 다 메워졌다.**
  - **`CreateDifferentRoomRateMutation`** (10612자, 온전). `SameRoomRate` 와 다른
    점은 `roomRateObject` 가 **리스트**라는 것 하나다:
    `[RoomRateAndTax!]!` ← `[{roomRate: 66667}, {roomRate: 66667}, {roomRate: 66666}]`.
    `nightly_split` 결과를 그대로 넘기면 합이 경비 총액과 정확히 맞는다.
  - **구형 라우터 이름이 전부 나왔다.** `Attendee.GetAttendeeTypes`,
    `Attendee.GetAttendeesForProdCode`, `Attendee.GetPermitAttendeeImport`,
    `FormsAndFields.GetFormFields`, `FormsAndFields.GetListInfo`,
    `FormsAndFields.GetFormLists`, `FormsAndFields.GetAttendeeListFieldsForEntry`,
    `Country.GetCountriesList`. 전부 참석자·폼 메타데이터다.
  - `Attendee.GetAttendeeTypes` 의 요청은
    `{action: "Attendee", method: "GetAttendeeTypes", data: {forEmpKey}}` 이고
    응답은 `{attendee_GetAttendeeTypes: {records: [{atnTypeKey, atnTypeCode, name,
    isIncluded, ...}], recordCount}}` 다. **`includeAtnTypeKeys` 의 출처가 이것이다.**
  - 이 회차에는 사용자가 숙박 날짜를 바꾸고 명세를 한 번 지웠다
    (`DeleteExpenseEntries`). 삭제는 이관 대상이 아니다.

- **2026-11-05 7단계 푸시: 요금이 달라도 명세를 GraphQL로.**
  `gq.itemize(page, expense_id, nightly)` 하나로 갈린다 - `len(set(nightly)) == 1`
  이면 Same, 아니면 Different. 20만원 3박 같은 흔한 경우가 이제 화면으로 안 떨어진다.

- **참석자에 남은 것.** 경로는 이제 다 보인다:
  `Attendee.GetAttendeeTypes`(구형 라우터) → `atnTypeKey` 목록 →
  `attendeesByPredictiveSearch(searchTerms, includeInactiveEmp, includeAtnTypeKeys,
  excludeKeys)` → `SaveExpenseAttendees`.
  남은 불확실: 구형 라우터가 보내는 커스텀 헤더(`camelcase`, `fixjson`, `x-nui`)의
  값을 모른다. 응답 모양을 바꾸는 스위치로 보여서, 안 보내면 키가 다르게 올 수 있다.
  `forEmpKey` 가 GraphQL 의 `userId` 와 같은 값인지도 미확인(둘 다 len33-128).
  참석자는 전에 실제로 데이터를 날린 자리라 그 둘을 추측으로 넘기지 않는다.

- **남은 셋이 한 곳에서 막혀 있다: 구형 .NET 라우터의 헤더 값.**
  `expenseRouter.ashx` 가 `camelcase`, `fixjson`, `x-nui` 를 보내는데 **응답 모양을
  바꾸는 스위치**로 보인다. 값을 모르면 같은 호출을 만들 수 없다. 그 라우터가
  막고 있는 것:
  - 참석자 (`Attendee.GetAttendeeTypes` → `includeAtnTypeKeys`)
  - Booking channel (`FormsAndFields.GetFormLists` → 이름→키)
  - (숙박위치는 `GetRecentLocations` 로 일부 되지만 최근 목록 6개뿐이다)
  그래서 기록기가 **허용 목록에 든 헤더만 값까지** 남기게 했다. 프로토콜
  스위치뿐이고 `cookie`/`authorization` 류는 이름만 남는다 - 테스트로 확인한다.

- **마일리지도 이관 대상에 들어왔다(사용자 결정).** 다만 `SaveNewExpenseEntry` 는
  4000자에 잘린 것 하나뿐이고 그나마 숙박 건이라, 마일리지 고유 필드(차량·거리·
  출발지·도착지)의 `fields` 키는 아직 본 적이 없다. 마일리지 생성을 한 번 기록해야
  한다. **생성은 고치기와 다르다** - 틀리면 없던 재무 기록이 생기므로 `@skip`
  사전검증과 구조화된 예외 보고를 그대로 붙인다.
  (참고: 화면 경로도 중간에 실패하면 반쯤 채운 새 경비가 남는다. mutation 한 번은
  그 반쯤 상태가 없다.)

- **2026-11-05 5회차 기록: 구형 라우터 헤더 값이 나왔다.**
  `{camelcase: "Y", fixjson: "Y", x-nui: "Y", content-type: "application/json"}`.
  이것 하나가 참석자를 막고 있었다.
  (사용자 관찰: 숙박위치·Booking channel 드롭다운을 만질 때 화면에 아무 변화가
  없었다. 실제로는 `FormsAndFields.GetFormLists` 가 2회 나갔는데, 드롭다운을 열 때가
  아니라 경비 상세가 뜰 때 미리 받아두는 것으로 보인다.)

- **2026-11-05 8단계 푸시: 참석자를 GraphQL로.** 세 걸음이다.
  `Attendee.GetAttendeeTypes`(구형 라우터, `{forEmpKey}`) → `atnTypeKey` 목록 →
  `attendeesByPredictiveSearch(searchTerms, includeInactiveEmp, includeAtnTypeKeys,
  excludeKeys)` → `SaveExpenseAttendees`.
  - **메일 주소로 정확히 맞춘다.** 검색 결과가 `emailAddress` 를 주므로 계정 이름
    대조가 된다. `name_matches` 토막 대조는 못 맞출 때의 폴백으로만 남는다.
  - **`versionNumber` 를 같이 보낸다.** 낙관적 동시성 - 남이 먼저 바꿨으면 덮지 않는다.
  - **한 명이라도 유일하게 못 고르면 아무도 보내지 않는다.** `saveAttendeesLegacy` 는
    목록을 통째로 교체해서, 반쯤 고른 목록을 보내면 나머지가 지워진다. 전에 실제로
    낸 사고가 그 모양이었다.
  - 금액은 `nightly_split(경비금액, 참석자수)` 로 나눈다 - 합이 경비 금액과 정확히
    맞는다. 화면이 보내던 것과 같은 자리이고, 저장소의 기존 반올림 규칙을 쓴다.
  - `forEmpKey` 가 `userId` 와 같은 값이라고 **추정**했다. 틀리면 records 가 비고,
    그때는 멈춰서 화면 경로로 간다 - 빈 목록으로 검색하지 않는다.

- **마일리지 생성 명세가 드러났다(아직 안 옮김).** `SaveNewExpenseEntry` 8253자 온전.
  `createExpense(dataContext: {reportId, fields, taxFields, attendees}, userContext)`.
  마일리지 `fields` 는 `expenseTypeId, transactionDate, countryCode, startLocation,
  endLocation, taxRateLocation, paymentTypeId, exchangeRate{operation, value},
  receiptTypeId, comment, custom13{value}, custom14{...}, vehicleId(digits),
  odometerStart/End, personalDistance, totalDistance, passengerCount,
  has*(불리언 9개), transactionAmount{value, currencyCode}, receiptImageId` 다.
  **안 옮긴 이유:** 저장소가 지금 유형·차량·결제수단을 **화면의 표시 이름**으로
  고른다. GraphQL 로 가려면 이름→코드 조회가 넷(경비유형, 차량, 결제수단, 국가)
  필요하다. 그리고 `transactionAmount` - 마일리지 금액은 거리 x 정책 요율이라
  우리가 계산해 보내면 정책 요율을 덮을 수 있다. 빼고 보내서 Concur 가 계산하는지
  응답(`entry.transactionAmount`)으로 확인하는 길이 있지만, 아직 안 했다.

- **2026-11-05 마일리지 조회 설계: 넷이 아니라 둘이면 된다.**
  화면이 하는 방식을 따라가면 된다. `GetNewExpenseEntry(reportId, expenseTypeId,
  userId, contextRole)` 가 **`mainForm.fields` 42칸을 defaults 와 함께** 준다
  (`id, label, value{listValue}, defaultValue, isRequired, requiredForSave, list,
  control, dataType`). 즉 `countryCode`·`paymentTypeId`·`receiptTypeId`·
  `exchangeRate`·`custom13` 을 따로 조회할 필요 없이 **폼의 기본값을 그대로 쓰고
  우리 값(차량·날짜·출발/도착지·거리)만 덮으면 된다.**
  남는 조회는 둘이다: 경비유형 이름→코드(`GetExpenseTypesForReport` 가
  `{id, code, name, text}` 를 준다), 그리고 **차량 이름→`vehicleId`**.

- **차량 목록의 출처를 아직 못 봤다. 원인은 내 기록기였다.**
  배열을 `[0]` 한 칸만 기록해서, 42칸짜리 폼에서 차량 칸이 거기 있어도 안 보였다.
  `FormsAndFields.GetFormLists` 가 여러 목록을 돌려주는 것도 첫 키만 보였다.
  → 앞쪽 60칸의 모양을 **합쳐서** 기록하도록 고쳤다(`[0]` 대신 `[*]`). 키는
  합집합이고 값이 다르면 `null|str:len1-8` 처럼 둘 다 적는다. 값은 여전히 안 남는다.
  예상 경로: `mainForm.fields` 에서 `label` 이 차량인 칸 → 그 칸의 `list` id →
  `FormsAndFields.GetFormLists([listId])` → `records[{key, code, shortcode, txt}]`
  에서 `txt` 로 맞추고 `key` 를 `vehicleId` 로 쓴다. 다음 기록으로 확인한다.

- **2026-11-05 6회차: 폼 칸의 모양이 합쳐져 보인다.** `mainForm.fields` 42칸에
  `id`, `label`, `control`, `dataType`, `isRequired`, `requiredForSave`,
  `value{listValue, dateValue, stringValue, integerValue, amountValue, booleanValue,
  operation}`, `defaultValue{value, code, listItemId}`, `options`,
  `list{id, level, parentId, displayFormat, ...}` 가 있다.
  **차량 목록은 그 중 `list` / `options` 안에 있을 텐데 깊이 6에서 잘렸다.**

- **기록기 상한을 전부 올렸다(세 번째이자 마지막이길).** 좁게 잡아서 세 번
  막혔다: 질의문 4000자, 배열 첫 칸, 깊이 6. 막힐 때마다 그게 Concur 쪽 제약인
  줄 알고 한 번씩 헛걸음했다. 이제 DEPTH 12, KEYS 120, SAMPLE 60, DOC 20000 이다.
  **모양만 남기므로 상한이 커져도 값은 안 샌다** - 깊은 구조에서도 날짜가
  `str:date-iso` 로만 남는 것을 테스트로 확인했다. 그래도 걸리면 `'...'` 대신
  `(깊이 12 초과)` 라고 적어서, 다음에는 그게 내 상한인 줄 바로 알 수 있다.

- **2026-11-05 7회차: 차량 옵션이 폼 안에 그대로 있었다.** 깊이를 올리니
  `mainForm.fields[].options` 가 `[{id: "str:digits", code, value: "표시 이름"}]` 로
  보인다. `vehicleId` 가 digits 였으니 **그게 그대로 차량 ID 다.**
  즉 `FormsAndFields.GetFormLists` 로 목록을 따로 받아올 필요가 없다 -
  조회 넷이 필요하다던 처음 판단도, 둘이면 된다던 그 다음 판단도 과했다.
  폼 칸에는 `list{id, level, parentId, displayFormat}`, `value{listValue, dateValue,
  stringValue, integerValue, booleanValue, operation, value, amountValue}`,
  `defaultValue{value, code, listItemId}`, `isRequired`, `requiredForSave` 가 있다.

- **2026-11-05 9단계 푸시: 마일리지 생성을 GraphQL로.** 이 도구가 하는 **유일한
  생성**이다. 그래서 고치기보다 더 조인다.
  1. `GetExpenseTypesForReport` 로 마일리지 유형 이름 → id (유일할 때만)
  2. `GetNewExpenseEntry(그 id)` 로 폼 42칸
  3. 폼의 `requiredForSave` 칸은 폼이 들고 있는 값을 그대로 쓰고, 우리 값만 덮는다
  4. `SaveNewExpenseEntry`
  - **하나라도 값을 못 만들면 아무것도 보내지 않는다.** 반쯤 만든 경비는 사람이
    찾아 지워야 한다.
  - **금액(`transactionAmount`)을 보내지 않는다.** 거리 x 정책 요율이라 우리가
    계산하면 회사 요율을 덮어쓴다. 응답의 `entry.transactionAmount` 로 계산됐는지
    보고, 0이면 그대로 알린다.
  - `MaybeSent` 면 화면으로 또 만들지 않는다 - 경비가 둘이 된다. 그 밖의 예외는
    전부 삼키고 화면 경로로 간다(`fill_gaps` 에서 배운 것).
  - 지도는 만든 뒤 `upload` → `AttachImage` 로 붙인다. 실패해도 경비는 제대로 생겼고
    기존 영수증 보수 경로가 받아 간다.
  - 울타리(`test_graphql_scope`)에서 `createExpense`/`SaveNewExpenseEntry` 를 금지어
    에서 풀고 허용 목록에 넣었다. 제출·삭제·승인은 그대로 금지다.

- **2026-11-05 8회차: 숙박 상세가 열렸다.** `GetExistingExpenseEntry` 10278자 온전.
  `existingExpenseForm(dataContext: {expenseId, reportId}, userContext: {userId,
  contextType}) { mainForm { fields { ... } } }` 이고, 폼 칸의 `value` 는 유니온이라
  인라인 프래그먼트가 필요하다: `ListValue{listValue: value{code id value}}`,
  `ListItemValue{code id listItemValue: value}`, `DateValue{dateValue: value}`,
  `StringValue{stringValue: value}`, `LocationListValue{locationValue: value{id name
  city ...}}`.
  **저장소가 이미 알고 있었다:** 숙박위치는 `custom10`, Booking channel 은
  `custom16` 이고 **둘 다 목록 칸**이다(`HINT_LOCATION`/`HINT_CHANNEL`). 지리적
  `locationId` 는 우리가 쓰는 칸이 아니었다 - 위치 검색 작전을 찾던 것은 헛수고였다.

- **2026-11-05 10단계 푸시: 숙박 상세를 GraphQL로.** 날짜·위치·채널이 전부
  `updateExpense` 의 `fields` 로 간다. 화면의 날짜 범위 입력칸과 콤보박스 둘이
  사라진다. 목록 칸은 `{listItemId, value}` 로 받고 둘 다 선택지의 `id` 다(실측).
  틀려도 기존 `verify_edit` 가 화면에서 두 콤보를 다시 읽어 대조하므로 조용히
  잘못 들어가지 않는다.
  순서: (앞 단계에서 화면으로 바꾼 게 있으면) 저장 → 숙박 필드 → 명세. 명세는
  저장된 날짜 위에서 만들어져야 한다.

- **같은 실수를 세 번 했다: 새 경로가 예외를 올려보내 기존 화면 경로를 막았다.**
  `fill_gaps`, 마일리지 생성, 숙박. 매번 기존 테스트가 잡아줬다. 이제 셋 다
  같은 모양이다 - `MaybeSent`(보냈는데 결과 모름)만 올려보내고 **그 밖의 어떤
  예외도 삼키고 화면 경로로 간다.** 새 길은 옵션이지 전제가 아니다.


## 2026-11-06 첫 실전 (10월 경비 18건 + 마일리지 7건)

결과: 상세 확인 18 · 기존 영수증 유지 9 · 첨부 8 · 입력 15 · 보류 5 · 마일리지 7건 생성.
**잘못 쓴 것은 없다.** 보류 5건은 전부 안전장치가 멈춘 것이다.

실측으로 드러난 것:

- **교차검증이 '방금 쓴 값' 에 오탐을 냈다.** 영수증을 붙인 직후
  `4716A50A 영수증: 화면 True / GraphQL False`. 전파 지연이지 모순이 아니다 -
  화면은 바로 바뀌는데 목록 질의는 따라오는 데 시간이 걸린다. 비우는 바람에
  멀쩡한 건이 보류됐다.
  → 쓴 경비는 90초 동안 '어긋남' 으로 비우지 않고 화면 값을 쓴다(`wrote`/`settling`).
- **마일리지 경비유형 이름이 정확히 안 맞았다.** `'자동차 마일리지' 를 40개 중
  유일하게 고르지 못했습니다` → 7건 모두 화면 경로로 떨어졌다(그리고 **7건 다
  정상 생성됐다** - 폴백 설계가 작동했다).
  → 정확히 못 맞추면 포함으로 넓히되 **유일할 때만** 받고, 실패하면 후보 이름을
  같이 보고한다.
- **로그만으로는 각 쓰기가 어느 길로 갔는지 알 수 없었다.** 성공이 조용해서다.
  `execute()` 가 action 예외를 삼켜 보고하는 구조라 더 그렇다.
  → 쓰기 성공마다 `→ GraphQL 저장 · ...` / `→ 화면으로 저장합니다 (...)` 를 찍는다.
  이게 없으면 다음 실전에서도 무엇이 도는지 모른다.
- **로그가 평면이라 `[1/1]` 줄이 어느 경비 것인지 안 보였다(사용자 지적).**
  → 트리로 바꿨다. 경비는 왼쪽 끝, 경비 안의 단계는 `   ├/└`, 작업 단계는 더 들여쓴다.

아직 못 밝힌 것:

- `[6/20]` 에서 `Concur가 저장을 거부했습니다: ... 경비 유형` 이 났다. 그 문구는
  화면 저장(`_save_expense`)에서만 나오는데 GraphQL 폴백 메시지가 로그에 없었다.
  그 경비는 작업지에 경비유형이 없어서 Concur 가 저장을 막은 것으로 보인다.
  다음 실전에서 위 경로 로그로 확정한다.
- `[15/20]` 저장된 참석자 조회 30초 초과, `[20/20]` 참석자 검색 25초 초과.
  둘 다 **화면 쪽 확인** 단계다. 참석자 쓰기가 GraphQL 로 갔는지 화면으로 갔는지도
  위 로그로 확정된다.

- **2026-12-10 조사(`survey.bat`) 실측과 그에 따른 변경.**
  - `Attendee.GetAttendeeTypes`(스위치 헤더 있음): `data={}` → records 10건,
    `{forEmpKey: null}` → 10건, `{forEmpKey: userId}` → records null. 스위치 헤더를 빼면
    응답 키가 `Attendee_GetAttendeeTypes` 로 바뀌고 records 가 null 이다.
    → `attendee_type_keys` 는 이 순서로 시도한다. `forEmpKey = userId` 추정은 틀렸다.
  - 우리가 저장해 둔 `GetAttendeesByPredictiveSearch` 문서는 유형 키 10개를 넣어도
    **HTTP 400**(`An error occurred` 여러 건)이었다. 문서나 변수가 화면 것과 다르다.
    → 조사가 참석자 창의 검색창에 직접 검색어를 쳐서 화면이 보내는 문서·변수 꼴을 잡고
    (`attendee_screen_calls.documents`), 같은 문서로 다시 물어본다(`attendee_search_variants`).
  - 이 계정은 경비유형이 영어로 온다(목록: `MEALS · Individual Meals`, `OTHER · Parking`).
    상세 폼의 `expenseType` 값은 숫자 코드다. 18건 모두 `attendeeCount=0`, 통화는 KRW 뿐.
    → 참석자를 읽는 호출과 해외 결제의 `postedAmount` 는 자료가 없어 못 봤다. 조사가
    START 를 받으면 시험 자료를 만들어 확인한다(`src/api_survey_testdata.py`).
  - 상세 폼 칸 ID: `comment`(TEXT_AREA), `expenseType`, `vendorName`, `transactionDate`,
    `postedAmount`, `custom13`, `custom14`. 이 세 유형에는 `businessPurpose` 가 없다.
  - 목록 필드 `postedAmount/approvedAmount/claimedAmount/attendeeCount/rpeKey/
    meta.hasAttendees/vendor.name` 은 전부 받는다.

- **2026-12-10 두 번째 조사(9dc9701)와 실사고.**
  - **사고:** 조사가 참석자 검색창 대신 경비 상세의 Expense Type 칸에 이름을 쳤다
    (`search_box.how` = "창 안의 첫 콤보박스 → 누른 뒤 나온 입력창", 검색 요청 없음).
    `?modal=attendees&context=entry` 는 이 계정(영어 화면, Individual Meals)에서 참석자 창을
    열지 않았고 참석자 GraphQL 호출도 없었다 - 평소의 경비 화면 질의만 나갔다.
    → '창 안의 첫 콤보박스' 로 물러서는 찾기를 없앴다. 확인된 참석자 창 안에서만 친다.
    사용자 화면의 길은 경비 상세의 '할당'(`exp-allocate-link`)이다.
  - `GetExistingExpenseEntry` 의 mainForm 은 `showAttendeeField` 를 켜도 꺼도 칸이 같고 참석자
    칸이 없다. mainForm 에 `attendeesLinkAccessMode`(짧은 문자열)가 있다 → 조사가 값을 남긴다.
    경비유형별 `shouldAddUserAsDefaultAttendee`/`allowEditAttendeeAmount`/`allowEditAttendeeCount`/
    `shouldDisplayAttendeeAmounts` 는 `reportDetails.expenseTypes` 에 있다 → `report_page` 절.
  - 리포트 상태: `reportDetails` 의 `isSubmitted`·`approvalStatusCode`·`approvalStatusName` 은 400,
    `approvalStatus` 만 된다. 화면(`GetReportPageData`)은 `reportDetails.meta.isSubmitted` 를 읽는다.
    → 시험 자료는 이것이 false 로 읽혔을 때만 묻는다. 모르면 쓰지 않는다.
  - `GetAttendeeTypes` 는 스위치 헤더가 있고 data 가 `{}` 또는 `{forEmpKey: null}` 일 때만 된다.
    헤더 없이 부른 한 가지가 'Expecting property name enclosed in double quotes' 로 죽었는데,
    이것은 우리가 **받은 답**을 읽다 난 오류다(파이썬 JSON 오류 문구). `fixjson` 없이는 답이
    엄격한 JSON 이 아닌 것으로 보인다 → 조사가 느슨하게 읽고 `strict_json: false` 로 남긴다.
    실제 경로(`gq.legacy`)는 항상 헤더를 보내므로 영향이 없다.
  - `GetNewExpenseEntry` 가 이 계정에서 HTTP 400 이었다 → 해외 통화 시험 경비를 API 로 만드는 길은
    지웠다(손으로 만드는 순서를 알려 준다). **마일리지 생성(`create_mileage`)도 같은 질의를 쓴다** -
    그 길이 이 계정에서 되는지 따로 확인해야 한다.
  - 18건 모두 KRW, `attendeeCount=0`, `hasAttendees=False`.

- **2026-12-10 세 번째 조사(30b8e76).** 안전장치는 지켜졌다(아무것도 치지 않음, 폼 변화 없음).
  - `attendeesLinkAccessMode` 가 리포트의 세 유형(Individual Meals, Parking, Public Transport) 모두
    **"HIDDEN"** 이었다. 이 유형들에는 참석자 UI 가 아예 없다 - 그래서 참석자 길이 전부 실패했다.
    → 조사는 이 값이 HIDDEN 이 아닌 경비만 연다. 없으면 화면을 열지 않고 준비 순서를 알려 준다
    (제출 전 리포트에서 경비 하나의 유형을 "Business Meals (Staff Only) (taxable)" 로 바꾸고
    참석자 한 명을 손으로 추가).
    → 실제 경로(`ApiDetailDriver.apply_edit`)도 유형을 바꾸지 않는 참석자 계획이면 먼저 이 값을 읽어
    HIDDEN 일 때 '이 경비 유형은 참석자 입력란이 없습니다' 로 보류한다. 유형을 함께 바꾸는 계획은
    **바꾼 뒤 유형의 값을 읽을 방법을 모른다**(`expenseTypeChangeContext` 로 읽힐 수 있다는데 문서를
    본 적이 없다) - 그래서 막지 않는다.
  - '할당'(`exp-allocate-link`)은 **비용 할당**이다. 누르자 GetAllocationData /
    GetAllocationPermissions / GetAllocations / GetAllocationFormFieldsWithDefaults 만 나갔고 창은
    뜨지 않았다. 참석자 길이 아니므로 조사는 더 이상 누르지 않는다(훅이 있는지만 남긴다).
  - 리포트 상태는 우리 질의로 읽힌다(`meta.isSubmitted=false`, approvalStatus "Not Submitted").
  - 리포트 경비유형 43개의 참석자 설정 네 가지는 유형 사이에 차이가 없다 - 어느 유형에 참석자가
    보이는지는 이 값으로 알 수 없다.

- **2026-12-10 네 번째 조사(fbd4701 + aac53ec): `attendeesLinkAccessMode` 가설은 틀렸다.**
  - 사용자가 시험 자료를 만들었다. 참석자가 2명 든 "Business Meals (Staff Only) (taxable)" 경비
    (`attendeeCount=2`, `hasAttendees=True`)도 `attendeesLinkAccessMode` 는 **"HIDDEN"** 이었다. 모든
    유형이 HIDDEN 이다. 이 값은 '참석자 UI 가 없다'는 뜻이 아니다. **위 세 번째 조사의 해석은 버린다.**
  - **진짜 신호는 폼의 칸이다.** Business Meals 폼에는
    `{id: attendees, label: Attendees, control: TEXT_AREA, dataType: STRING, isRequired: true}` 와
    `businessPurpose`(필수) 가 있다. Individual Meals·Parking·Public Transport·Hotel·Personal Car
    Mileage 폼에는 `attendees` 칸이 없다. `showAttendeeField=True` 면 그 칸이 두 번째로 올라올 뿐
    목록은 같다.
    → 실제 경로의 보류는 '폼을 읽었고 `attendees` 칸이 없을 때'로 바꿨다(2e9a196). fbd4701 의
    HIDDEN 보류는 Business Meals 의 참석자 입력을 막는 회귀였다.
    → 조사는 폼에 `attendees` 칸이 있는 경비를 고르고, 참석자가 든 경비에서 그 칸의 값이 어떤
    꼴인지 남긴다(`forms.*.attendees_field`) - 그 값이 참석자 키·이름을 싣고 있으면 읽는 길이 된다.
  - **숙박.** 2박·2줄로 나눈 Hotel 이 목록 질의에서는 `children 0` 이다 - 목록은 명세 자식 행을 주지
    않는다. 화면은 `GetExistingExpenseEntry` 의 `entry.itemizations` 와 `travel` 로 읽는다 → 조사의
    `lodging` 절이 그 길로 읽어 박 수·합계와 맞는지 남긴다(선택 모양은 추정이라 하나씩 시험한다).
    실제 경로는 목록의 `meta.hasItemizations` 로만 '명세가 있는가'를 본다 - 자식 행 목록에 기대지 않으므로
    이 문제와 무관하다. 다만 **자식 행의 수·합계는 검증하지 않는다.**
    → **2026-12-10 다섯 번째 실측 뒤: 숙박 결과 확인이 자식 행과 날짜를 API 로 읽는다.**
    화면의 `GetExistingExpenseEntry` 문서(12976자)를 변수 12개와 함께 **그대로** 다시 보내면 된다.
    우리가 줄여 만든 선택(`entry.itemizations` / `entry.travel` / 최상위 `travel`)은 전부 HTTP 400.
    응답: `data.employee.expenseReport.entry.itemizations[]`(id, transactionAmount, transactionDate,
    expenseType{id,code,name} …)와 `entry.travel{hotelCheckinDate, hotelCheckoutDate}`(숙박이 아니면 null).
    사람이 만든 2박 Hotel: 자식 2건, 자식 합 = 부모 금액, 자식 유형 Hotel, 날짜 있음.
    - 문서는 `src/concur_entry_document.py` 에 그대로 둔다(해시를 시험이 잡는다). 줄인 판을 쓰려면
      최상위 블록만 덜어내고 **실제 Concur 에서 먼저 확인**한다.
    - `gq.lodging_state(page, expense_id)` → `{checkin, checkout, items: [{amount, date, type_code}]}`,
      못 읽으면 None. 변수는 expenseId/reportId/userId/contextRole 과 `*AsID` 사본,
      `shouldFetchExpenseForm=false`(선언된 Boolean, `@include` 에만 쓰임 - **이 값으로 보낸 실측은 아직 없다**),
      `shouldFetchReportExceptions=false`, `isBondUser=false`, `showAttendeeField=false`,
      `expenseTypeChangeContext=null`.
    - `ApiDetailDriver.verify_edit`: 자식 수 = 박 수, 자식 금액 = `nightly_split(금액, 박 수)`(순서 무관),
      입실·퇴실일 = 계획(travel 날짜를 못 읽으면 상세 폼의 날짜 대조에 맡긴다). 어긋나면 False.
      **못 읽으면 API 는 맞다고 하지 않는다** - 목록의 `hasItemizations` 가 False 면 '아직 반영 전'(False),
      아니면 화면 확인으로 넘긴다. 그냥 None 을 돌려주면 `execution` 의 반영 전 확인이 그 경비를
      반영하지 않고 멈추기 때문이다.
    - 전에는 `hasItemizations` 만 봐서 박 수·분할이 틀린 기존 명세도 통과했다. 이제 **이미 있는 명세가
      계획과 다르면 `_apply_lodging` 이 아무것도 보내기 전에 보류한다**: "기존 명세(N건)가 계획(1박 …원 ×
      M박)과 다릅니다 - 직접 확인해 주세요". 있는 명세는 유지하고 새로 만들지 않으므로(중복) 그대로 두면
      반영 → 확인 실패가 되풀이된다. 계획과 같은 기존 명세는 유지하고 확인도 통과한다.
      `entry.id` 가 expenseId 와 같은 값인지는 실측이 없어 대조하지 않는다(리포트 ID 만 대조).
    폼: `hotelCheckinDate`/`hotelCheckoutDate`(DATE_EDIT), `custom10` "Accommodation Location"
    (Domestic/International), `custom16` "Booking channel"("Concur (HRS)"/"Others").
    `_apply_lodging` 이 보내는 칸 ID 와 채널 이름은 맞는다. **숙박 위치 이름만 어긋났다** - 설정의 기본
    목록은 국내/해외인데 이 화면의 선택지는 Domestic/International 이라 유일하게 고르지 못하고 화면
    경로로 넘어갔을 것이다 → `lodging_fields` 가 같은 뜻의 이름으로 한 번 더 찾는다.
  - **마일리지.** Personal Car Mileage 의 (기존 경비) 폼: `passengerCount` "Number of Passengers"
    (INTEGER, 필수), `businessDistance`, `personalDistance`, `totalDistance`, `carKey` "Vehicle ID"
    (PICK_LIST, 선택지 2개), `fromLocation`, `toLocation`, `odometerStart`/`odometerEnd`(필수지만
    손으로 만든 경비에서는 null), `routeId`.
    우리 `create_mileage` 가 보내는 키는 `vehicleId`, `startLocation`, `endLocation`,
    `totalDistance`, `passengerCount` 다(2026-11-05 에 화면의 SaveNewExpenseEntry 에서 본 키).
    **기존 경비 폼의 칸 ID 와 이름이 다르다**(`carKey`↔`vehicleId`, `fromLocation`↔`startLocation`,
    `toLocation`↔`endLocation`). 만들 때의 입력 키와 폼의 칸 ID 가 원래 다른 것인지, 우리가 틀린 것인지는
    이 자료만으로는 알 수 없다 - 고치지 않았다.
    `create_mileage` 는 `GetNewExpenseEntry`(새 경비 폼)에 기대는데 이 계정에서 그 질의가 HTTP 400 이다.
    그래서 **이 계정에서는 API 로 마일리지를 만들지 못하고 화면 경로로 넘어간다**(`_create_by_api` 가
    보내기 전의 실패를 받아 화면으로 돌린다 - 막히지는 않는다). 화면 경로는 차량을 `popper-carKey` 로
    고르므로 `carKey` 와 맞는다.
  - 해외 통화 경비는 여전히 없다.

- **2026-12-10 다섯 번째 조사(b34b922): 참석자 창이 열렸고, 이미 든 참석자를 읽는 호출이 보였다.**
  안전장치는 지켜졌다(아무것도 치지 않음, 폼 변화 없음).
  - **참석자 창.** Business Meals 경비에서 `?modal=attendees` 로 열렸다. 제목 "참석자", 훅
    `attendees-dialog`. 검색은 DIV 콤보박스("이름 또는 기업 이메일로 검색")이고, 누르면 입력창이 그 창
    안이 아니라 **새로 뜬 다른 창(제목·훅 없는 팝오버)** 안에 생긴다. 창 안의 훅:
    `att-btn-advanced-options`, `sat-btn-remove-attendee`, `sat-btn-create-group`,
    `copy-from-request`, `name`, `sat-btn-save`, `sat-btn-cancel`, 행마다 체크박스.
    → 조사는 그 팝오버가 우리가 누른 콤보박스의 것이라고 확인될 때만 그 입력창에 친다(누른 뒤에 생겼고,
    경비 상세 칸을 품지 않고, 다른 제목의 창이 아니며, aria-controls/owns · 초점 이동 · 목록 그릇의
    자동완성 입력창 중 하나).
  - **이미 든 참석자를 읽는 길.** 창이 열릴 때 구형 라우터 `Attendee.GetAttendeesForProdCode` 가 나간다
    (스위치 헤더 camelcase/fixjson/x-nui = Y). `data` 는 **자리로 넘기는 값 23개의 배열**이고, 응답의
    `records[]` 에 `atnKey, atnTypeKey, atnTypeCode, firstName, lastName, emailAddress, empKey,
    externalId, versionNumber, currentVersion, transactionAmount, approvedAmount, instanceCount,
    isDeleted, crnKey` 가 있다. **23개 자리에 무엇이 들어가는지 알면** `verify_edit` 가 참석자 이름을
    화면이 아니라 API 로 읽을 수 있다 → 조사가 자리마다 형·길이·아는 ID(expenseId, reportId, rptKey,
    rpeKey, empKey, crnKey, userId)와 같은지를 남긴다(`calls[].args`). 저장 경로는 아직 그대로 둔다 -
    다음 실행의 START 흐름이 화면의 저장 호출을 잡은 뒤에 본다.
  - 같이 나간 호출:
    `FormsAndFields.GetAttendeeListFieldsForEntry`(구형),
    `GetAttendeesMeta(reportId, expenseId, rptKey, userId, contextRole)` → `attendeesMetaData {rpeKey,
    crnKey(int), areKey, uiParentRpeKey, canCopyFromRequest, showCopyFromRequest}`,
    `GetExpenseProviderData(reportId, userId, contextRole, includeCXP, includeAttendeeTypes)` → 최상위
    `empKey`, `attendeeSettings`, `legacyReportDetails.policyExpenseTypes.expenseTypesList[]`
    (`expKey, expCode, name, unallowAtnTypeKeys, defaultAtnTypeKey, allowEditAtnAmt …`), 그리고
    `attendeeTypes @include(if: $includeAttendeeTypes) {atnTypeKey, atnTypeCode, name, isDeleted …}` -
    **참석자 유형을 GraphQL 로 주는 필드가 있다**(아직 쓰지 않는다. 구형 라우터를 대신할 수 있을지 볼 것),
    `GetMRUAttendees(includeAtnTypeKeys:[정수 2개], excludeKeys:[], allowedAtnTypeKeys, userId)` →
    `mruAttendees[10] {atnKey, atnTypeKey, 이름, emailAddress, versionNumber …}`.
    유형 키가 10개가 아니라 **2개**다 - 이 경비유형에 허용된 것만 넘기는 것으로 보인다
    (`unallowAtnTypeKeys` 를 뺀 것인지 조사가 남긴다: `type_key_relations`). 우리 검색이 400 인 이유가
    여기 있을 수 있다.
  - **참석자 유형을 묻는 화면의 방식.** `Attendee.GetAttendeeTypes` 의 `data` 는
    `{forEmpKey: <GetExpenseProviderData 의 empKey>}` 이고 **x-nui 헤더가 없다**. `forEmpKey=userId` 가
    null 이던 이유다(empKey 는 userId 가 아니다).
    → 실제 경로(`attendee_type_keys`)를 이 방식으로 바꾸는 일은 따로 진행한다. empKey 는
    `query GetExpenseProviderData { empKey }`(화면 문서의 부분)로 읽을 수 있을 것이다 - 조사가 이 방식도
    시험해 `attendee_types` 에 남긴다.
  - **숙박.** 자식 행과 날짜는 폼이 아니라 `employee.expenseReport.entry(expenseId)` 아래에 있다:
    `travel {hotelCheckinDate, hotelCheckoutDate}`, `itemizations[] {id, transactionAmount{value,
    currencyCode}, transactionDate, expenseType, approvedAmount, rpeKey, attendeeCount, meta}`.
    변수는 `$expenseId: String!` 류다(폼 쪽은 `ID!`). 우리가 폼 아래에 넣어 본 선택 셋은 그래서 400 이었다.
    화면 문서로는 2박 = 자식 2줄, 합 = 원래 금액, 자식 유형 Hotel 로 읽혔다.
    → 조사의 `lodging` 절이 화면 문서의 그 부분만 남긴 질의로 읽는다. 실제 경로의 숙박 확인
    (`verify_edit` 은 아직 목록의 `hasItemizations` 만 본다)을 이 길로 바꾸는 일은 따로 진행한다.

- **2026-12-10 화면이 `GetAttendeeTypes` 를 부르는 실제 순서**(`inspect-out/survey5-documents.json`).
  - 화면은 먼저 GraphQL `GetExpenseProviderData` 를 부른다. 최상위 `empKey`(`data.empKey`, 긴 문자열)가
    구형 라우터의 `forEmpKey` 다. **userId 와 다른 값이다** - `forEmpKey=userId` 가 null 이던 이유다.
  - 그 다음 `Attendee.GetAttendeeTypes` 를 `data={forEmpKey: <empKey>}`, 헤더 `camelcase=Y`,
    `fixjson=Y`, `content-type: application/json`, **`x-nui` 없이** 부른다 → records 10건.
  - `gq.emp_key(page)` 가 `query GetExpenseProviderData { empKey }` 로 먼저 묻고, 거절되면 화면 문서를
    그대로(`includeCXP=false`, `includeAttendeeTypes=false`) 보낸다. 세션마다 한 번만 묻는다.
    짧은 문서가 실제로 받아들여지는지는 아직 실전에서 확인하지 않았다.
  - `attendee_type_keys` 는 이 모양을 먼저 시도하고(`gq.legacy(..., nui=False)`), empKey 를 못 읽거나
    비면 전의 순서(`{}` → `{forEmpKey: null}` → `{forEmpKey: userId}`, `x-nui` 있음)로 물러선다.
  - 같은 문서에 `attendeeTypes @include(if: $includeAttendeeTypes)` 가 있다. 유형 목록을 GraphQL 만으로
    받을 수 있을지도 모른다 - 아직 켜서 불러 보지 않았다.

- **2026-12-10 여섯 번째 조사(8e287fc): 화면의 검색을 잡았다. 다음 실행은 START 를 받으면 저장 호출을 잡는다.**
  안전장치는 지켜졌다(아무것도 저장하지 않음, `form_changed=false`). 리포트는 제출 전이고 Business Meals 가
  둘이다: 참석자 2명 든 것, 사용자가 시험용으로 만든 참석자 0명인 것(바꿔도 된다고 함).
  - **화면의 검색 문서.** `GetAttendeesByPredictiveSearch` 는 `fragment ...` 들로 시작하고 변수는
    `searchTerms, includeInactiveEmp, includeAtnTypeKeys, allowedAtnTypeKeys, excludeKeys, includeAttendeeDetails,
    userId(기본값 리터럴 있음)` 다. `includeAtnTypeKeys` 는 `[2, 2001]` 이었다(GetAttendeeTypes 의 키는 10개).
  - **조사 도구의 버그.** `_is_read` 가 문서의 맨 앞 낱말이 `query` 인지만 봐서 fragment 로 시작하는 문서를
    읽기가 아니라고 봤다 → 검색 요청을 `calls_after_typing` 에 잡고도 `page_request_resent` 가 '잡지 못했습니다'
    였다. 이제 맨 바깥의 작전 종류를 모두 본다(쓰기 작전이 없고 query 가 있으면 읽기).
  - `page_request_resent` 는 잡은 검색을 (a) 화면과 같은 유형 키, (b) GetAttendeeTypes 의 유형 키 전부로 다시
    보내고 **결과 수만** 남긴다(`same_type_keys`, `all_GetAttendeeTypes_keys`).
  - `attendee_types.type_records` / `type_key_relations.type_records`: 유형마다 `atnTypeKey, atnTypeCode,
    isIncluded, isPublic, permitAdds, systemRecord, name`(설정값). `sent_equals_types_where` 는 화면이 보낸 키가
    어느 깃발이 켜진 유형과 같은지 본다 - 왜 `[2, 2001]` 인지 가르려는 것.
  - `GetAttendeesForProdCode` 의 3번 자리(4자리 문자열)·12번 자리(6글자 문자열)는 모른다. 자리 인자를 이제 응답
    속 설정 키(`crnKey, policyKey, currencyKey, atnListFormKey, formKey, itemizeFormKey, expKey, expCode …`,
    이름은 `키(부모)`, 긴 목록은 이 경비유형의 항목만)와 경비유형 `id`·`code` 와도 견주고, **숫자를 문자열로
    보내도 같은 수면 같다**고 본다(`'0087'` = 87).
  - **START 흐름(`api_survey_testdata`).** 대상은 폼에 `attendees` 칸이 있고 `attendeeCount == 0`,
    `meta.hasAttendees is False` 인 Business Meals 경비 **딱 한 건**(없거나 여럿이면 묻지 않는다). 리포트가 제출
    전으로 읽혀야 묻는다. 묻는 글에는 날짜·금액·유형만 있고 사람 이름은 없다. START 를 받으면:
    1. 참석자 창(`?modal=attendees`)을 열고, 검색창이 `attendees-dialog` 훅을 단 창의 것이고 표가 비어 있을 때만
       기본 참석자 첫 항목을 친다(팝오버 규칙은 조사와 같다). 화면의 검색 응답을 기다린다.
    2. 이름이 맞는 결과가 딱 하나일 때만 고른다. 표에 그 한 사람만 올라오고 경비 상세 폼 값이 그대로일 때만
       창 안의 `sat-btn-save` 를 누른다. 누르기 직전부터 창이 닫힐 때까지의 요청이 phase `save`.
    3. 목록 API 의 `attendeeCount` 가 표 줄 수(1)가 됐는지, 창이 열릴 때 화면이 보낸
       `Attendee.GetAttendeesForProdCode` 를 같은 본문·스위치 헤더로 다시 보내 records 가 1건인지 본다.
    4. 창을 다시 열어(phase `reopen`) 표가 그 사람 한 줄일 때만 그 줄을 체크 → 창 안의
       `sat-btn-remove-attendee` → 표가 비면 창 안의 `sat-btn-save`(phase `remove`). 목록 API 의 수가 0 인지 본다.
    하나라도 확실하지 않으면 멈추고(저장하지 않고 나온다) 손으로 고칠 것을 콘솔에 한국어로 적는다
    (`manual_fix`). 저장 뒤 수가 1 이 아니면(예: 본인이 기본 참석자로 같이 들어감) 빼지 않고 멈춘다.
- **2026-12-10 참석자 검색을 화면 문서로 바꿨다**(여섯 번째 실측, `inspect-out/survey6-search.json`).
  - 우리가 줄여 만든 `GetAttendeesByPredictiveSearch` 는 실제 계정에서 HTTP 400 이었다. 이제
    화면이 보낸 문서를 그대로 보낸다(`src/concur_attendee_search_document.py`, 2926자, sha256 고정 -
    `tests/test_graphql_attendee_search.py`). `$userId` 기본값은 조사가 가린 `"<str>"` 그대로라
    **userId 를 항상 변수로 넘긴다.**
  - 변수: `searchTerms`, `includeInactiveEmp=false`, `includeAttendeeDetails=false`, `excludeKeys=[]`,
    `userId`, `includeAtnTypeKeys` = `allowedAtnTypeKeys` = 유형 키. 화면은 두 자리에 정수 2개씩을
    보냈다(`allowedAtnTypeKeys` 값은 가려져 있어 같은 목록이라는 것은 추정이다).
  - 유형 키: `gq.ATTENDEE_TYPE_KEYS` 를 정해 뒀으면 그것, 아니면 `GetAttendeeTypes` 의 전체 키
    (`gq.search_type_keys`). 화면은 Business Meals (Staff Only) 에서 10개 중 `[2, 2001]` 만 보냈는데
    **경비유형마다 그 둘을 고르는 규칙은 아직 모른다** - 그래서 기본값은 비워 뒀다.
  - 전체 목록이 **HTTP 400** 이면 한 번만 좁혀서 다시 묻는다(`gq.staff_or_guest_keys`): `atnTypeCode`
    에 `EMP` 나 `GUEST` 가 들어 있고 `isIncluded` 가 명시적으로 N/false 가 아닌 유형. `permitAdds`,
    `isPublic` 은 보지 않는다. **실제 레코드 값으로 확인한 규칙이 아니라 추정이다.** 좁혀서 된 세션은
    다음 사람부터 좁힌 키로 바로 묻는다. 정해 둔 키가 400 이면 다시 묻지 않는다.
  - 실패는 전부 `NotSent` → 화면 경로. 응답은 `data.attendeesByPredictiveSearch.attendees[]`
    (`atnKey, atnTypeKey, atnTypeCode, firstName, lastName, preferredName, emailAddress,
    versionNumber …`). 묶음(`AttendeeGroup`, `atnKey` 없음)은 후보에서 뺀다. `pick_attendee` 의 규칙은
    그대로다 - 메일 계정 이름이 유일하게 맞거나, 이름이 유일하게 맞을 때만 고른다.
  - **저장(`SaveExpenseAttendees`)은 건드리지 않았다.** 아직 실측하지 못했다.
  - 아직 실전에서 확인하지 않은 것: 전체 키 10개를 화면 문서가 받아 주는지, 좁히는 규칙이 맞는지.
- **2026-12-10 마일리지 조사(`src/api_survey_mileage.py`, survey.bat 의 `mileage` 절).**
  짐작한 문서(`GetNewExpenseEntry` 400, 입력 키 `vehicleId`/`startLocation`/`endLocation`)를 더 고치지 않고
  화면이 보내는 것을 잡는다.
  - **읽기(늘).** 리포트 화면에서 `add-expense-menu-button` → 새 경비(New Expense/Create New Expense/
    수동으로 경비 생성) → Personal Car Mileage 를 누른다. 누를 것은 훅이나 **정확한 글자**가 하나일 때만,
    그리고 누르기 전에 없던 것만(목록의 기존 'Personal Car Mileage' 행은 받지 않는다). 폼이 뜨는 동안의
    요청을 `phase` 로 나눠 남긴다(`menu` / `type_list` / `form_load` / `leave`). 아무것도 치지 않고 주소로
    리포트에 돌아간다(브라우저가 물으면 나간다 = 저장 안 함). 앞뒤로 API 로 경비 ID 집합을 대조하고, 바뀌었으면
    멈추고 손으로 확인하는 순서를 보여 준다. 그동안 화면이 쓰기 요청을 보냈으면 `writes_seen` 에 남기고 시험을
    하지 않는다. 폼의 칸 라벨·ID·훅(값 없음)은 `screen` 에 남는다.
  - **사람이 만든 마일리지 경비**를 `concur_entry_document.DOCUMENT`(숙박 확인이 쓰는 화면 문서,
    `shouldFetchExpenseForm=true`)로 다시 읽어 칸 ID·라벨·control·값의 형(`__typename`)과 `entry` 의 꼴을 남긴다
    (`existing_entry.page_document`). 우리 질의(`EXISTING_FORM`+`__typename`)로 읽은 것도 나란히 둔다.
  - **시험(START).** 조건: 읽기 단계에서 폼을 열었고, 경비 수가 그대로이고, 쓰기 요청이 없었고, 리포트가
    `meta.isSubmitted=false` 로 읽혔고, 기본 차량이 차량 선택지(`carKey`/`vehicleId` 의 options)와 **유일하게**
    맞고, 지난 시험 경비(코멘트 `Auto-Concur 시험용 - 삭제하세요`)가 남아 있지 않을 것. 기본 차량은 설정
    `mileage_default_vehicle`, 없으면 `mileage-vehicles.json` 에 차량이 하나일 때 그 차량(둘 이상이면 거절).
    화면으로 한 건 만든다(오늘, TEST A → TEST B, 1 km, 1명, 그 코멘트 - 입력은 `mileage_concur` 의 찾기 규칙,
    저장은 `SAVE_BUTTONS_JS`). API 로 새 경비가 정확히 하나이고 코멘트가 맞는지 본 뒤 그 경비 주소를 열어
    `delete-expense` 를 누르고, **누른 뒤 새로 뜬 확인 창**(경비 폼 칸 없음, 글에 삭제/delete, 창 안의 단추가
    정확히 Delete/삭제 하나)일 때만 확인을 누른다. 경비 ID 집합이 처음과 같아졌는지 API 로 본다. 어디서든
    확실하지 않으면 멈추고 손으로 지우는 순서를 콘솔과 `test.manual_steps` 에 남긴다. API 로는 아무것도 쓰지
    않는다(테스트가 막는다).
  - **다음 실행이 알려 줄 것**(결과 파일 `mileage`):
    1. 화면이 새 마일리지 폼을 읽는 작전의 이름·문서·변수(`read_only.calls`, `calls_by_phase.form_load`,
       `calls.documents`). 그 응답에 차량 선택지가 든 폼 칸이 있었는지(`new_form_vehicle_options`).
    2. 저장 작전의 이름·문서·변수 이름과 `fields` 입력 키 전부(`test.save_requests[].fields_keys`). 값 대신
       우리가 친 값의 이름이 남는다: `=testOrigin`, `=testDestination`, `=testComment`, `=today`,
       `=vehicleOptionId`(차량 선택지 id), `=testDistance|testPassengers`(1). 즉 **어느 키가 출발지·도착지·
       차량·거리인지** 바로 읽힌다. 화면이 일부러 보내는 기본값 칸(국가·결제수단·환율 …)도 같은 목록에 있다.
    3. 저장 응답의 꼴(`calls[].response`) - 새 경비 id 가 어느 필드에 오는지, 금액이 계산돼 오는지.
    4. 지우기 작전(`test.delete_requests`). 이관하지 않는다 - 기록만 한다.
  - **그 다음에 바꿀 것**(`concur_graphql.py` 의 '화면의 문서를 잡으면 바꿀 자리'):
    `MILEAGE_FORM`(작전 이름·문서 - 화면 문서를 그대로), `mileage_form_variables`(화면이 보낸 변수 이름),
    `MILEAGE_SAVE`(저장 문서 - `@skip(if: $skip)` 를 붙여 사전검증 유지), `MILEAGE_SAVE_RESULT`(응답에서 새 경비를
    든 필드), `MILEAGE_VEHICLE_FIELD`(폼에서 차량 선택지를 읽는 칸, 아마 `carKey`), `MILEAGE_KEYS`(우리 값 →
    입력 키). `create_mileage` 의 나머지(필수 칸은 폼 값을 쓰고 못 채우면 안 보냄, 금액은 보내지 않음, `MaybeSent`
    면 화면으로 또 만들지 않음)는 그대로다. 저장 `args` 의 모양(`dataContext`/`userContext`)이 다르면 그 한 줄도
    바꾼다. 새 문서를 넣으면 `tests/test_graphql_scope.py` 의 `ALLOWED` 도 고친다.
  - 덤: 이 계정은 영어 화면이라 화면 경로(`mileage_concur.MILEAGE_TYPE_JS`)의 유형 이름 '자동차 마일리지'가
    'Personal Car Mileage' 와 맞지 않을 수 있다 - 조사의 `type_item` 으로 확인한 뒤 고친다(이번에는 손대지 않았다).
- **2026-12-10 일곱 번째 조사(dd84bc4): START 흐름의 막힌 곳 둘.** Concur 에는 아무것도 쓰지 않았다
  (참석자 `restored: true`, 마일리지는 시작하지 않음).
  - **참석자: 결과 맞추기가 0건.** 확인된 팝오버의 검색창에 쳤고 화면은 `GetAttendeesByPredictiveSearch` 를 보냈다.
    같은 검색을 API 로 다시 보내면 후보가 딱 하나(`picked_uniquely: true`)였는데, 보이는 결과를 **검색어 글자**로
    맞추던 규칙(`looksLike`)은 0건이었다. 검색어(메일 계정)와 결과에 보이는 글자('Last, First', 메일·유형 꼬리표)가
    다를 수 있다. → 이제 **화면의 검색 응답(마지막 것)** 의 후보를 기준으로 삼는다(`page_candidate`, 메모리에만).
    후보가 하나면 그 사람, 여럿이면 `gq.pick_attendee` 가 유일하게 고를 때만. 보이는 결과 가운데 그 사람의 메일 주소가
    들어 있거나(대소문자 무시), 성과 이름(firstName 또는 preferredName)의 토막이 순서와 상관없이 모두 든 것을 센다.
    찾는 곳: 확인된 팝오버 안 / 참석자 창 안 / 검색창·콤보박스가 aria(controls·owns·activedescendant, 목록 쪽
    labelledby)로 이어 둔 목록. 이어지지 않은 새 목록은 세기만 한다(`unlinked_fresh`). 5초까지 기다리고, **딱 하나일
    때만** 고른다. 진단 `options_seen` 에는 글자 없이 결과 수·찾은 곳·결과마다 `contains_email/last/first`·글자 수만
    남는다. 표의 줄을 알아볼 때도 검색어 또는 그 후보로 본다(줄 수 1 조건은 그대로). 다른 관문(저장은 확인된
    `attendees-dialog` 안에서만, 수 확인, 빼기, 손으로 고칠 순서)은 바꾸지 않았다.
  - **마일리지: 읽기 단계가 쓰기를 봤다며 거절.** `MatchAvailableExpensesToReport ×2` 는 Concur 리포트 화면이 열릴 때마다
    **스스로** 보내는 쓰기다(지난 조사의 열기 단계마다 있었다). 우리는 보내지 않는다(우리 API 호출은 page 의 요청
    이벤트에 잡히지도 않는다). → 이 이름 하나만, 이동 단계(`open/menu/type_list/form_load/leave`)에서, 문서의 맨 바깥
    작전이 그 쓰기 하나뿐일 때만 `page_auto_writes` 로 따로 남기고 막지 않는다. 다른 쓰기는 여전히 거절한다.
    경비 수는 22 → 22 로 그대로였다.
  - 읽기 단계는 화면의 진짜 `GetNewExpenseEntry` 문서를 잡았다(칸 42개, `backendMileageConfigs.Car_GetCarConfigs` 에 차량 2대).
  - **새 경비 화면의 훅**으로 채운다(라벨 찾기 규칙을 버렸다): 차량 `field-carKey__input`(없으면 `field-carKey`) →
    날짜 `field-transactionDate`(입력칸 `#transactionDate-date-input-field-input`, ISO) → `field-fromLocation` TEST A →
    `field-toLocation` TEST B → `field-businessDistance` 1 → `field-passengerCount` 1 → `field-comment`(textarea '설명')
    시험 표시. 결제수단(`field-paymentType__input`)은 건드리지 않는다. 저장은 `exp-save-expense` 가 하나일 때만.
    훅마다 보이는 것이 하나이고 그 안의 입력칸이 하나여야 치고, 친 값이 칸에 남았는지 본다(날짜는 비지 않았는지만).
    **차량:** 선택지는 `popper-carKey` 안이나 차량 칸이 aria 로 가리키는 목록 안의 것만 보고, 글자가 기본 차량과 정확히
    같은 것이 하나(없으면 '이름 + 공백' 으로 시작하는 것이 하나)일 때만 고른다. 아니면 저장 전에 멈춘다. 고른 뒤 차량
    칸에 그 이름이 보여야 한다. 저장·확인·삭제 순서는 그대로다.
  - **자리 인자.** 23개짜리 `Attendee.GetAttendeesForProdCode` 의 3번 자리는 `policyKey`(legacyReportDetails) 로
    확인됐다 - 결과에 `known_as` 로 붙는다. 12번 자리(6글자 문자열)는 아직 모른다. 이제 정책 경비유형 목록
    (`legacyReportDetails.policyExpenseTypes.expenseTypesList`, dict 아래 목록)에서 **이 경비유형 항목**의
    `code`·`expKey`·`expCode`·`atnListFormKey`·`formKey`·`itemizeFormKey` 도 후보로 문자열로 견준다
    (`키(policyExpenseTypes)`). 유형 키 관계(`_type_key_relations`)도 이 꼴을 읽는다.
  - **검색 유형 키.** 화면이 보낸 `includeAtnTypeKeys [2, 2001]` 은 EMPLOYEE·SYSEMP 였다. GetAttendeeTypes 의 10개 전부로
    다시 보내도 후보 1명으로 됐다 - 전체 키로 묻는 지금 기본값을 바꿀 이유는 없다.
- **2026-12-10 여덟 번째 조사(89edcdb) - 참석자 결과 목록은 aria 로 이어져 있지 않다.** 화면의 검색 요청은 나갔고
  후보 1명이 왔다. 사용자가 지켜본 화면에서도 검색창 바로 밑에 그 사람이 떴다. 그런데 찾는 쪽은 팝오버·창·이어진 목록에서
  0건이었다(`unlinked_fresh: 1`, `focus_in_dialog: true`). 결과 목록이 검색창과 aria(controls·owns) 로 이어지지 않은
  곳(포털로 보임)에 그려진다. 그래서 이제 이어지지 않은 새 목록은 이럴 때만 받는다: 이어진 결과가 없고, 치기 전에 없던
  목록이 딱 하나이고, 초점이 참석자 창 안이고, 그 목록이 검색창 바로 밑(상자 위치)에 있고, 경비 폼 밑이 아니고,
  후보(메일 또는 성·이름 토막)와 맞는 줄이 딱 하나일 때. 줄에 `role="option"` 이 없어도(div·li·button) 줄 글자로 맞춘다.
  진단 `unlinked_lists`(role·tag·줄 수·자리·훅·검색창 밑인지, 줄마다 메일/이름이 맞는지 참·거짓만)와
  `unlinked_verdict` 가 남는다.
  - **GetAttendeeTypes:** `forEmpKey` 가 null 이어도 빈 값이어도 10건이 온다. `userId` 를 넣으면 null(데이터 없음)이다.
- **2026-12-10 아홉~열한 번째 조사(survey9~11) - 화면이 실제로 보낸 쓰기 셋.** 값은 남기지 않았다(꼴과 키뿐).
  - **마일리지 만들기 = `SaveNewExpenseEntry`** (아홉 번째에서 잡았다, 문서 10342자 →
    `src/concur_mileage_save_document.py` 에 그대로). 한 문서에 쓰기 둘:
    `createExpense(dataContext: {reportId, fields, taxFields, expenseListDetailFormId, attendees}, userContext:
    {userId, contextType})` 와 `CDS_addRecentExpenseTypes`(최근 경비유형 기록). 변수는 `attendees`·`contextRole`·
    `expenseListDetailFormId`·`expenseTypeId`·`fields`·`policyId`·`reportId`·`shouldIncludeRpeKey`·
    `showAttendeeField`·`taxFields`·`userId`. `@skip` 이 없어 사전검증은 못 한다.
    - `fields` 의 입력 키는 **31개**다(`concur_graphql.MILEAGE_FIELD_KEYS`, `create_mileage` 가 이 집합과 다르면
      보내지 않는다): `expenseTypeId` `transactionDate` `countryCode` `startLocation` `endLocation`
      `taxRateLocation` `paymentTypeId` `exchangeRate` `isExpensePartOfTravelAllowance` `receiptTypeId` `comment`
      `custom13` `custom14` `isMarkedAsHigherRate` `routeId` `vehicleId` `odometerStart` `odometerEnd`
      `personalDistance` `totalDistance` `passengerCount` `hasTrailerAttached` `hasCaravanAttached`
      `hasPublicCharging` `hasMobileCanteenOrHeavyLoadAttached` `hasMachinery` `hasDogIncluded`
      `hasForestOrConstructionSiteRoadInRoute` `hasForestRoadInRoute` `transactionAmount` `receiptImageId`.
      폼의 칸 ID(`carKey`/`fromLocation`/`toLocation`/`businessDistance`)와 입력 키(`vehicleId`/`startLocation`/
      `endLocation`/`totalDistance`)는 이름이 다르다.
    - 저장 뒤 화면은 `AddMultipleRecentLists`(`hasLocationToSave`·`hasMruToSave`·`locationId`·`mruInput`)와
      `FindMatchingAvailableExpenses`(`contextRole`·`expenseId`·`reportId`·`userId`)를 더 보낸다. **우리는 보내지
      않는다**(최근 목록 기록과 카드 내역 맞추기라 경비 자체와 무관하다).
    - **새 경비 폼(`GetNewExpenseEntry`)의 PCARMILE 응답**에는 `backendMileageConfigs.Car_GetCarConfigs` 가 있고 그 안에
      차량마다 `CarDetail[]`(`CarKey`, `DistanceToDate`, `VehicleId` …)이 온다. `CarKey` 가 `carKey` 선택지 id 와
      같고, `odometerStart` 는 고른 차량의 `DistanceToDate` 에서 온다.
  - **리포트 목록에서 지우기는 줄을 체크해야 된다.** 저장하면 화면은 경비 상세가 아니라 리포트 목록으로 돌아오고,
    지우기 단추(`delete-expense`)는 목록 도구줄에 있으며 체크된 줄이 있어야 쓸 수 있다. 줄은 행 틀(role=row/tr)로는
    잡히지 않고 **체크박스의 접근 라벨**로 안다: `경비, <유형 이름>, KRW <천 단위 쉼표 금액>, 날짜, <ISO 날짜> 선택`.
    모두 선택은 `exp-chk-all-entries` 훅이다(고르지 않는다). 조사는 유형 이름·금액·날짜가 모두 맞는 체크박스가 딱
    하나일 때만 그것 하나를 체크하고 `delete-expense` 를 한 번 누른 뒤, 확인된 삭제 확인 창에서 한 번 확인하고
    API 로 사라졌는지 본다. **지우기 요청의 이름·변수는 아직 못 잡았다** - 열한 번째는 지난 시험 경비 한 건이
    남아 있어 시험을 건너뛰었다. 그래서 이제 그런 한 건(유형 코드 `PCARMILE` + 코멘트가 시험 표시와 정확히 같음 +
    같은 날짜·금액의 다른 마일리지 없음)은 START 뒤에 같은 순서로 먼저 지우고 `mileage.test.leftover_cleanup`
    (`found`·`deleted`·`delete_row`·`delete_requests`)에 남긴 뒤 만들기→지우기를 이어 간다. 둘 이상이거나 하나라도
    확실하지 않으면 지금처럼 멈추고 손으로 지우는 순서를 알려 준다.
  - **참석자 검색 결과 목록.** 검색창과 aria 로 이어지지 않은 `ul[role=listbox]` 가 전체 화면 오버레이 안, 입력칸
    약 12px 아래에 그려진다. 한 사람을 고르면 화면은 구형 라우터 `Attendee.GetAttendeeData(33글자 키, 8글자 이하
    문자열, "", empKey)` 를 부른다(자리 인자 4개, 응답은 33글자 이상 문자열 4개짜리 목록).
  - **참석자 저장 = GraphQL `SaveExpenseAttendees`** (열한 번째에서 화면이 보낸 것을 처음 잡았다) →
    `employee.saveAttendeesLegacy(params: {reportId, entryId, attendees: [{atnKey, atnTypeCode, versionNumber,
    instanceCount, transactionAmount}]})`. **목록을 통째로 교체한다** - 빼기는 `attendees: []` 를 보낸다. 저장 뒤
    화면은 `GetExistingExpenseEntry` 를 다시 읽는다. `attendeeCount` 0 → 1 → 0 을 실제 화면에서 확인했다(넣고
    되돌림). 우리 문서(`concur_graphql.SAVE_ATTENDEES`)의 다섯 필드와 같다.
