"""화면이 보내는 GetNewExpenseEntry 문서 그대로 (2026-12-10 survey9 실측, 5302자).

마일리지 새 경비 폼(기본값·차량 선택지·backendMileageConfigs)을 읽는 데 쓴다.
**한 글자도 고치지 않는다.** 전에 줄여 만든 문서는 이 계정에서 HTTP 400 이었다.
고쳐지면 tests/test_graphql_mileage.py 의 해시가 잡는다.
"""

SHA256 = 'de86cde69235d9436d871160f59c741d8acf4af72e0f7bcaa286d71da9acd839'

DOCUMENT = '''fragment ExpenseTypeFragment on ExpenseType {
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

query GetNewExpenseEntry($reportId: String!, $userId: String!, $reportIdAsID: ID!, $userIdAsID: ID!, $expenseTypeId: ID!, $contextRole: ContextRoleType!, $shouldFetchExpenseForm: Boolean! = true, $expenseTypeChangeContext: ExpenseTypeChangeNewExpenseContext, $showAttendeeField: Boolean! = false) {
  expenseTypeFilters(
    userId: $userId
    contextRole: $contextRole
    reportId: $reportId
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
  employee(userId: $userId, contextRole: $contextRole) {
    userId
    contextRole
    expenseReport(reportId: $reportId) {
      reportId
      rptKey
      reportDetails {
        id
        allocationFormId
        userId
        policy {
          id
          expenseListDetailFormId
          meta {
            canUploadImagesToExpenses
            canShowReceipts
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
          __typename
        }
        name
        approvedAmount {
          value
          currencyCode
          __typename
        }
        currencyCode
        countryCode
        taxConfigId
        __typename
      }
      __typename
    }
    __typename
  }
  newExpenseForm(
    dataContext: {reportId: $reportIdAsID, expenseTypeId: $expenseTypeId, expenseTypeChangeContext: $expenseTypeChangeContext}
    userContext: {userId: $userIdAsID, contextType: $contextRole}
  ) @include(if: $shouldFetchExpenseForm) {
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
      __typename
    }
    meta {
      canAllocate
      __typename
    }
    expenseTypeDetails {
      quickTips
      __typename
    }
    backendMileageConfigs
    __typename
  }
}'''
