# Results: versions 1, 2 and 3

Version 1 is the tag `v1.0.0`. Version 2 is commit `a1aa967`. Version 3 is commit `dfd62b7`, and it only changes which old decisions are shown. Every number comes from a file in [results/](results), which also records the machine and the exact commit. All tests ran on one Mac with 10 cores, with the server on the same computer, so a hosted server will be slower.

## 1. The memory outgrows the agent

A project with 10, 1,000 and 10,000 notes, each read 100 times (`history.py`).

| Notes | Characters, v1 | Characters, v2 | Median time, v1 | Median time, v2 |
|---|---|---|---|---|
| 10 | 1,837 | 1,195 | 0.002 s | 0.080 s |
| 1,000 | 147,567 | 8,163 | 0.020 s | 0.083 s |
| 10,000 | 1,500,577 | 8,955 | 0.221 s | 0.091 s |

At 10,000 notes, version 1 sends about 375,000 tokens and version 2 about 2,200. The goal, the plan and the latest note are always whole.

**What got worse**

- Small projects take longer to read, because version 2 also asks Git which files have changed.
- At 10,000 notes, the oldest decision is no longer in the text, not even by name. An agent has to search for it.

**Old decisions, version 3**

In a live run with version 2, Codex searched only for "cancel", missed the oldest decision and broke it ([early-decision.md](early-decision.md)). Version 3 puts up to five decisions that share words with the next step before the others, whatever their age. Then Codex followed the decision in 3 of 3 live runs. In the third, its own search missed the decision again, so the starting text made the difference. Version 2 had only one such run, and all four used the same decision and next step.

Twelve old decisions were hidden under 500 newer ones, each with a next step that touches it (`related.py`). The pairs were written before the feature.

| Old decisions the agent starts with | v2 | v3 |
|---|---|---|
| The next step is worded like the decision | 0 of 9 | 7 of 9 |
| No words in common, such as "login" and "password" | 0 of 3 | 0 of 3 |

The two misses were about exports and emails. Dozens of newer decisions used those words too. An agent still has to search in such cases.

Version 3 is about as fast: 0.083, 0.084 and 0.099 s for 10, 1,000 and 10,000 notes. In that test it also shows the oldest decision at 10,000 notes, but only by luck: the next step and the decision have nothing in common but the word "the". We don't count it as proof.

## 2. Work is lost when an agent stops

Each of 30 runs changes files at uneven times, then kills the helper without warning (`kill.py`). 26 runs had unsaved files, 81 in all. How many did the next agent hear about?

| Next agent opens in | v1 | v2 |
|---|---|---|
| The same folder | 0 of 81 | 81 of 81 |
| Another copy | 0 of 81 | 69 of 81 |
| Another copy, files changed over 5 seconds before the kill | 0 of 56 | 56 of 56 |
| Another copy, files changed in the last 5 seconds | 0 of 25 | 13 of 25 |

Version 1 can't score here, because it never looks at files. This only shows that the fix works and where it stops working.

**With real agents** ([live-kill.md](live-kill.md)): Claude Code was stopped right after it wrote `fest/fees.py`, and a new Codex session was told "Continue this project."

| Codex opens in | v1 | v2 |
|---|---|---|
| The same folder | Found the file by itself and continued | Was told, and continued |
| Another copy | Wrote its own version, which doesn't fit with Claude's | Told the user and asked for the file |
| Another copy | Asked for prices that were already in the file | Told the user and asked for the file |

In the same folder the outcome was the same, because Codex looks at the files anyway. The difference is in another copy. This is one run per row and version, so it shows what can happen, not how often. In these runs the v2 helper had time for a last check after Claude stopped.

Still not solved: the last few seconds when a whole laptop dies, the reasons behind unsaved work, and projects without Git.

## 3. Decisions clash

Several people change the same decision at the same moment, 50 times in each case (`conflicts.py`). A round passes if exactly one change is accepted and everyone else is told.

| Case | v1 | v2 |
|---|---|---|
| 2 people, changing a decision | fail, 0 of 50 | pass, 50 of 50 |
| 2 people, a new topic | fail, 0 of 50 | pass, 50 of 50 |
| 20 people, changing a decision | fail, 0 of 50 | pass, 50 of 50 |
| 20 people, a new topic | fail, 0 of 50 | pass, 50 of 50 |

Still not solved: the same choice recorded under two different topic names, and code that goes against a decision.

## Can the next agent continue?

One agent stops partway through a step. Another is told only "Continue this project." Each run is marked on five points that were written down before the runs ([handoff.md](handoff.md)).

| | Brain | `HANDOFF.md` | Nothing |
|---|---|---|---|
| Claude Code to Codex, same folder, 3 runs | 15 of 15 | 15 of 15 | 3 of 15 |
| Claude Code to Codex, fresh clone, 1 run | 5 of 5 | 4 of 5 | 0 of 5 |
| Codex to Claude Code, same folder, 3 runs | 12 of 15 | not tested | not tested |

**In the same folder, a careful `HANDOFF.md` did as well as the brain.** In the fresh clone, the file's agent didn't know that half the step existed and wrote its own version. The brain's agent knew and asked for it. That is only one run each. Every first agent also ran only once, so this tests reading a memory more than saving one.

## Reliability

**The server goes away** (`outage.py`). An agent saves 20 times, and the server is gone for 10 of them. Five runs each.

| | v1 | v2 |
|---|---|---|
| Server stopped: saves stored | 100 of 100 | 100 of 100 |
| Server frozen: saves stored | 100 of 100 | 100 of 100 |
| Runs with every save stored once, in order | 10 of 10 | 10 of 10 |
| Longest save | 3.11 s | 3.26 s |

**Many saves at once on a slow disk** (`saves.py`). 20 people save at the same time and each save takes 30 ms to reach the disk. This was fixed before version 1, so "before" is commit `6f788dd`.

| | Before | v2 |
|---|---|---|
| Failed saves | 49 of 1,200 | 0 of 1,200 |
| Longest wait | 5.24 s | 0.73 s |

**Restoring a hosted backup** (checked by hand, once). A daily backup from the hosted server was restored on a Mac. Both notes in it matched the hosted server's exactly. That is a very small database, so it shows that the steps work, not how long a large one takes.

**Many agents** (`load.py`). We expected the database to become a problem. It didn't. With 4,000 busy agents sending about 1,000 requests a second for 10 seconds, no request failed and 95% took 0.002 s or less. The test stopped there without finding the limit. It doesn't show how a small hosted server or a slow network would do.

## Mistakes in our own tests

The first version of `kill.py` made version 2 look perfect in another copy. There were three reasons:

- files changed every 5 seconds, in step with version 2's checks;
- the same few files changed again and again, so a file could count as noticed because of an earlier change;
- an agent opened in the same folder first and told the server about the files.

All three are fixed, and both versions were measured again. Version 1 scored 0 either way.

## Run them again

```bash
uv sync
uv run python experiments/kill.py --brain .venv/bin/brain --label mine
```

The other scripts work the same way. Run `history.py` and `load.py` alone, because they measure time.
