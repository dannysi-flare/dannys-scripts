# AS-3282 / PR #6897 validation (createdAt variant) — old vs new aggregateFormSchemas

Experimental variant: sorts forms by `createdAt` instead of `updatedAt` before merging (branch `data-collection/experiment/createdat-sort`, not pushed).

Compared production ACTIVE service-types with >=2 unique docx_draft-linked forms: 26 compared, 17 identical, 9 differ, 35 trivial (only 1 unique form).

## Root cause

Same mechanism as the updatedAt variant (sort change flips the merge winner for all overlapping fields, not just the atomic `flare_condition`/`flare_ai`/`flare_document` keys) — but **worse**: 9 service types differ here vs. 5 under `updatedAt`. `CA-ALL-FORMS` is an old, frequently-edited "living" form — created long ago but kept current via edits. Sorting by `createdAt` makes it look permanently "old," so it now *loses* conflicts to smaller, rarely-touched bundle forms it should be winning against, flipping several previously-identical bundles (e.g. CUSTODY-RFO / CA-ALL-FORMS) into diverging ones.

## Differing service types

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

### Marble Response to Petition for Dissolution of Marriage with RFO for Custody/Visitation (01-01-01-6X)

- serviceTypeId: `699639a9adaa875930223a8f`
- forms merged (in resourceSelector order): CUSTODY-RFO, CA-ALL-FORMS
- diff count: 62

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "Opposing party's first name" | "First name" |
| `properties.dateSeparated.flare_clientHelperText` | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." | "Date when you stopped living together" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes (whether filing single or married)" | "Year you last filed taxes" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 months?" | "Has your income changed significantly in past 12 years?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 months" | "Income change past 12 years" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to:" | "Paid to" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Did you purchase any real estate during your marriage?" | "Do you have joint real estate with your spouse?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles during your marriage?" | "Do you have joint vehicles owned with your spouse?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointSavingsQuestion.flare_displayName` | "Did you put any money into a savings account during your marriage?" | "Do you have joint savings accounts with your spouse?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Did you put any money into a checking account during the marriage?" | "Do you have joint checking accounts with your spouse?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Did you put any money into a credit union account during the marriage?" | "Do you have joint credit union accounts with your spouse?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you or your spouse have any cash other than what's in your wallet?" | "Do you have joint cash with your spouse?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have any pending tax returns that haven't been paid to you yet?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse with a cash value?" | "Do you have any joint life insurance policies with your spouse (with a cash value)?" |
| `properties.jointStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds during your marriage?" | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have a joint retirement account with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities during your marriage?" | "Do you have a joint profit sharing plan with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Joint profit sharing" | "Do you have a joint profit sharing?" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" | "Do you have a joint accounts receivable with your spouse?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Loan description" | "Joint account receivable description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Did you start any partnerships or business during the marriage?" | "Do you have a joint business with your partner?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other assets that you purchased during your marriage not already listed?" | "Do you have any other joint assets together with your spouse not listed above?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" | "Do you own any of your own real estate?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" | "Do you have your own vehicles?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleSavingsQuestion.flare_displayName` | "Did you open any new savings accounts after separating?" | "Do you have your own savings account?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Did you open any new checking accounts after separating?" | "Do you have your own checking account?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Did you open any new credit union accounts after separating?" | "Do you have your own credit union accounts?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Did you aquire any life insurance policies with cash value before marriage?" | "Do you have your own life insurance policies with cash value?" |
| `properties.soleStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" | "Do you have your own stocks, bonds, mutual funds, or secured notes?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have your own retirement or pension accounts?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities before the marriage or after separating?" | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" | "Do you have your own accounts receivable or unsecured notes owed?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.solePartnershipQuestion.flare_displayName` | "Did you start a business or partnership before the marriage or after separation?" | "Do you own your own business?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" | "Do you have other assets not listed above that are your own?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you and your spouse owe the state or federal tax authority any back taxes?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLoansQuestion.flare_displayName` | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" | "Do you have any joint unsecured loans with your spouse?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" | "Do you have any other joint debts with your spouse?" |
| `properties.soleLoansQuestion.flare_displayName` | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" | "Do you have any outstanding unsecured loans that are only yours?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Are you behind on child or spousal support to a previous spouse or partner?" | "Do you have any outstanding support arrearages that are only yours?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" | "Do you have any other outstanding debts that are only yours?" |

### Marble Petition for Dissolution of Marriage with RFO for Support (01-01-01-4X)

- serviceTypeId: `69407ae4514329450d61f09f`
- forms merged (in resourceSelector order): SUPPORT-RFO, CA-ALL-FORMS
- diff count: 63

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "Opposing party's first name" | "First name" |
| `properties.dateSeparated.flare_clientHelperText` | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." | "Date when you stopped living together" |
| `properties.otherCaseChildrenGen.flare_subBucket` | "EXISTING_COURT_ORDERS" | "CUSTODY_DETAILS" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes (whether filing single or married)" | "Year you last filed taxes" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 months?" | "Has your income changed significantly in past 12 years?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 months" | "Income change past 12 years" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to:" | "Paid to" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Did you purchase any real estate during your marriage?" | "Do you have joint real estate with your spouse?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles during your marriage?" | "Do you have joint vehicles owned with your spouse?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointSavingsQuestion.flare_displayName` | "Did you put any money into a savings account during your marriage?" | "Do you have joint savings accounts with your spouse?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Did you put any money into a checking account during the marriage?" | "Do you have joint checking accounts with your spouse?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Did you put any money into a credit union account during the marriage?" | "Do you have joint credit union accounts with your spouse?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you or your spouse have any cash other than what's in your wallet?" | "Do you have joint cash with your spouse?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have any pending tax returns that haven't been paid to you yet?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse with a cash value?" | "Do you have any joint life insurance policies with your spouse (with a cash value)?" |
| `properties.jointStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds during your marriage?" | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have a joint retirement account with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities during your marriage?" | "Do you have a joint profit sharing plan with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Joint profit sharing" | "Do you have a joint profit sharing?" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" | "Do you have a joint accounts receivable with your spouse?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Loan description" | "Joint account receivable description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Did you start any partnerships or business during the marriage?" | "Do you have a joint business with your partner?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other assets that you purchased during your marriage not already listed?" | "Do you have any other joint assets together with your spouse not listed above?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" | "Do you own any of your own real estate?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" | "Do you have your own vehicles?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleSavingsQuestion.flare_displayName` | "Did you open any new savings accounts after separating?" | "Do you have your own savings account?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Did you open any new checking accounts after separating?" | "Do you have your own checking account?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Did you open any new credit union accounts after separating?" | "Do you have your own credit union accounts?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Did you aquire any life insurance policies with cash value before marriage?" | "Do you have your own life insurance policies with cash value?" |
| `properties.soleStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" | "Do you have your own stocks, bonds, mutual funds, or secured notes?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have your own retirement or pension accounts?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities before the marriage or after separating?" | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" | "Do you have your own accounts receivable or unsecured notes owed?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.solePartnershipQuestion.flare_displayName` | "Did you start a business or partnership before the marriage or after separation?" | "Do you own your own business?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" | "Do you have other assets not listed above that are your own?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you and your spouse owe the state or federal tax authority any back taxes?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLoansQuestion.flare_displayName` | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" | "Do you have any joint unsecured loans with your spouse?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" | "Do you have any other joint debts with your spouse?" |
| `properties.soleLoansQuestion.flare_displayName` | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" | "Do you have any outstanding unsecured loans that are only yours?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Are you behind on child or spousal support to a previous spouse or partner?" | "Do you have any outstanding support arrearages that are only yours?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" | "Do you have any other outstanding debts that are only yours?" |

