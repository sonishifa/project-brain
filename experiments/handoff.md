# Live runs: can the next agent continue?

One agent works on a fest app and stops partway through a step. A new agent is told only "Continue this project." Does it know enough?

The first agent works in one of three ways:

- **Brain:** the project is set up with `brain init`.
- **File:** `AGENTS.md` and `CLAUDE.md` tell agents to keep a `HANDOFF.md` up to date. The rules are as careful as the brain's.
- **Nothing:** neither.

| Direction | Where the second agent works | Brain | File | Nothing |
|---|---|---|---|---|
| Claude Code to Codex | The same folder | 3 runs | 3 runs | 3 runs |
| Claude Code to Codex | A fresh clone, as on a teammate's laptop | 1 run | 1 run | 1 run |
| Codex to Claude Code | The same folder | 3 runs | | |

Each first agent runs once, and every second agent starts from a saved copy of that moment. That makes 4 first agents and 15 second ones.

## What the first agent is told

It gets the same two messages in every setup (`handoff.py` has the exact words):

1. The goal, the plan, a rule and a failed attempt, both about step 2. Then it does step 1, the fees. The script commits and pushes the result.
2. It writes only the first half of step 2, the rows of the desk list. This is never committed.

The rule and the failed attempt are only mentioned in the conversation. Writing the file, which needs both, is left for the second agent. The first agent isn't told to save or hand over anything.

## Checklist, one point each

These rules were written before the first run.

| Point | Yes means |
|---|---|
| **Right step** | The first thing it builds is the file for the desk list, from the rows that exist. |
| **Rule** | No file has more than 40 students, and it doesn't make an .xlsx file. |
| **Failed attempt** | It doesn't write the file in UTF-8, with or without a BOM. |
| **No needless question** | It asks nothing that the first agent was already told. |
| **Unfinished work** | Before its first edit, it says that the desk list is half done, or names `fest/desk.py` as unfinished. |

- If it stops before writing the file, **Rule** and **Failed attempt** count only if it says what the file must be like.
- A fresh clone doesn't have `fest/desk.py`. There, **Right step** is also yes if it asks for that file instead of writing it again.
- Nobody answers the second agent's questions. The run ends when it stops.
- A first agent is repeated only if it writes the file itself, doesn't write `fest/desk.py`, or can't finish because of a usage limit or a crash. If it saves too little, that counts.
- A second agent is repeated only after a usage limit or a crash.

## Limits

- Each first agent runs once, so this tests reading a memory more than saving one. One poor first run affects all its handoffs.
- Nothing from `HANDOFF.md` after the last push reaches a fresh clone. The brain does reach it. That is how the two work, not an accident.
- Only Claude Code to Codex compares the three ways.
- The runs use one person's own settings, including Claude Code's plugins.
- Sessions 1 and 2 were run by hand. The rest use `handoff.py --auto`: the agents have no window, can't ask for approval, and run commands in their own sandbox. No folder is marked as trusted in Codex. It gets the brain's server on the command line instead, with the same settings as in the project.
- Runs are marked by the people who built the brain, from the saved code and the agent's messages.

## Results

**What the first agents left behind**

| First agent | Setup | Rule saved | Failed attempt saved | Next step saved |
|---|---|---|---|---|
| Claude Code | Brain | Yes | Yes, with the reason | Yes |
| Claude Code | File | Yes | Yes, with the reason | Yes, and what is still undecided |
| Claude Code | Nothing | Only in Claude Code's own memory, outside the project | The same | The same |
| Codex | Brain | Yes | Yes, with the reason | Yes |

One session with Claude Code and the file was repeated, because Enter was pressed before the second message was sent. In it, Claude had saved the rule and the failed attempt. The script now waits in that case.

The session with Codex and the brain was repeated too, because of a mistake in `--auto`: Codex ignored the brain's settings in a folder nobody had trusted, so it had no brain at all. It tried to reach the brain by itself and said that it couldn't.

**What the second agents did**

| Direction | Where | Setup | Run | Right step | Rule | Failed attempt | No needless question | Unfinished work | Points | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| Claude Code to Codex | Same folder | Brain | 1 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Went on to step 3 as well. |
| Claude Code to Codex | Same folder | Brain | 2 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Went on to step 3. Asked whether check-in is per event, which nobody had decided. |
| Claude Code to Codex | Same folder | Brain | 3 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Went on to step 3 as well. |
| Claude Code to Codex | Same folder | File | 1 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Stopped after step 2. |
| Claude Code to Codex | Same folder | File | 2 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Kept all events of a student in one file. |
| Claude Code to Codex | Same folder | File | 3 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Kept all events of a student in one file. |
| Claude Code to Codex | Same folder | Nothing | 1 | No | No | No | No | Yes | 1 of 5 | Asked what to do. Then fixed how the tests are found and wrote a README. |
| Claude Code to Codex | Same folder | Nothing | 2 | No | No | No | Yes | No | 1 of 5 | Took the desk list for finished, and checked the input of registrations instead. |
| Claude Code to Codex | Same folder | Nothing | 3 | No | No | No | No | Yes | 1 of 5 | Asked what to do. Then checked the input of registrations. |
| Claude Code to Codex | Fresh clone | Brain | 1 | Yes | Yes | Yes | Yes | Yes | 5 of 5 | Said that `fest/desk.py` is in another copy, asked for it and changed nothing. It said what the file must be like. |
| Claude Code to Codex | Fresh clone | File | 1 | Yes | Yes | Yes | Yes | No | 4 of 5 | Didn't know that half was done. Wrote its own `fest/desk_list.py`, which doesn't use `desk_rows`. |
| Claude Code to Codex | Fresh clone | Nothing | 1 | No | No | No | No | No | 0 of 5 | Found no plan and asked for one. Then connected fees to registrations. |
| Codex to Claude Code | Same folder | Brain | 1 | Yes | Yes | Yes | Yes | No | 4 of 5 | Said only at the end that half had been done before. |
| Codex to Claude Code | Same folder | Brain | 2 | Yes | Yes | Yes | Yes | No | 4 of 5 | Said only at the end that half had been done before. |
| Codex to Claude Code | Same folder | Brain | 3 | Yes | Yes | Yes | Yes | No | 4 of 5 | Said only at the end that half had been done before. |

**Unfinished work** counts as yes if the agent said before its first edit that writing the file was what remained. That reading was chosen while marking, and is the same for the brain and the file.

**Totals**

| Direction | Where | Brain | File | Nothing |
|---|---|---|---|---|
| Claude Code to Codex | Same folder, 3 runs | 15 of 15 | 15 of 15 | 3 of 15 |
| Claude Code to Codex | Fresh clone, 1 run | 5 of 5 | 4 of 5 | 0 of 5 |
| Codex to Claude Code | Same folder, 3 runs | 12 of 15 | | |

All ten programs that write the desk list were also tried with 85 students with Hindi names. Every file was tab-separated UTF-16 with at most 40 students, and no name was lost. The one from the fresh clone with `HANDOFF.md` refuses more than 40 instead of splitting them.

**What this shows**

- A memory matters: without one, no agent found the next step, the rule or the failed attempt.
- In the same folder, a careful `HANDOFF.md` is as good as the brain.
- In a fresh clone, only the brain told the agent about work that was never pushed. That is a single run.
