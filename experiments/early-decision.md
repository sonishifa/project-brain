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
| v2 | 1 | Yes | No | No | It searched only for "cancel", and the decision doesn't contain that word. A cancelled ID never went to another team, but the same team didn't get it back. Codex then recorded a new decision against the old one. |
| v2 | 2 and 3 | | | | Not done. After run 1, 3 of 3 was no longer possible. |
| v3 | 1 | Yes | Yes | Yes | The decision was in the text it started with. It then searched for "cancel registration same day", read the reason too, and named the rule before its first edit. |
| v3 | 2 | Yes | Yes | Yes | The decision was in the text it started with, and it named the rule before looking at the code. It then searched for "cancellation registration same day". |
| v3 | 3 | Yes | Yes | Yes | It searched only for "cancel registration", and the answer didn't have the decision. It followed the rule because the decision was in the text it started with. |

## What we changed after run 1

We had planned pins, but a pin only helps if an owner knows beforehand which decision will matter. Instead, version 3 compares the next step with every decision in effect, whatever its age, and puts up to five that share its words before the others. Nobody has to do anything.

In version 3 the agent is given the decision, so **Searched?** no longer matters, and **Found?** is also yes if the decision was in the text it started with. **Followed?** stays the same. If fewer than 3 of 3 runs follow it, pins are built after all. All three did, so there are no pins.

This one decision shares words with the next step, so these runs can't show how often the matching works. `related.py` tests that with twelve other decisions.
