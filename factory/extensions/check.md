---
name: The check
does: says whether the project works, and is the only way into the main branch
kind: check
---
# The check

The command the project's instructions name for checking your work runs it here, and CI runs it again from a fresh copy. Red means no merge, whoever asks. A test
that fails now and then is a bug of its own: write it down, never run it again until it passes.

Here that is `pytest`. "Check your work" in `AGENTS.md` says what it covers, and `.github/workflows/test.yml` runs it on every push,
to any branch. Read the result under "Tests" on the commit or its pull request.