### Marble Uncontested Divorce Bundle with Children (07-01-40-X1)

- serviceTypeId: `69e2d7755915030b0e5d7cee`
- forms merged (in resourceSelector order): GA-UNCONTESTED-BUNDLE, GA-ALL-FORMS
- diff count: 1

| Path | Old | New |
|---|---|---|
| `properties.children.items.properties.addyDate.flare_subBucket` | "ADDRESS_HISTORY" | "MINOR_CHILDREN" |

### Marble Response to Petition for Dissolution of Marriage RFO for Custody and Support (01-01-01-8X)

- serviceTypeId: `699f5d62e63fbba3a9f3e794`
- forms merged (in resourceSelector order): CUSTODY-SUPPORT-RFO, CA-ALL-FORMS
- diff count: 62

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "Opposing party's first name" | "First name" |
| `properties.dateSeparated.flare_clientHelperText` | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." | "Date when you stopped living together" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes (whether filing single or married)" | "Year you last filed taxes" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 months?" | "Has your income changed significantly in past 12 years?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 months" | "Income change past 12 years" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to:" | "Paid to" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Did you purchase any real estate during your marriage?" | "Do you have joint real estate with your spouse?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles during your marriage?" | "Do you have joint vehicles owned with your spouse?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointSavingsQuestion.flare_displayName` | "Did you put any money into a savings account during your marriage?" | "Do you have joint savings accounts with your spouse?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Did you put any money into a checking account during the marriage?" | "Do you have joint checking accounts with your spouse?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Did you put any money into a credit union account during the marriage?" | "Do you have joint credit union accounts with your spouse?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you or your spouse have any cash other than what's in your wallet?" | "Do you have joint cash with your spouse?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have any pending tax returns that haven't been paid to you yet?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse with a cash value?" | "Do you have any joint life insurance policies with your spouse (with a cash value)?" |
| `properties.jointStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds during your marriage?" | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have a joint retirement account with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities during your marriage?" | "Do you have a joint profit sharing plan with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Joint profit sharing" | "Do you have a joint profit sharing?" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" | "Do you have a joint accounts receivable with your spouse?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Loan description" | "Joint account receivable description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Did you start any partnerships or business during the marriage?" | "Do you have a joint business with your partner?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other assets that you purchased during your marriage not already listed?" | "Do you have any other joint assets together with your spouse not listed above?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" | "Do you own any of your own real estate?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" | "Do you have your own vehicles?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleSavingsQuestion.flare_displayName` | "Did you open any new savings accounts after separating?" | "Do you have your own savings account?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Did you open any new checking accounts after separating?" | "Do you have your own checking account?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Did you open any new credit union accounts after separating?" | "Do you have your own credit union accounts?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Did you aquire any life insurance policies with cash value before marriage?" | "Do you have your own life insurance policies with cash value?" |
| `properties.soleStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" | "Do you have your own stocks, bonds, mutual funds, or secured notes?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have your own retirement or pension accounts?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities before the marriage or after separating?" | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" | "Do you have your own accounts receivable or unsecured notes owed?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.solePartnershipQuestion.flare_displayName` | "Did you start a business or partnership before the marriage or after separation?" | "Do you own your own business?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" | "Do you have other assets not listed above that are your own?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you and your spouse owe the state or federal tax authority any back taxes?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLoansQuestion.flare_displayName` | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" | "Do you have any joint unsecured loans with your spouse?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" | "Do you have any other joint debts with your spouse?" |
| `properties.soleLoansQuestion.flare_displayName` | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" | "Do you have any outstanding unsecured loans that are only yours?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Are you behind on child or spousal support to a previous spouse or partner?" | "Do you have any outstanding support arrearages that are only yours?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" | "Do you have any other outstanding debts that are only yours?" |

### Marble Petition for Dissolution of Marriage with RFO for Custody/Visitation (01-01-01-5X)

- serviceTypeId: `699635fcadaa875930221c41`
- forms merged (in resourceSelector order): CUSTODY-RFO, CA-ALL-FORMS
- diff count: 62

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "Opposing party's first name" | "First name" |
| `properties.dateSeparated.flare_clientHelperText` | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." | "Date when you stopped living together" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes (whether filing single or married)" | "Year you last filed taxes" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 months?" | "Has your income changed significantly in past 12 years?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 months" | "Income change past 12 years" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to:" | "Paid to" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Did you purchase any real estate during your marriage?" | "Do you have joint real estate with your spouse?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles during your marriage?" | "Do you have joint vehicles owned with your spouse?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointSavingsQuestion.flare_displayName` | "Did you put any money into a savings account during your marriage?" | "Do you have joint savings accounts with your spouse?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Did you put any money into a checking account during the marriage?" | "Do you have joint checking accounts with your spouse?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Did you put any money into a credit union account during the marriage?" | "Do you have joint credit union accounts with your spouse?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you or your spouse have any cash other than what's in your wallet?" | "Do you have joint cash with your spouse?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have any pending tax returns that haven't been paid to you yet?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse with a cash value?" | "Do you have any joint life insurance policies with your spouse (with a cash value)?" |
| `properties.jointStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds during your marriage?" | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have a joint retirement account with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities during your marriage?" | "Do you have a joint profit sharing plan with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Joint profit sharing" | "Do you have a joint profit sharing?" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" | "Do you have a joint accounts receivable with your spouse?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Loan description" | "Joint account receivable description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Did you start any partnerships or business during the marriage?" | "Do you have a joint business with your partner?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other assets that you purchased during your marriage not already listed?" | "Do you have any other joint assets together with your spouse not listed above?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" | "Do you own any of your own real estate?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" | "Do you have your own vehicles?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleSavingsQuestion.flare_displayName` | "Did you open any new savings accounts after separating?" | "Do you have your own savings account?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Did you open any new checking accounts after separating?" | "Do you have your own checking account?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Did you open any new credit union accounts after separating?" | "Do you have your own credit union accounts?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Did you aquire any life insurance policies with cash value before marriage?" | "Do you have your own life insurance policies with cash value?" |
| `properties.soleStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" | "Do you have your own stocks, bonds, mutual funds, or secured notes?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have your own retirement or pension accounts?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities before the marriage or after separating?" | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" | "Do you have your own accounts receivable or unsecured notes owed?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.solePartnershipQuestion.flare_displayName` | "Did you start a business or partnership before the marriage or after separation?" | "Do you own your own business?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" | "Do you have other assets not listed above that are your own?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you and your spouse owe the state or federal tax authority any back taxes?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLoansQuestion.flare_displayName` | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" | "Do you have any joint unsecured loans with your spouse?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" | "Do you have any other joint debts with your spouse?" |
| `properties.soleLoansQuestion.flare_displayName` | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" | "Do you have any outstanding unsecured loans that are only yours?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Are you behind on child or spousal support to a previous spouse or partner?" | "Do you have any outstanding support arrearages that are only yours?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" | "Do you have any other outstanding debts that are only yours?" |

