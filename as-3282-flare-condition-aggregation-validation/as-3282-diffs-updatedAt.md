# AS-3282 / PR #6897 validation — old vs new aggregateFormSchemas

Compared production ACTIVE service-types with >=2 unique docx_draft-linked forms: 26 compared, 21 identical, 5 differ, 35 trivial (only 1 unique form).

## Root cause of all 5 diffs

None of the diffs touch `flare_condition`, `flare_ai`, or `flare_document` (the atomic keys AS-3282 targets). Every diff comes from the new `updatedAt`-based sort changing merge order for **all** fields, which flips which form wins on ordinary overlapping scalar values (previously: array-order-last wins; now: most-recently-updated wins).

## Differing service types

### Marble Resolution Package (without children) (03-01-01-7X)

- serviceTypeId: `6a0767e1f3da158c0e57639a`
- forms merged (in resourceSelector order): divorcePetitionTX, TX-SETTLEMENT-BUNDLE, AZPetition
- diff count: 13

| Path | Old | New |
|---|---|---|
| `properties.firstName.flare_required` | true | false |
| `properties.lastName.flare_required` | true | false |
| `properties.opposingPartyFirstName.flare_attorneyDisplay` | "Name" | "First name" |
| `properties.opposingPartyLastName.flare_attorneyDisplay` | "Name" | "Last name" |
| `properties.opposingPartyEmployed.flare_displayName` | "Is your spouse currently employed?" | "Is the opposing party currently employed?" |
| `properties.opposingPartyEmployed.flare_attorneyDisplay` | "Employment Status" | "Employment status" |
| `properties.numberChildren.flare_displayName` | "How many children under 18 do you and your spouse have together?" | "How many children under 18 do you and the opposing party have together?" |
| `properties.children.items.properties.name.flare_attorneyDisplay` | "Full name" | "Name" |
| `properties.caseCounty.flare_attorneyDisplay` | "What county has jurisdiction?" | "Case County" |
| `properties.opposingPartyMilitary.flare_subBucket` | "EMPLOYMENT_DETAILS" | "PERSONAL_DETAILS" |
| `properties.opposingPartyMilitary.flare_displayName` | "Is your spouse in the military?" | "Is your spouse a member of the U.S. military?" |
| `properties.placeMarried.flare_clientHelperText` | "City, state, and country" | "City and state" |
| `properties.childPregnancy.flare_bucket` | "CHILDREN" | "MARRIAGE" |

### Marble Response to Petition for Dissolution of Marriage with RFO for Support (01-01-01-3X)

- serviceTypeId: `69407ae209b20ea417021039`
- forms merged (in resourceSelector order): CA-ALL-FORMS, SUPPORT-RFO
- diff count: 63

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "First name" | "Opposing party's first name" |
| `properties.dateSeparated.flare_clientHelperText` | "Date when you stopped living together" | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." |
| `properties.otherCaseChildrenGen.flare_subBucket` | "CUSTODY_DETAILS" | "EXISTING_COURT_ORDERS" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes" | "Year you last filed taxes (whether filing single or married)" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 years?" | "Has your income changed significantly in past 12 months?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 years" | "Income change past 12 months" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to" | "Paid to:" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Do you have joint real estate with your spouse?" | "Did you purchase any real estate during your marriage?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Do you have joint vehicles owned with your spouse?" | "Did you purchase any vehicles during your marriage?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointSavingsQuestion.flare_displayName` | "Do you have joint savings accounts with your spouse?" | "Did you put any money into a savings account during your marriage?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Do you have joint checking accounts with your spouse?" | "Did you put any money into a checking account during the marriage?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Do you have joint credit union accounts with your spouse?" | "Did you put any money into a credit union account during the marriage?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you have joint cash with your spouse?" | "Do you or your spouse have any cash other than what's in your wallet?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have pending joint tax returns with your spouse?" | "Do you have any pending tax returns that haven't been paid to you yet?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse (with a cash value)?" | "Do you have any joint life insurance policies with your spouse with a cash value?" |
| `properties.jointStocksQuestion.flare_displayName` | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" | "Did you purchase any stocks or mutual funds during your marriage?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Do you have a joint retirement account with your spouse?" | "Did you contribute to an employer sponsored retirement account during your marriage?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Do you have a joint profit sharing plan with your spouse?" | "Did you purchase any IRAs or annuities during your marriage?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Do you have a joint profit sharing?" | "Joint profit sharing" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Do you have a joint accounts receivable with your spouse?" | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." | "E.g., loaning $5k to your brother" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Joint account receivable description" | "Loan description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Do you have a joint business with your partner?" | "Did you start any partnerships or business during the marriage?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other joint assets together with your spouse not listed above?" | "Do you have any other assets that you purchased during your marriage not already listed?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Do you own any of your own real estate?" | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Do you have your own vehicles?" | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleSavingsQuestion.flare_displayName` | "Do you have your own savings account?" | "Did you open any new savings accounts after separating?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Do you have your own checking account?" | "Did you open any new checking accounts after separating?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Do you have your own credit union accounts?" | "Did you open any new credit union accounts after separating?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Do you have your own life insurance policies with cash value?" | "Did you aquire any life insurance policies with cash value before marriage?" |
| `properties.soleStocksQuestion.flare_displayName` | "Do you have your own stocks, bonds, mutual funds, or secured notes?" | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Do you have your own retirement or pension accounts?" | "Did you contribute to an employer sponsored retirement account during your marriage?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" | "Did you purchase any IRAs or annuities before the marriage or after separating?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Do you have your own accounts receivable or unsecured notes owed?" | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." | "E.g., loaning $5k to your brother" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.solePartnershipQuestion.flare_displayName` | "Do you own your own business?" | "Did you start a business or partnership before the marriage or after separation?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have other assets not listed above that are your own?" | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you have pending joint tax returns with your spouse?" | "Do you and your spouse owe the state or federal tax authority any back taxes?" |
| `properties.jointLoansQuestion.flare_displayName` | "Do you have any joint unsecured loans with your spouse?" | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." | "E.g., borrowing $5k from your brother" |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other joint debts with your spouse?" | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" |
| `properties.soleLoansQuestion.flare_displayName` | "Do you have any outstanding unsecured loans that are only yours?" | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "A loan you owe to another person or entity. Usually personal in nature like to a family member." | "E.g., borrowing $5k from your brother" |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Do you have any outstanding support arrearages that are only yours?" | "Are you behind on child or spousal support to a previous spouse or partner?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts that are only yours?" | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" |

### Marble Uncontested Dissolution (without children) (01-01-40-X2)

- serviceTypeId: `69b4b8cb9d44d2ea193c01a7`
- forms merged (in resourceSelector order): CA-ALL-FORMS, CA-UNCONTESTED-BUNDLE
- diff count: 14

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyState.flare_displayName` | "State" | "City" |
| `properties.opposingPartyState.flare_attorneyDisplay` | "State" | "City" |
| `properties.dateSeparated.flare_clientHelperText` | "Date when you stopped living together" | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." |
| `properties.caseNumber.flare_displayName` | "Client's case number" | "What is the case number?" |
| `properties.caseNumber.flare_attorneyDisplay` | "Client's case number" | "Case Number" |
| `properties.household.items.properties.name.flare_attorneyDisplay` | "caseNumber" | "Household member" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 years?" | "Has your income changed significantly in past 12 months?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 years" | "Income change past 12 months" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |

### Marble Uncontested Dissolution (with children) (01-01-40-X1)

- serviceTypeId: `69b4b83bdb25f10a6cc06aac`
- forms merged (in resourceSelector order): CA-ALL-FORMS, CA-UNCONTESTED-BUNDLE
- diff count: 14

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyState.flare_displayName` | "State" | "City" |
| `properties.opposingPartyState.flare_attorneyDisplay` | "State" | "City" |
| `properties.dateSeparated.flare_clientHelperText` | "Date when you stopped living together" | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." |
| `properties.caseNumber.flare_displayName` | "Client's case number" | "What is the case number?" |
| `properties.caseNumber.flare_attorneyDisplay` | "Client's case number" | "Case Number" |
| `properties.household.items.properties.name.flare_attorneyDisplay` | "caseNumber" | "Household member" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 years?" | "Has your income changed significantly in past 12 months?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 years" | "Income change past 12 months" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |

### Marble Resolution Package (with children) (03-01-01-6X)

- serviceTypeId: `6a043966821cd79769fa3ef9`
- forms merged (in resourceSelector order): divorcePetitionTX, TX-SETTLEMENT-BUNDLE, AZPetition
- diff count: 13

| Path | Old | New |
|---|---|---|
| `properties.firstName.flare_required` | true | false |
| `properties.lastName.flare_required` | true | false |
| `properties.opposingPartyFirstName.flare_attorneyDisplay` | "Name" | "First name" |
| `properties.opposingPartyLastName.flare_attorneyDisplay` | "Name" | "Last name" |
| `properties.opposingPartyEmployed.flare_displayName` | "Is your spouse currently employed?" | "Is the opposing party currently employed?" |
| `properties.opposingPartyEmployed.flare_attorneyDisplay` | "Employment Status" | "Employment status" |
| `properties.numberChildren.flare_displayName` | "How many children under 18 do you and your spouse have together?" | "How many children under 18 do you and the opposing party have together?" |
| `properties.children.items.properties.name.flare_attorneyDisplay` | "Full name" | "Name" |
| `properties.caseCounty.flare_attorneyDisplay` | "What county has jurisdiction?" | "Case County" |
| `properties.opposingPartyMilitary.flare_subBucket` | "EMPLOYMENT_DETAILS" | "PERSONAL_DETAILS" |
| `properties.opposingPartyMilitary.flare_displayName` | "Is your spouse in the military?" | "Is your spouse a member of the U.S. military?" |
| `properties.placeMarried.flare_clientHelperText` | "City, state, and country" | "City and state" |
| `properties.childPregnancy.flare_bucket` | "CHILDREN" | "MARRIAGE" |

