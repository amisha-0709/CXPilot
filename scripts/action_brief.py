"""Build an offline, one-product decision sheet. See docs/action_brief.md."""
import argparse
import csv
from datetime import date
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_rows(path, sample):
    seen = set()
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = ["id", "product", "date"] + (["review"] if sample else ["complaint", "excerpt"])
        if any((reader.fieldnames or []).count(k) != 1 for k in fields):
            raise ValueError("Check CSV headers. Required once each: " + ", ".join(fields))
        for row in reader:
            if None in row or any(row[k] is None for k in fields):
                raise ValueError(f"Check column count on line {reader.line_num}")
            uid, product, day = (row[k].strip() for k in fields[:3])
            if not uid or uid in seen or not product or (rows and product != rows[0][1]):
                raise ValueError("Use unique, nonempty IDs and a single product")
            seen.add(uid)
            if sample:
                # The invented data has four fixed charging complaints and no positive matches.
                hit = "charg" in row["review"].lower()
                excerpt = row["review"] if hit else ""
            else:
                label, excerpt = row["complaint"].strip(), row["excerpt"].strip()
                if label not in ("0", "1") or (label == "0" and excerpt):
                    raise ValueError(f"Check label or excerpt on line {reader.line_num}")
                hit = label == "1"
            try:
                when = date.fromisoformat(day)
            except ValueError:
                raise ValueError(f"Check date on line {reader.line_num}") from None
            rows.append((when, product, hit, excerpt))
    return sorted(rows)


def render(rows, split, issue, owner, check, metric, sample):
    earlier = [r for r in rows if r[0] < split]
    recent = [r for r in rows if r[0] >= split]
    if not earlier or not recent:
        raise ValueError("Both periods need reviews")
    cards = []
    for period, group in (("Earlier", earlier), ("Recent", recent)):
        count = sum(r[2] for r in group)
        cards.append(f"""<article>{period} · {group[0][0]} to {group[-1][0]}
<strong>{100 * count / len(group):.1f}%</strong>{count} of {len(group)} reviews</article>""")
    quotes = []
    for day, _, hit, excerpt in reversed(recent):
        if hit and excerpt:
            quotes.append(f'<blockquote>“{escape(excerpt)}”<small>{day}</small></blockquote>')
        if len(quotes) == 2:
            break
    if not quotes:
        if any(r[2] for r in recent):
            raise ValueError("Include at least one approved, redacted recent excerpt")
        quotes.append("<p>No matching recent reviews in this export.</p>")
    badge = "Sample · Invented reviews" if sample else "Private · For review"
    method = ("Sample tags match “charg” in the invented review text only." if sample
              else "A person labelled each review for this complaint.")
    link = '<a href="https://amisha-0709.github.io/CXPilot/#contact">Request a free report →</a>' if sample else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CXPilot · {badge} · {escape(issue)}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f3f6f4;color:#0b1714;font:16px/1.55 "Host Grotesk",system-ui;overflow-wrap:anywhere}}
header{{background:#07110e;color:#edf5f1}} section,main{{max-width:900px;margin:auto;padding:32px 24px}}
nav,footer{{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;color:#3df0b4}}
h1,h2,strong{{font-weight:400;line-height:1.08;letter-spacing:-.03em}} h1,strong{{font-size:clamp(40px,6vw,56px)}}
h1{{margin:8px 0 24px}} h2{{font-size:30px;margin:0 0 16px}} p{{max-width:68ch;margin:12px 0}}
div{{display:grid;grid-template-columns:1fr 1fr;gap:16px}} article,aside{{background:#0e1d18;border:1px solid #1e332c;padding:16px;border-radius:12px;font-variant-numeric:tabular-nums}}
strong{{display:block;margin:8px 0;color:#ff7a59}} small,article{{font-size:14px;color:#bccdc6}}
blockquote{{margin:0;border-left:2px solid #b8391a;padding-left:16px}} blockquote small{{display:block;color:#4b5c55;margin-top:8px}}
aside{{margin:24px 0;color:#edf5f1;padding:24px}} b{{color:#3df0b4;font-weight:500}} footer,a{{color:#0a7355}} a:focus-visible{{outline:2px solid;outline-offset:3px}}
@media screen and (max-width:640px){{div{{grid-template-columns:1fr}} section,main{{padding:24px 16px}}}}
@media print{{*{{background:white!important;color:black!important}} body{{font-size:11pt}} section,main{{padding:12px}} h1,strong{{font-size:32px}} aside,article,blockquote{{break-inside:avoid}} a{{display:none}}}}
</style></head>
<body><header><section><nav>CXPilot / Action brief <span>{badge}</span></nav>
<p>{escape(rows[0][1])}</p><h1>{escape(issue)}</h1><div>{''.join(cards)}</div>
<p><small>Share of supplied reviews mentioning this complaint, counted once per review. Dates show the first and last reviews in each group. {method} These shares cannot establish a defect rate or cause.</small></p>
</section></header>
<main><h2>Recent evidence</h2><div>{''.join(quotes)}</div>
<aside><h2>Proposed check</h2><p>{escape(check)}</p>
<p><b>Suggested owner</b> · {escape(owner)}</p><p><b>Follow-up</b> · {escape(metric)}</p></aside>
<footer>Awaiting team approval {link}</footer></main></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sample", action="store_true")
    source.add_argument("--csv", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", type=date.fromisoformat, help="First recent date (YYYY-MM-DD)")
    for name in ("issue", "owner", "check", "metric"):
        parser.add_argument("--" + name, type=str.strip)
    args = parser.parse_args()
    if args.sample:
        path = ROOT / "datasets/samples/synthetic_reviews.csv"
        details = (date(2025, 3, 1), "Charging complaints", "Hardware quality lead",
                   "Test returned cases with a known working cable. Record whether each earbud starts charging after reseating. Check the contacts before recommending a change.",
                   "After the next shipment, count charging complaints in the next 100 reviews and compare the share with the recent period.")
    else:
        path = args.csv
        details = (args.split, args.issue, args.owner, args.check, args.metric)
        if not all(details):
            parser.error("Provide --split, --issue, --owner, --check and --metric")
        if args.out.resolve().is_relative_to(ROOT):
            parser.error("Save private briefs outside this repository")
    try:
        html = render(read_rows(path, args.sample), *details, args.sample)
        with args.out.open("x", encoding="utf-8", newline="") as output:
            output.write(html)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
