---
name: Stop harm now
does: gets people working again with the smallest change
starts: something people rely on is broken now, or data or money is at risk
done: it works again where people use it, and the full fix is written down as a bug
---
# Stop harm now

## 1. Stop it
- By: builder
- Uses: check
- Asks: the person, when going back would lose data

Going back to what worked is the first choice. Only when that can't be done, make the smallest repair that is safe. Nothing else goes into this
change, and the check still runs.

## 2. Review
- By: reviewer
- Next: stop it, when it could make things worse
- Next: merge, when it could not

One question only: does this stop the harm without doing more?

## 3. Merge
- By: lead
- Uses: check
- Asks: the person, when it touches something under "Ask first" in `AGENTS.md`
- Next: stop it, when the check is red
- Next: go live, when it is green

## 4. Go live
- By: lead
- Uses: hosting
- Asks: the person, when it can't be undone, costs money, or touches something under "Ask first" in `AGENTS.md`
- Next: stop it, when the harm goes on
- Next: end, when it was seen working

Look where people were stuck. Tell the person what broke, since when and for whom. Then write down the full fix and start it the same day, as on
[its page](bug.md): the cause, and the test that would have caught it.
