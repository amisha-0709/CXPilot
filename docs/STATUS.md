# What works, what breaks, what is only a demo

Checked on 1 January 2027 by cloning the repository into an empty folder, installing it, using an empty database and trying each feature. "Works" means it was run that day, not only that tests exist.

## Works

| Feature | What was seen |
|---|---|
| Install, database tables, tests | All tests pass |
| CSV import | 14-row test file: 12 added, 2 rejected with reasons. Importing it again added nothing. A wrong file gets a clear error |
| Complaint topics | 20 topics tagged on the sample data. On held-out data the accuracy score (F1) is 0.67 out of 1, so some tags are wrong |
| Rising-complaint alerts | Found the planted charging fault: 5.9% of reviews before, 24.2% after |
| Launch Pulse | Found the planted connection fault on a new product |
| Evidence search | Returns matching reviews |
| Approve or reject, action tracker | A decision can be made once. Invalid status changes are refused. Every change is logged |
| Overdue list for reminders | Returned the overdue action |
| Web app | All 7 pages open without errors |
| Online demo | Was asleep. Came back about 90 seconds after pressing the wake-up button |

## Breaks or needs care

| Problem | Effect | State |
|---|---|---|
| A new setup opened on "404: workspace demo not found" | The first thing a new person saw was an error | **Fixed** |
| No AI key made a private copy call itself the "public demo" and block Judge.me | Judge.me could not be used without an AI key | **Fixed** |
| No settings example, no simple database step, old setup notes | A new person could not follow the README | **Fixed** |
| The AI sometimes returns a summary with no findings | The investigation ends with no suggested fix. It happened in 2 of 5 answered runs, using OpenRouter | **Open** |
| AI credit runs out | The user sees a raw "402" error message | **Open** |
| The online demo sleeps when nobody visits | A prospect may land on a "wake up" page | **Open**, a limit of the free host. Open the link before sharing it |
| No user accounts | One shared API key at most. Not ready to hold several brands' data online | **Open** |
| A rejected or waiting fix could be reopened and worked on without approval | A fix could be started and closed though nobody approved it | **Fixed** |
| Some short English reviews were ignored | "Does not fit my phone." now counts as a complaint: 98% of short English complaints are recognised, before 84% (`docs/data_sources.md`). Only for reviews imported from now on: the demo's database still has the old labels | **Fixed**, demo data open |
| Very short reviews without a clear English word are ignored | "Junk", "Poor quality" | **Open** |
| Reviews in Hindi, or Hindi mixed with English, are not analysed unless translation is switched on | Of 100 invented complaints, 7 are found without it. With `TRANSLATE_HINDI=true` 81 are, or 75 in chat spelling; of the same ones in English, 90 (`docs/topics_and_alerts.md`). Not tried on real Hinglish reviews. It needs 2.2 GB more memory, so the public demo runs without it. Other languages are stored but ignored | **Setting, off by default** |
| After a CSV import, the web page did not say how many reviews were stored but not analysed because of their language | A brand with many Hindi reviews could think all is well. Both imports now show a warning with the number | **Fixed** |
| Small products get no alerts | An alert needs about 60 recent reviews and 120 from the year before | By design |

## Only a demo, or not proven

| Item | Why |
|---|---|
| The "demo" workspace | Real Amazon reviews, but from research data that ends in 2023. It cannot be used commercially |
| The "mock" workspace | Invented reviews with planted faults. Finding them shows the method works, not that it works on a real brand |
| AI investigations on the public site | Turned off to avoid cost. Visitors see saved examples |
| Changes made on the public site | Cleared whenever it restarts |
| Judge.me import | Tested against an imitation of their service. Never run on a real store |
| n8n reminders and weekly digest | Ran in n8n in December 2026. Not run again in this check |
| Make workflow | Written, never run in Make |
| One-container Docker version | Needs a private copy of the demo database. Not run in this check |

## Before a real brand uses it

1. Make the AI ask again when it returns no findings.
2. Run a Judge.me or CSV import with one real brand, and check the tags by hand.
3. Move the public demo to invented reviews. Its database snapshot is a public download that contains the Amazon review text, which the project's own research notes say should not be redistributed.
4. Add user accounts before hosting more than one brand.

## Optional action brief

The [offline brief](action_brief.md) compares one manually labelled complaint across two periods. The sample uses a fixed text match on invented reviews. No customer data, payment processing, hosted reports or live AI are involved in that example. The service is unvalidated with paying brands.
