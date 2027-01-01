# Investigation workflow (LangGraph)

Turns a question such as *"Why are laptop customers unhappy with the battery?"* into an evidence-backed
answer and, when warranted, a proposed action that a person must approve.

```
start → plan → retrieve ─┬─(no relevant evidence)→ insufficient ─────────────┐
                         └→ analyze → verify ─┬─(no action)──────────────────┤
                                              └→ propose → approval ⏸ → apply → finalize
```

| Node | Kind | What it does |
|---|---|---|
| start | SQL | Creates the `investigations` row (idempotent) |
| plan | **LLM** (LangChain structured output) | Turns the question into 1–3 search phrases, a segment, products, dates and a rating focus. Unknown product ids and segments are discarded; explicit user filters override the planner. |
| retrieve | Python + SQL | Computes **deterministic scope statistics** (review count, products, date range, rating distribution, share of 1–3★ reviews). When the scope has a `baseline_from` date (alerts set it), computes the same statistics for the baseline window and the change between the two. Runs hybrid search + rerank per phrase and drops low-relevance hits. Picks evidence round-robin across the phrases, skipping repeated reviews and near-duplicate excerpts (≥60% word overlap), so one phrasing cannot fill every slot. Labels evidence E1…En, best first. |
| insufficient | Python | If nothing relevant was found, says so; no LLM analysis runs. |
| analyze | **LLM** | Writes a summary, findings citing evidence labels, uncertainty, and an optional internal action. |
| verify | Python | Removes findings with missing or invented citations, and findings with numbers not found in the statistics or the cited text. A percentage must match a computed share or a percentage in the cited text. Removes the action if nothing verified supports it. In the summary and uncertainty text, removes any sentence with a number not found in the statistics, an evidence excerpt or the evidence count. |
| propose | SQL | Creates the action as `pending_approval`, with its evidence review ids, and logs a `proposed` event. |
| approval | **`interrupt()`** | Pauses the run. The state is checkpointed in Postgres (`langgraph-checkpoint-postgres`). |
| apply | SQL | On resume, records the reviewer's approve or reject decision in the audit trail. |
| finalize | SQL | Stores the plan, scope, statistics, evidence, analysis, verification report and decision on the investigation. |

## Guarantees and how they're enforced
- **No fabricated evidence:** the LLM sees numbered evidence; citations are mapped back to real review ids and verified.
- **No unsupported numbers:** the LLM may only quote numbers from the STATS block or the cited text; the verifier enforces this.
- **Human approval:** actions are never auto-approved. Approval happens only through `Command(resume=…)` with a named reviewer, and is logged in `action_events`.
- **Prompt injection:** review text is sent inside a delimited "untrusted" block, the model has no tools, and outputs are schema-validated. Instructions inside reviews cannot trigger anything.
- **Resumable:** approval can come from a different process later; the LLM is not called again on resume (tested).
- **Workspace isolation:** the thread id includes the workspace; resuming or reading from another workspace is refused (tested).
- **Failures:** LLM timeouts, connection errors, rate limits, provider 5xx and malformed output are retried 3 times; other errors fail immediately. A failed run is marked `failed` with the error.

## Baseline window
A scope may carry `baseline_from`. The baseline is then `[baseline_from, date_from)`: the same products, directly before the
scope. STATS gains two blocks, which the analyst may quote and the verifier accepts:
- `baseline`: review count, products, dates, rating distribution, 1–3★ share and average rating.
- `change` (scope minus baseline): 1–3★ share and topic share in percentage points, and average rating in stars.
  It is left out when either window has no reviews.

Investigations started from an alert use the alert's own baseline window, so the answer can say whether ratings moved along
with the topic. Launch Pulse investigations have no baseline window: they compare with peers at the same age, not with an
earlier period.

Limits:
- Evidence still comes only from the scope window, so it cannot show what customers wrote during the baseline.
- The verifier checks that a number exists in the inputs, not that the sentence assigns it to the right window or direction.

## Action lifecycle
`pending_approval → approved | rejected`, then `approved → assigned → in_progress → resolved → reopened`.
A proposed action moves only through its investigation's decision. A rejected one can't be reopened: a person who changes their mind
approves it on the Actions page (`rejected → approved`), and the audit trail shows who did.
The audit trail is also the proof: without an approval as its last decision, an action can't be worked on, whatever its stored status.
Every change goes through `services/actions.transition`, which rejects invalid moves and writes an audit event.

## Running it
```bash
python scripts/investigate.py "What are customers complaining about with countertop ice makers?"
python scripts/investigate.py --resume INV-xxxx --approve --reviewer you@company.com --notes "Assign to QA"
python scripts/investigate.py --show INV-xxxx
```
LLM providers (LangChain chat models, structured output via tool calling):
- **Claude API** (`langchain-anthropic`): used when `CXPILOT_ANTHROPIC_API_KEY` or `ANTHROPIC_API_KEY` is set. Default model `claude-haiku-5-5`
  (`ANTHROPIC_MODEL` to change).
- **OpenRouter / any OpenAI-compatible endpoint** (`langchain-openai`): used otherwise (`LLM_BASE_URL`, `LLM_MODEL`;
  default `anthropic/claude-haiku-5.5`).
- `LLM_PROVIDER=anthropic|openrouter` forces one.

Review excerpts are sent to the configured provider. Use a provider and plan whose data terms you accept, and
never send confidential customer data without permission. In a Claude Code cloud environment, a Claude API key can only be
an environment variable, and it must be named `CXPILOT_ANTHROPIC_API_KEY`: the session reserves `ANTHROPIC_API_KEY`
for its own login and does not pass it to commands. The variable is visible to everyone who uses that environment.
