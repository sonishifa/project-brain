"""The `brain` command."""

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="brain", description="Shared project memory for coding agents."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mcp", help="run the helper (your coding agent starts this)")
    args = parser.parse_args()

    if args.command == "mcp":
        # Imported here so other commands start quickly.
        from project_brain.helper.mcp_server import run_mcp

        run_mcp(Path.cwd())