### Marble Uncontested Divorce Bundle without Children (07-01-40-X2)

- serviceTypeId: `69e2d868853845b851f8537f`
- forms merged (in resourceSelector order): GA-UNCONTESTED-BUNDLE, GA-ALL-FORMS
- diff count: 1

| Path | Old | New |
|---|---|---|
| `properties.children.items.properties.addyDate.flare_subBucket` | "ADDRESS_HISTORY" | "MINOR_CHILDREN" |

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

### Marble Petition for Dissolution of Marriage with RFO for Custody and Support (01-01-01-7X)

- serviceTypeId: `699f41d8a624e8ab4b4edc7d`
- forms merged (in resourceSelector order): CUSTODY-SUPPORT-RFO, CA-ALL-FORMS
- diff count: 62

| Path | Old | New |
|---|---|---|
| `properties.opposingPartyFirstName.flare_displayName` | "Opposing party's first name" | "First name" |
| `properties.dateSeparated.flare_clientHelperText` | "The date you stopped living together or began sleeping in separate rooms, if still sharing a home." | "Date when you stopped living together" |
| `properties.taxesYear.flare_displayName` | "Year you last filed taxes (whether filing single or married)" | "Year you last filed taxes" |
| `properties.generalIncomeChange.flare_displayName` | "Has your income changed significantly in past 12 months?" | "Has your income changed significantly in past 12 years?" |
| `properties.generalIncomeChange.flare_attorneyDisplay` | "Income change past 12 months" | "Income change past 12 years" |
| `properties.installment.items.properties.to.flare_displayName` | "Paid to:" | "Paid to" |
| `properties.jointRealEstateQuestion.flare_displayName` | "Did you purchase any real estate during your marriage?" | "Do you have joint real estate with your spouse?" |
| `properties.jointVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles during your marriage?" | "Do you have joint vehicles owned with your spouse?" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.jointVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.jointSavingsQuestion.flare_displayName` | "Did you put any money into a savings account during your marriage?" | "Do you have joint savings accounts with your spouse?" |
| `properties.jointCheckingQuestion.flare_displayName` | "Did you put any money into a checking account during the marriage?" | "Do you have joint checking accounts with your spouse?" |
| `properties.jointCreditUnionQuestion.flare_displayName` | "Did you put any money into a credit union account during the marriage?" | "Do you have joint credit union accounts with your spouse?" |
| `properties.jointCashQuestion.flare_displayName` | "Do you or your spouse have any cash other than what's in your wallet?" | "Do you have joint cash with your spouse?" |
| `properties.jointTaxRefundQuestion.flare_displayName` | "Do you have any pending tax returns that haven't been paid to you yet?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLifeInsuranceQuestion.flare_displayName` | "Do you have any joint life insurance policies with your spouse with a cash value?" | "Do you have any joint life insurance policies with your spouse (with a cash value)?" |
| `properties.jointStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds during your marriage?" | "Do you have any joint stocks, bonds, secured notes or mutual funds together with your spouse?" |
| `properties.jointRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have a joint retirement account with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities during your marriage?" | "Do you have a joint profit sharing plan with your spouse?" |
| `properties.jointProfitSharingQuestion.flare_attorneyDisplay` | "Joint profit sharing" | "Do you have a joint profit sharing?" |
| `properties.jointAccountsReceivableQuestion.flare_displayName` | "Did you loan another person other than your spouse money in the form of a personal loan during your marriage?" | "Do you have a joint accounts receivable with your spouse?" |
| `properties.jointAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you and your spouse by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.jointAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.jointAccountsReceivable.items.properties.description.flare_displayName` | "Loan description" | "Joint account receivable description" |
| `properties.jointPartnershipQuestion.flare_displayName` | "Did you start any partnerships or business during the marriage?" | "Do you have a joint business with your partner?" |
| `properties.jointOtherAssetQuestion.flare_displayName` | "Do you have any other assets that you purchased during your marriage not already listed?" | "Do you have any other joint assets together with your spouse not listed above?" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.jointOtherAssetQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.soleRealEstateQuestion.flare_displayName` | "Did you purchase any real estate before you were married, after you were separated, or through inheritance?" | "Do you own any of your own real estate?" |
| `properties.soleVehiclesQuestion.flare_displayName` | "Did you purchase any vehicles before the marriage, after you separated, or through inheritance?" | "Do you have your own vehicles?" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.0.name` | "Vehicle value" | "Vehicle Loan Statement" |
| `properties.soleVehiclesQuestion.flare_proofDocuments.1.name` | "Vehicle Loan Statement" | "Vehicle value" |
| `properties.soleSavingsQuestion.flare_displayName` | "Did you open any new savings accounts after separating?" | "Do you have your own savings account?" |
| `properties.soleCheckingQuestion.flare_displayName` | "Did you open any new checking accounts after separating?" | "Do you have your own checking account?" |
| `properties.soleCreditUnionQuestion.flare_displayName` | "Did you open any new credit union accounts after separating?" | "Do you have your own credit union accounts?" |
| `properties.soleLifeInsuranceQuestion.flare_displayName` | "Did you aquire any life insurance policies with cash value before marriage?" | "Do you have your own life insurance policies with cash value?" |
| `properties.soleStocksQuestion.flare_displayName` | "Did you purchase any stocks or mutual funds before the marriage, after separation, or through inheritance?" | "Do you have your own stocks, bonds, mutual funds, or secured notes?" |
| `properties.soleRetirementQuestion.flare_displayName` | "Did you contribute to an employer sponsored retirement account during your marriage?" | "Do you have your own retirement or pension accounts?" |
| `properties.soleProfitSharingQuestion.flare_displayName` | "Did you purchase any IRAs or annuities before the marriage or after separating?" | "Do you have your own profit-sharing, IRAs, deferred compensation, or annuities?" |
| `properties.soleAccountsReceivableQuestion.flare_displayName` | "Did you loan another person any money in the form of a personal loan, before the marriage or after the separating?" | "Do you have your own accounts receivable or unsecured notes owed?" |
| `properties.soleAccountsReceivableQuestion.flare_clientHelperText` | "E.g., loaning $5k to your brother" | "This is money owed to you by another person or entity. Usually personal in nature like a money loaned to a family member." |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.0.name` | "Accounts Receivable and notes" | "Money Owed to You" |
| `properties.soleAccountsReceivableQuestion.flare_proofDocuments.1.name` | "Money Owed to You" | "Accounts Receivable and notes" |
| `properties.solePartnershipQuestion.flare_displayName` | "Did you start a business or partnership before the marriage or after separation?" | "Do you own your own business?" |
| `properties.soleOtherAssetsQuestion.flare_displayName` | "Do you have any other assets that you purchased before the marriage, after separating, or through inheritance that are not already listed?" | "Do you have other assets not listed above that are your own?" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.0.name` | "Miscellaneous asset documentation" | "Other assets documentation" |
| `properties.soleOtherAssetsQuestion.flare_proofDocuments.1.name` | "Other assets documentation" | "Miscellaneous asset documentation" |
| `properties.jointTaxesQuestion.flare_displayName` | "Do you and your spouse owe the state or federal tax authority any back taxes?" | "Do you have pending joint tax returns with your spouse?" |
| `properties.jointLoansQuestion.flare_displayName` | "Have you borrowed any money from another person other than your spouse in the form of a personal loan during the marriage?" | "Do you have any joint unsecured loans with your spouse?" |
| `properties.jointLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you and your spouse owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.jointLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.jointLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.jointOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity that you obtained during the marriage?" | "Do you have any other joint debts with your spouse?" |
| `properties.soleLoansQuestion.flare_displayName` | "Have you borrowed any money from another person in the form of a personal loan before the marriage or after separating?" | "Do you have any outstanding unsecured loans that are only yours?" |
| `properties.soleLoansQuestion.flare_clientHelperText` | "E.g., borrowing $5k from your brother" | "A loan you owe to another person or entity. Usually personal in nature like to a family member." |
| `properties.soleLoansQuestion.flare_proofDocuments.0.name` | "Personal Loan Documentation" | "Personal Loan" |
| `properties.soleLoansQuestion.flare_proofDocuments.1.name` | "Personal Loan" | "Personal Loan Documentation" |
| `properties.soleSupportArrearagesQuestion.flare_displayName` | "Are you behind on child or spousal support to a previous spouse or partner?" | "Do you have any outstanding support arrearages that are only yours?" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.0.name` | "Child or spousal support debt documentation" | "Child and/or Spousal Support" |
| `properties.soleSupportArrearagesQuestion.flare_proofDocuments.1.name` | "Child and/or Spousal Support" | "Child or spousal support debt documentation" |
| `properties.soleOtherDebtsQuestion.flare_displayName` | "Do you have any other outstanding debts to a person or entity from before the marriage or after separation?" | "Do you have any other outstanding debts that are only yours?" |

