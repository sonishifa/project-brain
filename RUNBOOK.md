# Runbook

For whoever looks after the server. Everything that matters is in one database file:

- **On your own computer:** `~/.brain/server/brain.db`
- **In Docker:** `/data/brain.db`

## Start and stop

Run `brain serve` to start it and press `Ctrl+C` to stop it. Notes are on disk before anyone is told they were saved, so stopping at any moment is safe. Only one server can use a database at a time.

To check it, open `/health`. It should show `"ok": true`.

## Backups

The server makes a copy each day it runs, in `backups/` beside the database, and keeps the last seven.

**These are on the same disk, so a dead disk loses them too.** Copy one to another computer every week:

```bash
brain backup my-copy.db
```

On a host, download the newest file from `/data/backups` with the host's own tools. With Railway's command-line tool, after `railway link` and adding an SSH key with `railway ssh keys add`:

```bash
railway volume files list /backups
railway volume files download /backups/<file> my-copy.db
```

A backup contains every note, so keep it private.

## Restore

1. Stop the server.
2. Run `brain restore my-copy.db`. The old database is kept beside the new one, and the command prints its name.
3. Start the server and run `brain doctor` in a project.

Anything saved after the backup was made is missing. Notes erased with `brain redact` after that time come back, so erase them again.

## Upgrade

```bash
uv tool upgrade project-brain
```

Then restart the server. On a host, deploy the new version instead. The database updates itself when the server starts, and a copy is made first (`brain.db.before-<number>`).

To go back to an older version, also restore that copy. An older server refuses to open a newer database, so it can't damage it.

**Upgrade the server before the laptops.** Older laptops work with a newer server. An older server accepts every decision without checking whether someone else has changed it.

## A key or password leaked into a note

1. **Change the leaked key first.** Assume someone has seen it.
2. The owner runs `brain redact <id>`. The ID is in square brackets after each note.
3. Delete backups and exports made while the note existed, or keep them private.

## Someone leaves, or a laptop is lost

- **A person:** `brain revoke Ravi`. This also cancels invites they made.
- **One laptop:** `brain revoke Ravi --device <laptop name>`.

The owner's last laptop can't be removed, because nobody could then manage the project. That is why owners should connect a second one early.

**The owner has lost every laptop.** Install Project Brain on a new one, then run this in a copy of the project:

```bash
brain recover
```

It asks for the server's setup key. All the owner's old laptops lose access, and invites the owner sent that weren't used stop working. Notes and teammates stay as they are. The server must be upgraded first if it doesn't know this command.

This needs the setup key, so keep a copy somewhere other than the owner's laptop, such as a password manager.

## The setup key leaked

**Change it at once.** It lets someone create projects on your server. If they also have a project's ID, which is in its `.brain/project.json`, they can take over that project and read its notes. Set a new `BRAIN_SETUP_KEY` and restart. On your own computer, delete the file ending in `.setup-key` and restart; a new one is made.

If an owner suddenly loses access, someone may have used the key. Change it first, then run `brain recover` to take the project back.

## Common problems

| What you see | What to do |
|---|---|
| "Can't reach the brain server" | Start it, or check the host's status page. Progress notes are safe on each laptop and are sent later |
| "A brain server is running with…" | One is already open in another window. Stop that one first |
| "address already in use" | Another program uses port 4747. Run `brain serve --port 4748`, and use that address with `brain init --server` |
| Notes vanish after every deploy | The host has no permanent disk at `/data`. Add one |
| "The brain can't save right now" | Usually a full disk. Free some space; laptops keep trying |
| An agent doesn't use the brain | Run `brain doctor` in the project |
