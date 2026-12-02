#!/usr/bin/env python3
"""Generate HTML type-block sections (before/after tables) for a migration case,
from its raw source datapoints + migration_log_*.jsonl + needs_attorney_review_*.jsonl.
Prints one <section>...</section> per case to stdout."""
import json
import sys
from collections import OrderedDict

DATE_FIELDS = ("dateAcquired", "dateIncurred")


def load_jsonl(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def esc(s):
    if s is None:
        return "&mdash;"
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def gen_case(title, subtitle, meta_bits, source_path, log_path, review_path, user_id):
    source = json.load(open(source_path))
    log = load_jsonl(log_path)
    reviews = load_jsonl(review_path) if review_path else []
    review_by_type = {}
    for r in reviews:
        review_by_type.setdefault(r["type"], []).append(r)

    created = [r for r in log if r.get("action") == "created"]
    skipped_no_data = [r["type"] for r in log if r.get("action") == "skipped" and r.get("reason") == "no_source_data"]

    total_items = sum(r["nItems"] for r in created)
    total_flagged = sum(r["nFlagged"] for r in created)

    out = []
    out.append(f'  <section>')
    out.append(f'    <div class="eyebrow">{subtitle}</div>')
    out.append(f'    <h2>{title}</h2>')
    meta = " &middot; ".join(meta_bits)
    out.append(f'    <div class="section-note">{meta}</div>')
    out.append(f'    <div class="section-note">{len(created)} types with data &middot; {total_items} items migrated &middot; {total_flagged} flagged &middot; {len(skipped_no_data)} types skipped (no data)</div>')

    for rec in sorted(created, key=lambda r: r["type"]):
        base = rec["type"]
        # find the original joint/sole source keys by matching descriptions back to source
        out.append(f'    <div class="type-block">')
        out.append(f'      <div class="type-head"><span class="name">{esc(base)}</span><span class="count">{rec["nItems"]} item(s){" &middot; " + str(rec["nFlagged"]) + " flagged" if rec["nFlagged"] else ""}</span></div>')
        out.append(f'      <div class="tbl-wrap"><table>')
        out.append(f'        <thead><tr><th>Description</th><th>Old date field</th><th></th><th>acquisitionPeriod</th><th>Status</th></tr></thead>')
        out.append(f'        <tbody>')
        flagged_descs = {r["item"].get("description") for r in review_by_type.get(base, [])}
        for it in rec["newValue"]:
            desc = it.get("description")
            period = it.get("acquisitionPeriod") or it.get("incurredPeriod")
            is_flagged = desc in flagged_descs and not period
            period_html = (
                f'<span class="period-chip">{esc(period[0])}</span>' if period
                else '<span class="period-chip empty">[ ] empty</span>'
            )
            status = '<span class="pill flagged">flagged</span>' if is_flagged else '<span class="pill ok">migrated</span>'
            # try to recover the date that was dropped, from source, by matching description
            old_date = None
            for src_key in (f"joint{base[0].upper()}{base[1:]}", f"sole{base[0].upper()}{base[1:]}"):
                src_val = source.get(src_key, {}).get("value") if isinstance(source.get(src_key), dict) else None
                if isinstance(src_val, list):
                    for src_item in src_val:
                        if isinstance(src_item, dict) and src_item.get("description") == desc:
                            for df in DATE_FIELDS:
                                if df in src_item:
                                    old_date = src_item[df]
            out.append(f'          <tr><td>{esc(desc)}</td><td class="num">{esc(old_date)}</td><td class="arrow">&rarr;</td><td>{period_html}</td><td>{status}</td></tr>')
        out.append(f'        </tbody>')
        out.append(f'      </table></div>')
        out.append(f'    </div>')

    if skipped_no_data:
        out.append(f'    <div class="skip-list">')
        out.append(f'      <div class="section-note" style="margin-top:0;">{len(skipped_no_data)} type(s) skipped &mdash; no data for this user.</div>')
        out.append(f'      <div class="chips">')
        for t in sorted(skipped_no_data):
            out.append(f'        <span class="chip">{esc(t)}</span>')
        out.append(f'      </div>')
        out.append(f'    </div>')

    out.append(f'  </section>')
    return "\n".join(out)


if __name__ == "__main__":
    cfg = json.load(open(sys.argv[1]))
    print(gen_case(**cfg))
