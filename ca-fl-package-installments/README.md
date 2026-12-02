# CA & FL package installments

Gives the California and Florida Core Divorce packages their `installments[]`, the way the
eight Texas packages were done in September. Two phases:

1. **Create one INSTALLMENT service type per tranche.** `installmentKey` on an installment is
   the id of one of these, so they have to exist first. Each carries its tranche amount as its
   own price, the `INSTALLMENT` property, and an `[INSTALLMENT DO NOT SELL]` name.
2. **PATCH the package** with `installments[]` and the `PACKAGE` property.

Everything goes over the catalog REST API. A direct Mongo write skips the Salesforce sync and
leaves the pricebook silently divergent.

```bash
export VINNY_API_KEY=...                       # vinny prod key
./ca_fl_package_installments.py --env production                    # dry run (default)
./ca_fl_package_installments.py --env production --apply --only 01-01-96-1X
```

Flags: `--only <codes>`, `--phase skus|patch|both`, `--allow-unresolved`.

## Sources

| What | Where |
|---|---|
| amounts + per-payment copy | *FL & CA Pricing Pages — Core Divorce Package.docx*, Danielle Eddleston, 2026-10-15 |
| triggers | *Divorce Package V1 - CA & FL - Stages, Steps, Triggers (v5)*, Omri Aloni, 2026-10-12 |
| scope + price decision | Danny, 2026-10-16: all 16, the pricing doc's figures win |

Amounts are the same in both states: **3900 / 3600 / 2900** with mediation (or California's
settlement conference), **3900 / 3600 / 1400** without.

## Prices move, unavoidably

`pricing.price` is derived as the sum of the amounts, so writing installments restates every
package total: 10,500 → 10,400 with mediation, 8,600 → 8,900 without, and CA 4X 7,500 → 8,900.

## Triggers

Written only where they resolve against that package's **own** milestone list and its **own**
step names. A trigger naming a step that does not exist never fires and nothing errors, so
anything unresolved is reported and left off, and the package is skipped unless
`--allow-unresolved` is passed.

⚠️ An installment with no triggers is **charged at sale**. A package that still has an
unresolved trigger must stay `INACTIVE`.

Omri's doc tabulates only the with-mediation initiate route plus one response row, because TX
sells the without-mediation families as *two* installments. The CA/FL pricing page sells all
four routes as three, so the third payment needs a trigger the doc does not give. Those follow
the TX wiring for the equivalent package — response packages open installment 2 on
`Filed/Served`, installment 3 opens on `Default`, plus mediation prep where the route has it.

Two step names differ from the doc and the script reports the substitution when it makes one:

| Doc says | CA catalog has |
|---|---|
| `Serving completed` | `Service of Petition Complete` |
| `Filing documents` (FL answer) | `Filing and serving` |

## Run on 2026-10-16

Applied to 8 of 16; 24 INSTALLMENT SKUs created. See `write_log_production_*.jsonl`.

Done: CA 1X 2X 3X 4X 5X 6X · FL 1X 5X. Every trigger resolved.

Not done, and why:

| Package | Blocked on |
|---|---|
| CA 7X, 8X | response without settlement conference has no `Mediation prep`; nothing defined opens payment 3 |
| FL 2X, 3X, 4X | milestone list unfinished — no `Default` (2X also has no `Mediation prep`) |
| FL 6X, 7X, 8X | milestone list unfinished — no `Mediation prep`; first milestone is named `Drafting`, not `Response` |

Re-run with `--only` once those clear. ⚠️ Until 2026-10-19 the claim that re-running was
safe was **false** — see *The lookup that never worked* below.

## Run on 2026-10-18

Jeremy finished the FL milestone lists overnight (SLAs from Vanessa, milestones copied over),
so the four FL packages that were waiting on him now resolve. Applied to **FL 2X, 3X, 4X, 6X**;
12 more INSTALLMENT SKUs created. Read back and verified: 3 installments each, sum == price,
every trigger resolves, all 12 SKUs synced to the Florida pricebook at their tranche amount.

**12 of 16 done.** The remaining four are all the same open question, and it is not Jeremy's:

| Package | Blocked on |
|---|---|
| CA 7X, 8X · FL 7X, 8X | response **without** mediation / settlement conference. Confirmed by Jeremy as deliberate ("no mediation prep on the no without settlement conf"), so there is no milestone to trigger on and nothing defined opens payment 3. Needs a product answer from Omri. |

