---
name: Review a change
does: a second agent reads each change
starts: a change is ready to merge, and only then, once for a whole feature and not for each part
done: every finding that breaks something is fixed, or answered with a reason by someone other than its author
---
# Review a change

**How much:** one reviewer for most changes, two for a change to what "Security" in `AGENTS.md` protects.

## 1. Read
- By: reviewer
- Next: fix, when a finding breaks something
- Next: end, when nothing is open

A fresh session that didn't write the change gets it, with what it should do and `AGENTS.md`. It looks for what breaks: wrong results, lost
data, open doors, other code that relied on the old way, a test that would pass without the change. Each finding names the line and a case
where it fails. No style.

## 2. Fix
- By: builder
- Asks: the person, when the reviewer and the author can't settle it
- Next: read

Check each finding in the code before acting on it: some are wrong. Fix the cause, then have the fixes read once more. Two rounds at most: still
finding problems of the same kind means the design is wrong.
