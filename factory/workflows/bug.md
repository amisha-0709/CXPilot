---
name: Fix a bug
does: from a report to a fix that holds
starts: something doesn't do what it should, like a report, a failed check or an error in the logs
done: the cause is gone, a test holds it, and it was seen working where it broke
---
# Fix a bug

**When people can't work because of it,** start with [the urgent page](urgent.md) and come back here for the full fix.

## 1. See it fail
- By: builder

Reproduce it, and write a test that fails because of it. Can't be reproduced? Say what you tried, and never guess a fix.

## 2. Fix
- By: builder
- Uses: check
- Asks: the person, when the fix changes what the product promises

Find the cause, not the place where it shows, and look for the same mistake elsewhere. Make the smallest change that removes the cause. Is it
the second problem of this kind? Change the design that keeps producing it. Then run the check.

## 3. Review
- By: reviewer
- Next: fix, when a finding breaks something
- Next: merge, when nothing is open

As on [its page](review.md).

## 4. Merge
- By: lead
- Uses: check
- Asks: the person, when it touches something under "Ask first" in `AGENTS.md`
- Next: go live

## 5. Go live
- By: lead
- Uses: hosting
- Asks: the person, when it can't be undone, costs money, or touches something under "Ask first" in `AGENTS.md`
- Next: see it fail, when it doesn't work there
- Next: end, when it was seen working

Know how to go back before you start. Then use it where people use it, not only in a test. When it breaks something, go back first and look for
the cause after. A project that puts nothing live is done here.

Look at the place where it broke. Only when it works there is it closed.