TX dodges this by selling its without-mediation families as two installments. If CA/FL must sell
these four as three, Omri has to name the event that opens the third payment.

## Reverting

Catalog writes are copy-on-write, so a PATCH is undone by publishing a further version without
`installments`. The INSTALLMENT service types created here cannot be deleted — deactivate them
(`metadata.status: INACTIVE`) instead. The write log records every request and the resulting
`(serviceTypeId, versionId)`.

## Salesforce verification, 2026-10-18

All 24 INSTALLMENT SKUs synced. Each has `IsActive: true`, an inactive Standard
PricebookEntry and an active state entry (California / Florida) at its tranche amount —
byte-for-byte the shape the TX `03-01-96-*I*` SKUs have.

All 8 packages re-read on their current versions. The installments survived the edits
others have made since (CA 1X is now v26, FL 1X v26), prices still 10,400 / 8,900, and
**every trigger still resolves** against the current `serviceMilestonesList` — no step
rename has killed one.

### The packages have no live pricebook entries, and that is correct

CA 2X/3X/4X/6X have no `PricebookEntry` at all, and CA 1X still carries a stale 10,500.
This is not a lost sync. `syncPricebookEntries`
(`libs/salesforce-client/src/catalog-sync.service.ts:162`) short-circuits on an INACTIVE
service:

```ts
if (!isActive) {
  await this.deactivateAllPricebookEntries(serviceTypeId, productId);
  return;          // never reprices, never creates
}
```

All 8 packages are INACTIVE, so every sync since has deactivated and returned. CA 5X was
ACTIVE at patch time, so its entry was written correctly at 10,400 and then deactivated
when it was flipped back.

⚠️ The pricebook self-heals on activation — flipping a package to ACTIVE fires a sync that
creates/updates its entries from the then-current catalog price. Nothing needs backfilling.

## Run on 2026-10-19 — all 16 done

CA 7X/8X and FL 7X/8X applied as **two** installments, `[3900, 3600] = 7,500`.

Danny, 2026-10-19, after checking the TX parallel: TX 03-01-96-7X/8X (*Answer Divorce
Package without Mediation*) sell as two installments and have no third payment at all.
Across all eight TX packages a third payment exists only on the four with-mediation
families, and `Mediation prep → Preparing your proposal` is the only thing that opens it
on an answer route — exactly the milestone this route does not have, by design.

CA 7X/8X and FL 7X/8X have no `Mediation prep` and no `Default` either (a respondent does
not default), so both TX triggers are structurally absent, not merely unconfigured.

⚠️ These four now price at **7,500**, not the pricing page's 8,900 — the price is the
derived sum, and the decision was to drop the tranche rather than fold it into payment 2.
Payment 3's bullets are dropped with it. **Danielle's pricing page needs updating to match.**

`amounts_for()` holds the rule; `test_amounts.py` pins every amount and total.

### Final state — 16 of 16

| | installments | price |
|---|---|---|
| CA 1X 2X 5X 6X · FL 1X 2X 5X 6X | 3 | 10,400 |
| CA 3X 4X · FL 3X 4X | 3 | 8,900 |
| CA 7X 8X · FL 7X 8X | 2 | 7,500 |

All 16 read back clean: sum == price, every `installmentKey` set, every trigger resolves
against the package's own milestone list, no installment past the first charges at sale.
44 INSTALLMENT SKUs created in total, all synced to their state pricebook.


## Staging, 2026-10-19

Staging had none of these packages — only the TX family, and even those carry no
installments there. So this was a build, not a re-run. `mirror_to_staging.py` clones the
16 packages from prod; `ca_fl_package_installments.py --env staging` then does the rest.

```bash
export VINNY_API_KEY=...            # prod, read
export VINNY_STAGING_API_KEY=...    # staging, write
./mirror_to_staging.py --apply
VINNY_API_KEY=$VINNY_STAGING_API_KEY ./ca_fl_package_installments.py --env staging --apply
```

All 16 verified in staging: sum == price, every trigger resolves, no installment past the
first charges at sale.

Three things differ per environment and are now handled:

| | production | staging |
|---|---|---|
| Divorce `practiceAreaId` | `62ce82bdd8fc9000089d3bdc` | `62ab2e61c4d5754ca883c983` |
| package service type ids | hard-coded in `PACKAGES` | resolved by name |
| milestones | all 14 present | 4 had to be created |

