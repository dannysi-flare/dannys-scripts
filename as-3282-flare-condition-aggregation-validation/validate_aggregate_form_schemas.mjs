// Read-only validation script for vinny PR #6897 (AS-3282).
//
// For every production service-type with >=2 docx_draft resourceSelectors, resolves the
// underlying forms and runs aggregateFormSchemas' OLD (current main) vs NEW (PR #6897) logic on
// the exact same input, then deep-diffs the two resulting schemas. Only reads from Mongo (catalog
// + data-collection prod DBs) — never writes.
//
// The NEW logic is ported inline from
// vinny:libs/data-collection-utils/src/lib/data-collection-utils.ts (branch
// data-collection/fix/flare-condition-atomic-aggregation, commit 73e84fb03), not imported —
// this script has no dependency on a vinny checkout.
//
// Two sort strategies were tested for the NEW logic's merge order:
//   - updatedAt (the PR's actual approach, SORT_FIELD=updatedAt, default)
//   - createdAt (an alternative explored via chat, SORT_FIELD=createdAt) — tested worse (9
//     differing service-types vs 5 for updatedAt), because long-lived "living" forms like
//     CA-ALL-FORMS are old by createdAt but kept current by edits; sorting by createdAt makes
//     them lose conflicts they should win. Kept here only as a documented dead end.
//
// Usage (from this directory):
//   npm install
//   node validate_aggregate_form_schemas.mjs                  # SORT_FIELD=updatedAt
//   SORT_FIELD=createdAt node validate_aggregate_form_schemas.mjs
//
// Requires MONGODB_PRODUCTION_URI in the environment and VPN access to the Atlas prod cluster
// (read-only creds).

import { MongoClient, ObjectId } from 'mongodb';
import { mergician } from 'mergician';
import { writeFileSync } from 'fs';

const SORT_FIELD = process.env.SORT_FIELD === 'createdAt' ? 'createdAt' : 'updatedAt';
const REPORT_PATH = new URL(`./outputs/as-3282-validation-report-${SORT_FIELD}.json`, import.meta.url);
const INCLUDE_INACTIVE = false; // set true to also scan INACTIVE service types

// ---------- old (pre-fix, current main) ----------
function aggregateFormSchemasOld(forms, propertiesSchema) {
  let schema = {};
  for (const form of forms) {
    if (!form.schema) continue;
    schema = mergician({ appendArrays: true, dedupArrays: true })(schema, form.schema);
  }
  schema.$defs = propertiesSchema.$defs;
  return schema;
}

// ---------- new (PR #6897 / AS-3282 fix) ----------
const ATOMIC_FLARE_KEYS = ['flare_condition', 'flare_ai', 'flare_document'];
function aggregateFormSchemasNew(forms, propertiesSchema) {
  let schema = {};
  const orderedForms = [...forms].sort(
    (a, b) => new Date(a[SORT_FIELD] ?? 0).getTime() - new Date(b[SORT_FIELD] ?? 0).getTime(),
  );
  for (const form of orderedForms) {
    if (!form.schema) continue;
    schema = mergician({
      appendArrays: true,
      dedupArrays: true,
      afterEach({ key, mergeVal, srcObj }) {
        if (!ATOMIC_FLARE_KEYS.includes(key)) return mergeVal;
        const srcVal = srcObj[key];
        return srcVal !== undefined && srcVal !== null ? srcVal : mergeVal;
      },
    })(schema, form.schema);
  }
  schema.$defs = propertiesSchema.$defs;
  return schema;
}

function deepDiff(a, b, path = '') {
  if (a === b) return [];
  const aIsObj = a && typeof a === 'object';
  const bIsObj = b && typeof b === 'object';
  if (!aIsObj || !bIsObj) return [{ path: path || '(root)', old: a, new: b }];
  const aArr = Array.isArray(a);
  const bArr = Array.isArray(b);
  if (aArr !== bArr) return [{ path: path || '(root)', old: a, new: b }];
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  const diffs = [];
  for (const key of keys) {
    const p = path ? `${path}.${key}` : key;
    const av = a[key];
    const bv = b[key];
    if (JSON.stringify(av) !== JSON.stringify(bv)) {
      diffs.push(...deepDiff(av, bv, p));
    }
  }
  return diffs;
}

