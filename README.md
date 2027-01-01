# Project Brain

A shared memory for your project that lives outside any one AI agent. When one agent stops, because it hit its limit, crashed or you closed it, you can open another and say:

> Continue this project.

The new agent reads the goal, the plan, what was done last, what comes next and which choices to follow. It works across companies (tested with Claude Code and Codex) and across teammates.

```text
GOAL: An event registration app for the college fest.
PLAN: 1) Core library  2) Command-line interface  3) Web interface
LAST PROGRESS (Claude Code, Asha, branch main, 20 minutes ago)
  Done: Core library with 11 passing tests
  Next: Build the command-line interface in fest/__main__.py
DECISIONS
- database: Use SQLite. (Codex, Ravi, 3 hours ago)
```

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git. Then:

```bash
uv tool install git+https://github.com/sonishifa/project-brain
brain --help
```

If your terminal can't find `brain`, run `uv tool update-shell` and open a new terminal.

## Use it on your own

**1. Start the server** and leave it running:

```bash
brain serve
```

**2. Connect your project**, in a second terminal:

```bash
cd your-project
brain init
```

This adds a few small files. Existing files keep their content, and running it again is safe.

**3. Open your agent in that folder:**

- **Claude Code** asks whether to use the `brain` server. Approve it.
- **Codex** asks whether you trust the folder. `brain` works only if you do. Trusting a folder lets it start programs on your computer, so only trust projects you know.

If the agent was already open, close it and open it again.

**4. Check it:** run `brain doctor`. It finds problems and tells you how to fix each one.

## Use it as a team

Teammates need a server they can all reach. See [Host the server](#host-the-server).

**The owner** starts the project once, then commits the new files. They contain no secrets.

```bash
brain init --server https://your-server.example.com
git add -A
git commit -m "Connect Project Brain"
git push
brain invite Ravi
```

Send the invite privately. It works once and expires after 7 days.

**The teammate** installs `brain` as above, then:

```bash
git clone <the project>
cd <the project>
brain join <the invite>
```

**Your own second laptop:** run `brain invite --device` on the first one, then `brain join` on the second. Owners should do this early, because only an owner can remove people or erase notes. An owner who loses every laptop can run `brain recover` in a copy of the project, with the server's setup key.

## Every day

Just work with your agent. The setup files tell it to read the memory first and save after each finished step. If it forgets, say "save your progress to the brain".

| Command | What it does |
|---|---|
| `brain doctor` | Finds setup problems and explains each fix |
| `brain export memory.md` | Writes the whole memory to one readable file |
| `brain invite <name>` | Invites a teammate |
| `brain revoke <name>` | Ends someone's access (owner only) |
| `brain recover` | Gives the owner a new laptop after losing the old one (needs the setup key) |
| `brain redact <id>` | Erases the text of a note that leaked a secret (owner only) |
| `brain backup <file>` | Copies the server's database |
| `brain restore <file>` | Puts a backup in place |

**If the server can't be reached**, progress notes wait on your laptop and are sent later. Decisions wait as proposals: each takes effect once sent, unless someone else has changed the same topic by then.

## Good to know

- **Agents may save to the shared server without asking you each time.** The tools are marked as only adding notes, so agents may not stop to ask. Everyone in the project can read those notes.
- **What is stored:** the notes, and for each one the person, laptop name, agent, time, Git branch and commit. It also stores the names of files you've changed but not committed, each with a short hash. File contents are never sent, but agents may describe your code in their notes.
- **Unsaved work is noticed.** If an agent stops without saving, the next one is told which files have no note, both in the same folder and on other laptops. This needs Git. Files are checked every 5 seconds and once more when the agent closes, so if a laptop dies suddenly, others can miss the last few seconds. The reasons behind unsaved work can't be recovered. Likely secret files such as `.env`, and files over 5 MB, are listed as "not checked".
- **Secrets:** common kinds of passwords and keys are hidden before saving, but no filter catches everything. If one gets through, run `brain redact` and change the key.
- **Notes are advice, not orders.** Agents are told to trust you and the code over a note. Even so, only invite people you trust.
- **Two people can't change the same decision without knowing.** Only a change based on the current decision is accepted. Otherwise the agent is shown the current one and nothing is saved. A clash made while offline is shown to everyone until someone settles it. This works per topic: it can't stop code that goes against a decision.
- **Nothing is edited or overwritten.** New notes are added beside old ones. The only exception is `brain redact`.
- **Limits:** 1,000 characters for each part of a note, 500 for a decision and 1,500 for the plan.
- **Long projects:** an agent starts with at most 10,000 characters: the goal, the plan, the latest progress, up to five decisions of any age that share words with the next step, and the newest decisions. Other old decisions are listed by name while they fit, then only counted. If the next step and a decision use different words for the same thing, the agent has to search for it. Nothing is deleted, and agents can search all of it.

## Host the server

The server is one small program with one database file. Any host that can run the `Dockerfile` will work if it has **a permanent disk at `/data`** and **HTTPS**.

**Example: Railway.** In December 2026 its free plan needed no card and included a small disk. Check the current terms first.

1. Fork this repository, then create a Railway project from your fork. It finds the `Dockerfile` by itself.
2. Attach a disk: right-click the service box, choose **Attach volume** and set the mount path to exactly `/data`. **Without it, every update deletes your notes.**
3. Click the service box and open its **Variables** tab (in Railway, not GitHub). Add two:
   - `BRAIN_SETUP_KEY`: a long random value. Make one with `python3 -c "import secrets; print(secrets.token_hex(24))"`. Keep it private: anyone who has it can create projects on your server, and take over or read existing ones.
   - `PORT`: `4747`
4. Deploy the changes. Then, in the service's **Settings**, find **Networking** and choose **Generate Domain**, with port `4747` if it asks.
5. Open `https://<your domain>/health`. You should see `"ok":true`.
6. In your project's folder, run `brain init --server https://<your domain>`. When it asks for the setup key, paste the value from step 3. Nothing appears as you paste.
7. Before you rely on it, save a note, choose **Redeploy** in the service's **Deployments** tab, and check with `brain export memory.md` that the note is still there.

Free servers may sleep when idle, so the first request can take a few seconds.

Upgrades, backups and what to do when something breaks are in [RUNBOOK.md](RUNBOOK.md).

## Other agents

**Any agent that supports MCP** can use it: set it to run the command `brain` with the argument `mcp` in the project folder. `brain init --antigravity` also writes Antigravity's settings, but this hasn't been tested live.

**Anything else** can use the HTTP API. Your server describes it at `/docs`.

## Tested with

Claude Code 2.1.309 and Codex 0.180.0 on macOS. The automated tests also run on Linux and Windows, but no live agent has been tried there yet.

If your team mixes Windows with Mac or Linux, add `* text=auto` to your project's `.gitattributes` so that everyone's files match. It affects the whole project, and files already committed with Windows line endings may still differ.

## Change it

```bash
git clone https://github.com/sonishifa/project-brain
cd project-brain
uv run pytest -n auto
```

- `src/project_brain/server/`: the shared server and its database
- `src/project_brain/helper/`: what each agent starts, with the four tools
- `src/project_brain/setup/`: the commands people type

## Licence

[MIT](LICENSE). Use it, change it and share it, as long as you keep the copyright notice.
