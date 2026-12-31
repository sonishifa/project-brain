"""The `brain` command."""

import argparse
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="brain", description="Shared project memory for coding agents."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mcp", help="run the helper (your coding agent starts this)")
    serve = commands.add_parser("serve", help="run the shared server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=4747)
    serve.add_argument("--db", type=Path, default=Path("brain.db"), help="the database file")
    serve.add_argument(
        "--rate-limit",
        type=int,
        default=120,
        help="requests per minute for each device; 0 turns it off, for experiments only",
    )
    args = parser.parse_args()

    if args.command == "mcp":
        # Imported here so other commands start quickly.
        from project_brain.helper.config import start_folder
        from project_brain.helper.mcp_server import run_mcp

        run_mcp(start_folder(os.environ, Path.cwd()))
    elif args.command == "serve":
        from project_brain.server.app import serve as run_server

        run_server(args.db, args.host, args.port, args.rate_limit)