async function main() {
  console.log(`Sort field under test: ${SORT_FIELD}`);
  const client = new MongoClient(process.env.MONGODB_PRODUCTION_URI, { serverSelectionTimeoutMS: 15000 });
  await client.connect();
  const catalogDb = client.db('catalog');
  const dcDb = client.db('data-collection');

  console.log('Fetching latest-version service types from catalog.servicescatalog...');
  const statusMatch = INCLUDE_INACTIVE ? {} : { 'metadata.status': 'ACTIVE' };
  const serviceTypes = await catalogDb
    .collection('servicescatalog')
    .aggregate([
      { $sort: { versionId: 1 } },
      { $group: { _id: '$serviceTypeId', doc: { $last: '$$ROOT' } } },
      { $replaceRoot: { newRoot: '$doc' } },
      { $match: statusMatch },
    ])
    .toArray();
  console.log(`  ${serviceTypes.length} latest-version service types (status: ${INCLUDE_INACTIVE ? 'any' : 'ACTIVE'})`);

  const qualifying = [];
  for (const st of serviceTypes) {
    const docxResources = (st.serviceResources || []).filter((r) => (r.resourceSelector || []).includes('docx_draft'));
    if (docxResources.length >= 2) {
      qualifying.push({
        serviceTypeId: st.serviceTypeId,
        serviceTypeName: st.serviceTypeName,
        serviceCode: st.serviceCode,
        docxResources,
      });
    }
  }
  console.log(`  ${qualifying.length} service types with >=2 docx_draft resourceSelectors`);

  // resourceKey is stored as a string on serviceResources, but draftTypeId is a raw ObjectId on
  // draftscatalog docs — cast to match, then key the lookup map back by hex string.
  const allDraftTypeIds = [...new Set(qualifying.flatMap((q) => q.docxResources.map((r) => r.resourceKey)))];
  console.log(`Resolving ${allDraftTypeIds.length} distinct draftTypeIds -> formKey via catalog.draftscatalog...`);
  const draftDocs = await catalogDb
    .collection('draftscatalog')
    .aggregate([
      { $match: { draftTypeId: { $in: allDraftTypeIds.map((id) => new ObjectId(id)) } } },
      { $sort: { versionId: 1 } },
      { $group: { _id: '$draftTypeId', doc: { $last: '$$ROOT' } } },
      { $replaceRoot: { newRoot: '$doc' } },
    ])
    .toArray();
  const draftTypeIdToFormKey = new Map(draftDocs.map((d) => [d.draftTypeId.toString(), d.formKey]));
  console.log(`  resolved ${draftTypeIdToFormKey.size}/${allDraftTypeIds.length}`);

  const withFormKeys = qualifying.map((q) => {
    const resolvedKeys = q.docxResources.map((r) => draftTypeIdToFormKey.get(r.resourceKey)).filter(Boolean);
    const uniqueFormKeys = [...new Set(resolvedKeys)];
    const unresolved = q.docxResources.filter((r) => !draftTypeIdToFormKey.has(r.resourceKey)).map((r) => r.resourceKey);
    return { ...q, uniqueFormKeys, unresolved };
  });

  const meaningful = withFormKeys.filter((q) => q.uniqueFormKeys.length >= 2);
  const trivial = withFormKeys.filter((q) => q.uniqueFormKeys.length < 2);
  console.log(`  ${meaningful.length} resolve to >=2 unique forms (mergeable); ${trivial.length} collapse to <2 (skipped, no possible diff)`);
  const danglingCount = withFormKeys.filter((q) => q.unresolved.length > 0).length;
  if (danglingCount) console.log(`  NOTE: ${danglingCount} service types have resourceKeys that didn't resolve in draftscatalog (dangling refs)`);

  const allFormKeys = [...new Set(meaningful.flatMap((q) => q.uniqueFormKeys))];
  console.log(`Fetching ${allFormKeys.length} distinct forms from data-collection.forms...`);
  const formDocs = await dcDb
    .collection('forms')
    .find({ key: { $in: allFormKeys } })
    .toArray();
  const formsByKey = new Map(formDocs.map((f) => [f.key, f]));
  console.log(`  fetched ${formsByKey.size}/${allFormKeys.length}`);

  const dummyPropertiesSchema = { $defs: {} };
  const results = [];
  for (const q of meaningful) {
    const missingForms = q.uniqueFormKeys.filter((k) => !formsByKey.has(k));
    const forms = q.uniqueFormKeys
      .map((k) => formsByKey.get(k))
      .filter(Boolean)
      .map((f) => ({ schema: JSON.parse(f.dataSchema), updatedAt: f.updatedAt, createdAt: f.createdAt, __formKey: f.key }));

    if (forms.length < 2) {
      results.push({ ...q, skipped: true, reason: 'fewer than 2 forms resolved in data-collection.forms', missingForms });
      continue;
    }

    let oldSchema, newSchema, error;
    try {
      oldSchema = aggregateFormSchemasOld(forms, dummyPropertiesSchema);
      newSchema = aggregateFormSchemasNew(forms, dummyPropertiesSchema);
    } catch (e) {
      error = e.message;
    }
    const diffs = error ? [] : deepDiff(oldSchema, newSchema);
    results.push({ ...q, missingForms, error, differs: diffs.length > 0, diffs });
  }

  const differing = results.filter((r) => r.differs);
  const errored = results.filter((r) => r.error);
  const identical = results.filter((r) => !r.differs && !r.error && !r.skipped);
  const skipped = results.filter((r) => r.skipped);

  console.log('\n=== SUMMARY ===');
  console.log(`Compared (>=2 unique forms):     ${results.length}`);
  console.log(`  Identical (no behavior change): ${identical.length}`);
  console.log(`  DIFFER (review!):               ${differing.length}`);
  console.log(`  Errored:                        ${errored.length}`);
  console.log(`  Skipped (missing form docs):    ${skipped.length}`);
  console.log(`Trivial (only 1 unique form; PR can't change output): ${trivial.length}`);

  if (differing.length) {
    console.log('\n=== DIFFERING SERVICE TYPES ===');
    for (const r of differing) {
      console.log(`\n- ${r.serviceTypeName} (${r.serviceCode}) [serviceTypeId=${r.serviceTypeId}]`);
      console.log(`  forms: ${r.uniqueFormKeys.join(', ')}`);
      for (const d of r.diffs.slice(0, 15)) {
        console.log(`    ${d.path}`);
        console.log(`      old: ${JSON.stringify(d.old)}`);
        console.log(`      new: ${JSON.stringify(d.new)}`);
      }
      if (r.diffs.length > 15) console.log(`    ...and ${r.diffs.length - 15} more diffs`);
    }
  }
  if (errored.length) {
    console.log('\n=== ERRORED ===');
    for (const r of errored) console.log(`- ${r.serviceTypeName} (${r.serviceTypeId}): ${r.error}`);
  }
  if (skipped.length) {
    console.log('\n=== SKIPPED (missing form docs) ===');
    for (const r of skipped) console.log(`- ${r.serviceTypeName} (${r.serviceTypeId}): missing ${r.missingForms.join(', ')}`);
  }

  writeFileSync(REPORT_PATH, JSON.stringify({ sortField: SORT_FIELD, results, trivial }, null, 2));
  console.log(`\nFull report written to ${REPORT_PATH.pathname}`);

  await client.close();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
