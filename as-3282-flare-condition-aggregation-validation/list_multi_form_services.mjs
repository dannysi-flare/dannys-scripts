// Lists every production (ACTIVE) service-type whose docx_draft resourceSelectors resolve to
// 2+ distinct forms — i.e. every service that actually exercises aggregateFormSchemas' form
// bundling. Same catalog traversal as validate_aggregate_form_schemas.mjs, without the old-vs-new
// diff step. Read-only.
//
// Run from this directory: node list_multi_form_services.mjs

import { MongoClient, ObjectId } from 'mongodb';
import { writeFileSync } from 'fs';

const OUT_CSV = new URL('./outputs/multi-form-services.csv', import.meta.url);
const INCLUDE_INACTIVE = false;

async function main() {
  const client = new MongoClient(process.env.MONGODB_PRODUCTION_URI, { serverSelectionTimeoutMS: 15000 });
  await client.connect();
  const catalogDb = client.db('catalog');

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

  const multiForm = withFormKeys.filter((q) => q.uniqueFormKeys.length >= 2);
  const trivial = withFormKeys.filter((q) => q.uniqueFormKeys.length < 2);
  console.log(`  ${multiForm.length} services resolve to >=2 unique forms (multi-form); ${trivial.length} collapse to <2 unique forms`);

  multiForm.sort((a, b) => a.serviceTypeName.localeCompare(b.serviceTypeName));

  const rows = [['serviceTypeName', 'serviceCode', 'serviceTypeId', 'formCount', 'forms']];
  for (const q of multiForm) {
    const esc = (v) => `"${String(v).replace(/"/g, '""')}"`;
    rows.push([
      esc(q.serviceTypeName),
      esc(q.serviceCode),
      esc(q.serviceTypeId),
      esc(q.uniqueFormKeys.length),
      esc(q.uniqueFormKeys.join('; ')),
    ]);
  }
  const csv = rows.map((r) => r.join(',')).join('\n');
  writeFileSync(OUT_CSV, csv);
  console.log(`\nWrote ${multiForm.length} rows to ${OUT_CSV.pathname}`);

  await client.close();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
