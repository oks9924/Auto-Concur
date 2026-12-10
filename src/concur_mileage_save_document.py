"""화면이 보내는 SaveNewExpenseEntry 문서 그대로 (2026-12-10 survey9 실측, 10342자).

마일리지 경비를 만드는 유일한 쓰기다. **한 글자도 고치지 않는다.** `@skip(if: $skip)` 가 없으므로
사전검증(dry run)은 못 한다 - 대신 보내기 전에 값을 전부 폼에서 정하고, 하나라도 못 정하면 보내지 않는다.
`CDS_addRecentExpenseTypes` 는 화면이 같은 문서로 함께 보내는 '최근 경비유형' 기록이다.
고쳐지면 tests/test_graphql_mileage.py 의 해시가 잡는다.
"""

SHA256 = '455679487b750d54bc277cfb02667af677049ad4db3605246f8f6d070e3c50bb'

DOCUMENT = '''mutation SaveNewExpenseEntry($reportId: ID!, $contextRole: ContextRoleType!, $userId: ID!, $fields: CreateExpenseFieldsInput!, $taxFields: [TaxField!] = null, $expenseTypeId: String!, $policyId: String!, $shouldIncludeRpeKey: Boolean = false, $expenseListDetailFormId: String, $showAttendeeField: Boolean! = false, $attendees: [CompactAttendeeInput!] = null) {
  createExpense(
    dataContext: {reportId: $reportId, fields: $fields, taxFields: $taxFields, expenseListDetailFormId: $expenseListDetailFormId, attendees: $attendees}
    userContext: {userId: $userId, contextType: $contextRole}
  ) {
    id
    rpeKey @include(if: $shouldIncludeRpeKey)
    reportDetails {
      ...ExpenseReportDetailsFragment
      __typename
    }
    entry {
      ...EreExpenseEntrySummaryFragment
      __typename
    }
    existingExpenseForm {
      ...ExistingExpenseFormFragment
      __typename
    }
    entryExceptions {
      ...EreEntryExceptionsFragment
      __typename
    }
    expenseTypeFilters {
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
    __typename
  }
  CDS_addRecentExpenseTypes(policyId: $policyId, expenseTypeId: $expenseTypeId)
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
}'''
