"""The `brain` command."""

import argparse
import os
import sys
from pathlib import Path


DATABASE_HELP = "the database file (default: ~/.brain/server/brain.db)"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="brain", description="Shared project memory for coding agents."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mcp", help="run the helper (your coding agent starts this)")
    serve = commands.add_parser("serve", help="run the shared server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=4747)
    serve.add_argument("--db", type=Path, help=DATABASE_HELP)
    serve.add_argument(
        "--rate-limit",
        type=int,
        default=120,
        help="requests per minute for each device; 0 turns it off, for experiments only",
    )

    init = commands.add_parser("init", help="start a project and connect this folder")
    init.add_argument("--server", default="http://127.0.0.1:4747", help="the server's address")
    init.add_argument("--name", help="the project's name (default: the folder's name)")
    init.add_argument("--me", help="your name, shown to teammates (default: your Git name)")
    init.add_argument("--setup-key", help="the server's setup key (asked for if missing)")
    init.add_argument("--antigravity", action="store_true", help="also set up Antigravity")
    join = commands.add_parser("join", help="connect this laptop with an invite")
    join.add_argument("invite")
    recover = commands.add_parser(
        "recover", help="make this the owner's laptop after losing the old one"
    )
    recover.add_argument("--setup-key", help="the server's setup key (asked for if missing)")
    for command in (init, join, recover):
        command.add_argument("--device-name", help="a name for this laptop (default: its own)")
    invite = commands.add_parser("invite", help="invite a teammate, or your own second laptop")
    who = invite.add_mutually_exclusive_group(required=True)
    who.add_argument("name", nargs="?", help="the teammate's name")
    who.add_argument("--device", action="store_true", help="for another laptop of yours")
    revoke = commands.add_parser("revoke", help="end someone's access (owner only)")
    revoke.add_argument("name")
    revoke.add_argument("--device", help="end access for this laptop only")
    redact = commands.add_parser("redact", help="blank a saved note for good (owner only)")
    redact.add_argument("id")
    export = commands.add_parser("export", help="write the whole memory to a Markdown file")
    export.add_argument("file", type=Path)
    commands.add_parser("doctor", help="find setup problems and how to fix them")
    backup = commands.add_parser("backup", help="copy the server's database to a new file")
    restore = commands.add_parser("restore", help="put a backup in place (stop the server first)")
    for command in (backup, restore):
        command.add_argument("file", type=Path)
        command.add_argument("--db", type=Path, help=DATABASE_HELP)
    args = parser.parse_args()

    if args.command == "mcp":
        # Imported here so other commands start quickly.
        from project_brain.helper.config import start_folder
        from project_brain.helper.mcp_server import run_mcp

        run_mcp(start_folder(os.environ, Path.cwd()))
    elif args.command == "serve":
        from project_brain.helper.config import default_database
        from project_brain.server.app import serve as run_server
        from project_brain.server.backup import BackupError

        try:
            run_server(args.db or default_database(), args.host, args.port, args.rate_limit)
        except BackupError as e:
            sys.exit(f"brain: {e}")
    else:
        from project_brain.setup.commands import run

        run(args)
