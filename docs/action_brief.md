# One product, one complaint

The free report helps the team choose a complaint. For the optional paid follow-up, agree on the scope, fee and dates in writing before starting. Confirm who can authorise the export and who will receive the brief. Agree when to delete it. Ask for approval before handling any real data.

Preview the invented example from the repository root with Python 3.12. Choose a new filename each time.

```sh
python scripts/action_brief.py --sample --out example.html
```

For a private brief, keep the export and output outside the checkout, off the public demo and away from shared folders. Use only a permitted, de-identified export. Pick the comparison dates and one precise complaint definition before counting. Include all eligible reviews from both periods, even positive ones. Keep a local lookup from anonymous IDs to the original rows for checking.

In a UTF-8 CSV, use one row per review, one product, unique anonymous IDs, ISO dates and a human label of 1 for the complaint or 0 otherwise. Put only approved, redacted quotes in the excerpt column, leaving it blank elsewhere. The latest two dated excerpts from the recent period appear in the brief. At least one is required if there are recent matches. This tool cannot check redaction or verify labels.

```csv
id,product,date,complaint,excerpt
1,Sample Buds,2025-01-01,0,
2,Sample Buds,2025-02-01,1,Left earbud slips out.
```

```sh
python scripts/action_brief.py --csv ../coded.csv --split 2025-02-01 --issue "Loose fit" --owner "Product lead" --check "Try each tip size during a walk." --metric "Check the share mentioning loose fit in the next 100 reviews." --out ../brief.html
```

The split day belongs to the recent period. Check counts, dates, quotes and wording against the export before delivery. Small samples and changes in who reviews can distort comparisons. This is a descriptive comparison, independent of the app's statistical alert. Open locally and print to PDF with browser headers and footers off. Agree on the owner and next measurement with the team before acting.
