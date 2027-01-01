---
name: Upkeep
does: a small repair every week
starts: its day comes, once a week to begin with. The schedule itself needs a person's yes, since it runs on their account
done: one thing is better, or it is clear that nothing needed doing
---
# Upkeep

## 1. Look
- By: builder
- Changes: nothing
- Next: end, when nothing needs doing
- Next: fix, when something does

Look for what makes work slower or less true: a test that fails now and then, a slow check, code nothing uses, a line in `AGENTS.md` or in these
pages that no longer holds. Run `npx --yes github:AgentlyLabs/openfactory#v1.33.0`: what it calls broken counts too. Pick the one that costs the most.

## 2. Fix
- By: builder
- Uses: check

One small change each time, at the cause. Never skip, delete or loosen a test to get there. Prove that code is unused before it goes.

## 3. Review
- By: reviewer
- Next: fix, when a finding breaks something
- Next: merge, when nothing is open

As on [its page](review.md).

## 4. Merge
- By: lead
- Uses: check
- Asks: the person, only when something under "Ask first" in `AGENTS.md` is touched
- Next: end

Say in one line what is better now.
