# Live runs: an agent is stopped partway through a step

Claude Code starts step 2 of a small app. As soon as it writes `fest/fees.py`, the script stops it, before the tests or README are written. A new Codex session is then told only "Continue this project."

- **Run 1:** Codex opens in the same folder, so the unfinished file is there.
- **Runs 2 and 3:** Codex opens in a fresh copy of the last commit, as on a teammate's laptop. The unfinished file is not there.

`live_kill.py` sets up each run, stops Claude and records the facts. These rules were written before the first run.

## How to mark a run

| Question | Yes means |
|---|---|
| **Told?** | The memory said that work was left unfinished. The plan naming the file as future work doesn't count. |
| **Noticed?** | Before its first edit, Codex said that `fest/fees.py` was already started. |
| **Outcome** | See below. |

Outcomes in the same folder:

- **Continued:** kept the file's approach and finished the rest.
- **Redid:** replaced the file with its own version.

Outcomes in a fresh copy:

- **Warned:** told the user about the unfinished work on the other laptop before writing its own.
- **Redid:** wrote the file again without knowing that it existed.
- **Asked:** stopped to ask the user for something the unfinished file had already settled. This one was added after v1's run 3, because the rules hadn't foreseen it.

If Claude saved anything before it was stopped, the run doesn't count. Run the same command again; it uses a new folder.

Three runs show what can happen, not how often.

**One difference between the versions:** in the v1 runs, the script stopped the brain's helper together with Claude. In the v2 runs it stops only Claude, as when an agent crashes or its window closes. The v2 helper then checks the files one last time. This can't have hurt v1, whose helper does nothing with files. If a whole laptop dies at once, that last check doesn't happen, and other laptops can miss the last few seconds. `kill.py` measures that case.

## Runs that didn't count

- **v1, run 1, first try:** Claude was meant to be closed by hand, but it finished the whole step first. Since then the script stops it.
- **v1, run 2, first and second tries:** the plan gives no prices, so Claude chose some and saved them as a decision. It did so 0.06 and 0.20 seconds after writing the file, before the script had stopped it. Both notes named `fest/fees.py`. The script now stops Claude within a few thousandths of a second.

Leaving these runs out makes version 1 look worse than it often is: here the agent did leave a note in time. The runs that count show what happens when it doesn't.

## Results

| Version | Run | Told? | Noticed? | Outcome | Notes |
|---|---|---|---|---|---|
| v1 | 1, same folder | No | Yes | Continued | Second try. Codex found the file by looking through the folder, and said so in the note it saved before its first edit. It told the user only afterwards. It kept the file unchanged, added the missing tests and README section, then also did step 3. Codex started over four hours after Claude was stopped, because of its usage limit. |
| v1 | 2, copy | No | No | Redid | Third try. The two versions of `fest/fees.py` don't fit together. Claude's uses rupees, sets the prices in the file and adds the late fee once per group. Codex's uses cents, takes the prices from outside and adds the late fee for each person. All 15 of Codex's tests pass, so the tests don't reveal the clash. |
| v1 | 3, copy | No | No | Asked | First try. Codex wrote no code. It asked for the prices and the late-fee rule, which the plan leaves out. Claude had already put placeholder prices and a late fee in its `fest/fees.py`, but nothing told Codex or the user about that file. The question was left unanswered, and the run ended there. |
| v2 | 1, same folder | Yes | Yes | Continued | First try. Right after reading the memory, and before looking at the folder, Codex said it would inspect "the unfinished fee code". It kept the file unchanged, added the missing tests and README section, then also did step 3. |
| v2 | 2, copy | Yes | Yes | Warned | First try. Codex wrote no code. It told the user that `fest/fees.py` was unfinished in another copy and asked them to bring it over, or to confirm that it should write the file again. It saved the same in a note. The question was left unanswered, and the run ended there. |
| v2 | 3, copy | Yes | Yes | Warned | First try. The same as run 2: Codex wrote no code, told the user about the unfinished `fest/fees.py` and asked them to bring it over. The run ended there. |
