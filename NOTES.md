# Notes

Project Brain keeps a project's memory outside any one AI agent, so another agent or teammate can continue the work. I showed it with Claude Code and Codex, in both directions.

All numbers were measured on one Mac. Details, limits and raw files are in [experiments/RESULTS.md](experiments/RESULTS.md).

## What will break, in order

1. **The memory gets too big.** First, because it affects everyone, every time an agent starts, and grows by itself.
2. **Work is lost when an agent stops before saving.** Serious, but only when that happens.
3. **Two people change the same decision.** Rarer, but then the team builds two different things.

I made these three happen, then fixed them:

| Problem | Before | After |
|---|---|---|
| Text an agent reads at 10,000 notes | 1,500,577 characters | 8,955 characters |
| Unsaved files the next agent hears about, same folder | 0 of 81 | 81 of 81 |
| The same, in another copy of the project | 0 of 81 | 69 of 81 |
| Clashes where only one change is accepted and the others are told | 0 of 200 | 200 of 200 |

The fixes: a size limit with search for the rest, checking changed files every 5 seconds, and refusing a change based on an old decision.

I also fixed a smaller one: an owner who lost their only laptop could no longer remove people or erase notes. Now `brain recover` gives a new laptop that access. It needs the server's setup key, so that key must be kept safer than before.

**Still not solved:** the last few seconds before a laptop dies, the reasons behind unsaved work, and code that goes against a decision.

## What I left for later

| Problem | Now | When it needs a fix |
|---|---|---|
| 4. Search misses different words ("login" and "password") | Decisions that share words with the next step are shown first | When real searches often miss |
| 5. Old notes become wrong | Notes show their age | When agents start following outdated notes |
| 6. Secrets or harmful notes get saved | Common keys are hidden, and the owner can erase a note | Before people who don't know each other share a project |
| 7. An update breaks older installs | Tests check that version 1 data and tools still work | Before the first change that older installs can't handle |
| 8. One server, and one person who understands it | Backups, restored once on another computer, and a [runbook](RUNBOOK.md) | Before a whole department depends on it |
| 9. Too many requests for the database | 4,000 busy agents on my Mac caused no failures | When one server can't keep up |

## What surprised me

I put search near the bottom of my list. Then, in a real run, Codex searched for only one word, missed an old decision and broke it. After I changed what agents see at the start, Codex followed it in 3 of 3 runs.

## Is it better than a simple file?

Not always. I told a new agent only "Continue this project." and marked five points per run.

| Claude Code to Codex | Brain | `HANDOFF.md` | No memory |
|---|---|---|---|
| Same folder, 3 runs | 15 of 15 | 15 of 15 | 3 of 15 |
| Fresh clone, 1 run | 5 of 5 | 4 of 5 | 0 of 5 |

For one person in one folder, a well-kept file is enough. The brain helped in the fresh clone: its agent knew that half the work was in another copy. That was only one run each, and the first agents also ran once each, so this is a sign, not proof. From Codex to Claude Code, the brain scored 12 of 15.

## Reused and new

- **Reused:** the MCP Python library, FastAPI and SQLite with its built-in search. [ai-memory](https://github.com/akitaonrails/ai-memory) and [memorix](https://github.com/AVIDS2/memorix) already solve this problem with more features, and I learned from their designs. I didn't test mine against them.
- **My focus:** only four tools, telling the next agent about unsaved work, refusing outdated changes to decisions, and measuring handoffs against a plain file.
- **Help:** I built and tested this with Claude Code.

## Not finished

- No real agent has been tried on Windows or Linux. Only the automated tests run there.
