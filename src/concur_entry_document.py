"""화면이 보내는 GetExistingExpenseEntry 문서 그대로 (2026-12-10 다섯 번째 실측, 12976자).

숙박 명세 자식 행(entry.itemizations)과 입실·퇴실일(entry.travel)을 읽는 데 쓴다.
**한 글자도 고치지 않는다.** 우리가 줄여 만든 선택(entry.itemizations / entry.travel / travel)은
전부 HTTP 400 이었고, 이 문서를 변수와 함께 그대로 다시 보낸 것만 됐다. 줄인 판을 쓰려면 먼저
실제 Concur 에서 되는지 확인해야 한다. 고쳐지면 tests/test_graphql_lodging_state.py 의 해시가 잡는다.
"""

SHA256 = 'ce8ca3fd23c2c52b00546626c656a244888ae1a511c867b061093252988226c8'

DOCUMENT = '''query GetExistingExpenseEntry($expenseId: String!, $reportId: String!, $userId: String!, $contextRole: ContextRoleType!, $expenseIdAsID: ID!, $reportIdAsID: ID!, $userIdAsID: ID!, $shouldFetchExpenseForm: Boolean! = true, $shouldFetchReportExceptions: Boolean! = false, $expenseTypeChangeContext: ExpenseTypeChangeExistingExpenseContext, $isBondUser: Boolean! = false, $showAttendeeField: Boolean! = false) {
  expenseTypeFilters(
    userId: $userId
    contextRole: $contextRole
    reportId: $reportId
    expenseId: $expenseId
  ) {
    shouldFilterCashAdvanceExpenseTypes
    shouldFilterCompanyCarExpenseType
    shouldFilterPersonalCarExpenseType
    __typename
  }
  vehicleRegistrationInfo {
    hasPersonalCar
    hasCompanyCar
    __typename
  }
  entryExceptions(
    expenseId: $expenseId
    reportId: $reportId
    userId: $userId
    contextRole: $contextRole
  ) {
    ...EreEntryExceptionsFragment
    __typename
  }
  employee(userId: $userId, contextRole: $contextRole) {
    userId
    contextRole
    expenseReport(reportId: $reportId) {
      reportId
      rptKey
      reportDetails {
        ...ExpenseReportDetailsFragment
        __typename
      }
      entry(expenseId: $expenseId) {
        ...EreExpenseEntrySummaryFragment
        meta {
          isAiAssisted @include(if: $isBondUser)
          __typename
        }
        __typename
      }
      __typename
    }
    __typename
  }
  existingExpenseForm(
    dataContext: {expenseId: $expenseIdAsID, reportId: $reportIdAsID, expenseTypeChangeContext: $expenseTypeChangeContext}
    userContext: {userId: $userIdAsID, contextType: $contextRole}
  ) @include(if: $shouldFetchExpenseForm) {
    ...ExistingExpenseFormFragment
    __typename
  }
  reportExceptions(
    reportId: $reportId
    userId: $userId
    contextRole: $contextRole
  ) @include(if: $shouldFetchReportExceptions) {
    ...ReportExceptionsFragment
    __typename
  }
}

fragment EreEntryExceptionsFragment on EntryExceptions {
  reportId
  expenseId
  attendeesExceptionLevel
  transactionAmount {
    value
    currencyCode
    __typename
  }
  transactionDate
  expenseType {
    id
    code
    name
    meta {
      isJapanPublicTransportation
      __typename
    }
    __typename
  }
  countOfExceptions
  hasBlockingExceptions
  entryExceptions {
    allocationId
    exceptionCode
    expenseId
    isBlocking
    message
    parameters {
      entryExceptionAttendees {
        lastName
        firstName
        entryAmount
        crnCode
        totalExpensed
        totalAuthorized
        __typename
      }
      missingFields {
        missingSpecialParentField
        fields
        fieldIds
        __typename
      }
      __typename
    }
    parentExpenseId
    __typename
  }
  itemizationsExceptions {
    reportId
    expenseId
    attendeesExceptionLevel
    itemizationId
    transactionAmount {
      value
      currencyCode
      __typename
    }
    transactionDate
    expenseType {
      id
      code
      name
      meta {
        isJapanPublicTransportation
        __typename
      }
      __typename
    }
    countOfExceptions
    hasBlockingExceptions
    exceptions {
      allocationId
      exceptionCode
      expenseId
      isBlocking
      message
      parameters {
        entryExceptionAttendees {
          lastName
          firstName
          entryAmount
          crnCode
          totalExpensed
          totalAuthorized
          __typename
        }
        missingFields {
          missingSpecialParentField
          fields
          fieldIds
          __typename
        }
        __typename
      }
      parentExpenseId
      __typename
    }
    __typename
  }
  __typename
}

fragment ExpenseEntrySummaryFragment on ExpenseEntrySummary {
  allocationState
  approvedAmount {
    value
    currencyCode
    __typename
  }
  attendeeCount
  claimedAmount {
    value
    currencyCode
    __typename
  }
  eReceiptImageId
  expenseSourceIdentifiers {
    eReceiptId
    expenseCaptureImageId
    jptRouteId
    personalCardTransactionId
    quickExpenseId
    segmentId
    segmentTypeId
    tripId
    creditCardTransaction {
      id
      type
      __typename
    }
    __typename
  }
  expenseType {
    id
    code
    name
    meta {
      isJapanPublicTransportation
      __typename
    }
    __typename
  }
  id
  isImageRequired
  isPaperReceiptRequired
  isPersonalExpense
  jptRouteId
  location {
    city
    countryCode
    countrySubDivisionCode
    id
    name
    __typename
  }
  meta {
    canDelete
    hasAffidavit
    hasAllocation
    hasAttendees
    hasBlockingExceptions
    hasComments
    hasExceptions
    hasItemizations
    hasReceiptImage
    hasSource
    hasXmlReceipt
    hasSourceCreditCard
    hasSourceEReceipt
    hasSourceItinerary
    hasSourceExpenseIt
    hasSourceMobile
    hasSourcePersonalCard
    __typename
  }
  parentExpenseId
  paymentType {
    id
    code
    name
    __typename
  }
  receiptImageId
  rpeKey
  transactionAmount {
    value
    currencyCode
    __typename
  }
  postedAmount {
    value
    currencyCode
    __typename
  }
  transactionDate
  vendor {
    id
    description
    name
    __typename
  }
  __typename
}

fragment EreExpenseEntrySummaryFragment on ExpenseEntrySummary {
  ...ExpenseEntrySummaryFragment
  cctReceiptImageId
  travel {
    hotelCheckinDate
    hotelCheckoutDate
    __typename
  }
  itemizations {
    id
    attendeeCount
    allocationState
    isPersonalExpense
    approvedAmount {
      value
      currencyCode
      __typename
    }
    meta {
      canDelete
      hasAllocation
      hasAttendees
      hasComments
      hasExceptions
      hasBlockingExceptions
      __typename
    }
    expenseType {
      id
      code
      name
      __typename
    }
    rpeKey
    transactionAmount {
      value
      currencyCode
      __typename
    }
    transactionDate
    __typename
  }
  __typename
}

fragment AmountValueFragment on AmountValue {
  amountValue: value {
    value
    currencyCode
    __typename
  }
  __typename
}

fragment BooleanValueFragment on BooleanValue {
  booleanValue: value
  isValid
  __typename
}

fragment DateValueFragment on DateValue {
  dateValue: value
  isValid
  __typename
}

fragment ExchangeRateValueFragment on ExchangeRateValue {
  value
  operation
  __typename
}

fragment ExpenseAmountFragment on ExpenseAmount {
  expenseAmountValue: value
  __typename
}

fragment FloatValueFragment on FloatValue {
  floatValue: value
  __typename
}

fragment IntegerValueFragment on IntegerValue {
  integerValue: value
  __typename
}

fragment ListItemValueFragment on ListItemValue {
  code
  id
  listItemValue: value
  __typename
}

fragment ListValueFragment on ListValue {
  isValid
  listValue: value {
    code
    id
    value
    __typename
  }
  __typename
}

fragment LocationValueFragment on LocationListValue {
  isValid
  locationValue: value {
    id
    name
    city
    value
    countryCode
    countrySubDivisionCode
    __typename
  }
  __typename
}

fragment StringValueFragment on StringValue {
  stringValue: value
  __typename
}

fragment FormFieldFragment on FormField {
  id
  label
  formFieldId
  value {
    ...AmountValueFragment
    ...BooleanValueFragment
    ...DateValueFragment
    ...ExchangeRateValueFragment
    ...ExpenseAmountFragment
    ...FloatValueFragment
    ...IntegerValueFragment
    ...ListItemValueFragment
    ...ListValueFragment
    ...LocationValueFragment
    ...StringValueFragment
    __typename
  }
  accessMode
  control
  dataType
  defaultValue {
    value
    code
    listItemId
    isValid
    __typename
  }
  sequence
  maximumLength
  tooltip
  hasLineSeparator
  isCopyDownSource
  itemizationCopyDownAction
  isExternalList
  targetFieldSettings {
    action
    formFieldId
    lhsOperandSource
    operator
    rhsOperand
    __typename
  }
  comments {
    comment
    creationDate
    isLatest
    createdForUserId
    author {
      first
      last
      preferred
      __typename
    }
    __typename
  }
  options {
    id
    code
    value
    __typename
  }
  isRequired
  list {
    id
    level
    parentId
    displayFormat
    defaultSearchBy: searchCriteria
    __typename
  }
  dataValidator {
    validationExpression
    failureMessage
    __typename
  }
  requiredForSave
  taxAuthorityId
  taxFormId
  showFieldForCountryCode
  __typename
}

fragment JptRouteSummaryFragment on JptRouteSummary {
  assignment
  companyId
  creationDateTime
  currencyCode
  distanceUnit
  documentId
  entryId
  eReceiptId
  fromLocation
  hasCommuterPassDeduction
  hasIcCard
  id
  isCheap
  isEasy
  isFast
  isEcoFriendly
  isExpress
  isIcTicket
  isLegacyData
  isRoundTrip
  lastModifiedDateTime
  originType
  routeUUID
  seatType
  toLocation
  totalAdditionalAmount
  totalAmount
  totalDistance
  transactionDate
  transactionId
  userId
  __typename
}

fragment ExistingExpenseFormFragment on ExistingExpenseForm {
  expenseId
  expenseTypeId
  travelRequestEntries {
    entries {
      id
      value
      __typename
    }
    __typename
  }
  mainForm(showAttendeeField: $showAttendeeField) {
    attendeesLinkAccessMode
    calculateTaxLinkAccessMode
    fields {
      ...FormFieldFragment
      __typename
    }
    isFormEditable
    __typename
  }
  meta {
    canAllocate
    canDelete
    hasMixedAllocations
    hasXmlReceipt
    __typename
  }
  backendMileageConfigs
  expenseTypeDetails {
    expenseTypeId
    quickTips
    __typename
  }
  jptRouteSummary {
    ...JptRouteSummaryFragment
    __typename
  }
  __typename
}

fragment ExpenseTypeFragment on ExpenseType {
  id
  name
  itemizationType
  text
  header
  parentName
  code
  visibilityCode
  itemizeStyle
  shouldAddUserAsDefaultAttendee
  allowEditAttendeeAmount
  allowEditAttendeeCount
  shouldDisplayAttendeeAmounts
  itemizationWizardId
  meta {
    isTravelAllowanceExpense
    canCombineExpense
    isItemizationAllowed
    isItemizationRequired
    hasItemizationWizard
    isJapanPublicTransportation
    __typename
  }
  __typename
}

fragment ExpenseReportDetailsFragment on ExpenseReportDetails {
  id
  allocationFormId
  reportType
  userId
  policy {
    id
    allowReceiptAffidavits
    receiptAffidavitExplanation
    receiptAffidavitAcceptance
    expenseListDetailFormId
    meta {
      canShowReceipts
      canUploadImagesToExpenses
      __typename
    }
    __typename
  }
  expenseTypes {
    ...ExpenseTypeFragment
    __typename
  }
  meta {
    isApproved
    canReopen
    isReopened
    isSubmitted
    canAddExpense
    canAllocateExpenses
    isReceiptImageAvailable
    hasRequest
    __typename
  }
  name
  claimedAmount {
    value
    currencyCode
    __typename
  }
  approvedAmount {
    value
    currencyCode
    __typename
  }
  reportTotal {
    value
    currencyCode
    __typename
  }
  currencyCode
  countryCode
  taxConfigId
  __typename
}

fragment EntryExceptionFragment on ExpenseEntryException {
  allocationId
  exceptionCode
  expenseId
  isBlocking
  message
  parentExpenseId
  parameters {
    entryExceptionAttendees {
      lastName
      firstName
      entryAmount
      crnCode
      totalExpensed
      totalAuthorized
      __typename
    }
    missingFields {
      missingSpecialParentField
      fields
      fieldIds
      __typename
    }
    __typename
  }
  __typename
}

fragment EntryExceptionsFragment on EntryExceptions {
  reportId
  expenseId
  attendeesExceptionLevel
  countOfExceptions
  hasBlockingExceptions
  transactionAmount {
    value
    currencyCode
    __typename
  }
  transactionDate
  expenseType {
    id
    code
    name
    meta {
      isJapanPublicTransportation
      __typename
    }
    __typename
  }
  entryExceptions {
    ...EntryExceptionFragment
    __typename
  }
  itemizationsExceptions {
    reportId
    expenseId
    itemizationId
    attendeesExceptionLevel
    countOfExceptions
    hasBlockingExceptions
    transactionAmount {
      value
      currencyCode
      __typename
    }
    transactionDate
    expenseType {
      id
      code
      name
      meta {
        isJapanPublicTransportation
        __typename
      }
      __typename
    }
    exceptions {
      ...EntryExceptionFragment
      __typename
    }
    __typename
  }
  __typename
}

fragment ReportExceptionsFragment on ReportExceptions {
  reportId
  countOfExceptions
  hasBlockingExceptions
  reportExceptions {
    allocationId
    exceptionCode
    expenseId
    parentExpenseId
    isBlocking
    message
    parameters {
      entryExceptionAttendees {
        lastName
        firstName
        entryAmount
        crnCode
        totalExpensed
        totalAuthorized
        __typename
      }
      missingFields {
        missingSpecialParentField
        fields
        fieldIds
        __typename
      }
      __typename
    }
    __typename
  }
  entryExceptions {
    ...EntryExceptionsFragment
    __typename
  }
  __typename
}'''