The 4 created in staging — `Response`, `Answer & Temp order drafting`,
`Status Conference Prep`, `Case Management Conference Prep` — carry no `defaultSteps`,
matching prod. The validator rejects an empty array, so the field is omitted entirely.
Harmless: service-level steps always win and these packages set them.

## The lookup that never worked

`Catalog.find_by_code` searched `?searchTerm=<serviceCode>`. The catalog matches
`searchTerm` against **`serviceTypeName` and `content.description.legalDescription` only,
never `serviceCode`** (`apps/catalog-ms/src/services/dal/service-catalog.dal.ts`,
`buildTextSearchCondition`). So it always returned `None`, which silently turned every
"skip if it already exists" guard into "create a duplicate".

It never bit production only because no package was ever processed twice there. In staging
it ran twice and cloned all 16 packages again. Those duplicates cannot be deleted — there
is no DELETE route on `catalog/services` — so `mark_staging_dupes.py` renamed them
`[DUPLICATE DO NOT USE] …`; they were already INACTIVE.

`find_by_code(code, name_hint)` now searches the **name** and matches `serviceCode` plus an
exact `serviceTypeName`, so a duplicate carrying the same code is not mistaken for the real
one. `installment_label()` returns the SKU's exact stored name, prefix included, and is the
single source for both creating and finding a SKU. Verified: a re-run of either environment
now reports 44 existing SKUs and creates nothing.

## Run on 2026-10-21 — the two-installment decision is reversed

Omri, in #divorce-package: *"Landed on keeping 3 installments for the response without
mediation scopes."* So the 2026-10-19 call to drop the third tranche is undone. CA 7X/8X
and FL 7X/8X go back to **three** installments and **8,900** — which is what Danielle's
pricing page said all along, so that page no longer needs changing.

New trigger logic, both states:

| Route | Payment 3 opens on | Was |
|---|---|---|
| Initiate without mediation (CA/FL 3X, 4X) | `Default` **or** `Final Decree` | `Default` only |
| Respond without mediation (CA/FL 7X, 8X) | `Final Decree` | no payment 3 |

`Final Decree` was already on all eight packages, so no milestone had to be created.

Two things Omri did not specify, decided here and worth revisiting if he disagrees —
each is a one-line change in `FINAL_DECREE`:

- **Which step.** The *first* on the milestone: CA `Draft Judgment`, FL `Drafting final
  judgment`. Every other phase-3 trigger fires as its phase opens (`Mediation prep →
  Preparing your proposal`); the last step would bill after the judgment is filed.
- **`nscDelayDays` = 1**, matching the `Default` trigger it sits beside. He asked to
  "adjust the NSC" but gave no number.

A response package carries no `Default` milestone, so the "Default judgment hearing —
representation, if required" bullet is now dropped from their payment-3 copy, the same
way the service-of-process bullet already was.

### Applied

4 SKUs created — `01-01-96-7I3`, `-8I3`, `04-01-96-7I3`, `-8I3`, $1,400 each. All 8
packages patched and read back clean: 3 installments, sum == price, every trigger
resolves against the package's own milestone list, nothing past the first charges at
sale. Salesforce verified: the 4 new SKUs each have an active state pricebook entry at
1,400, and the 4 repriced packages now read 8,900 on theirs.

⚠️ Unlike every earlier run, these packages were **ACTIVE and selling** at the time, so
this was a live price change (7,500 → 8,900) rather than a change to a dormant package.

### Rewriting a live installments array

A `PATCH` replaces `installments[]` wholesale, so re-running the script over a package
someone has since edited in the clerk reverts their edit silently. Before applying to
CA/FL 3X/4X — which already had installments — the generated array was diffed against
the live one field by field. The only difference was the appended trigger. Do that diff
every time; the dry run shows what resolves, not what is about to be overwritten.

## The package trigger dump

`package_triggers_csv.py` reads every live Divorce PACKAGE in an environment and reports
what opens each installment, resolving milestone ids to names and flagging any trigger
whose milestone or step is not on that package.

```bash
./package_triggers_csv.py --out ~/Downloads/triggers.csv            # row per installment
./package_triggers_csv.py --pivot 2,3 --out ~/Downloads/p23.csv     # row per package
```

It covers TX as well as CA/FL, which is how the TX precedent for each route was settled.
One pre-existing wrinkle it surfaced: TX answer packages fire installment 2 on
`Filed/Served`, but `03-01-96-2X/6X` use the step `Filing documents` while `7X/8X` use
`Service complete`. Both steps exist on their packages, so nothing is broken.
