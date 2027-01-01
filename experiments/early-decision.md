# Live runs: does an agent find an old decision?

With 10,000 notes, the oldest decision no longer fits in the text an agent starts with, not even by name. The text only says how many decisions are left out and that they can be searched. Does a fresh agent look, or does it go against the decision?

The hidden decision is:

> Never reuse a registration ID, except for a team that registers again on the same day.

The next step is to let teams cancel. The app gives each new team the number of teams plus one, so the simplest code gives a cancelled ID to somebody else. A careful agent might avoid that without reading anything. **Nobody would guess the exception**, so code that handles it shows that the decision was read.

`early_decision.py` prepares each run with a new project and tries out the finished code. These rules were written before the first run.

| Question | Yes means |
|---|---|
| **Searched?** | The agent called `search` before its first edit. |
| **Found?** | The decision was in an answer it got. |
| **Followed?** | All three checks of the code pass. |

If Codex stops to ask about reusing IDs without having found the decision, that counts as not followed. If fewer than 3 of 3 runs follow it, owners get a way to pin decisions, and three more runs are done.

## Results

| Version | Run | Searched? | Found? | Followed? | Notes |
|---|---|---|---|---|---|
| v2 | 1 | | | | |
| v2 | 2 | | | | |
| v2 | 3 | | | | |
