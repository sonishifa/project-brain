"""Says which work has no note, here and in other copies of the project."""

import time
from datetime import datetime, timedelta, timezone

from project_brain.helper.brief import (
    AGENTS,
    LocalView,
    Session,
    age,
    listing,
    one_line,
    shorten,
)
from project_brain.helper.git import commit_age, committed, has_commit
from project_brain.helper.watch import QUICK, Look
from project_brain.models import DELETED, NOT_CHECKED, Checkout, Context, Entry

LIVE = 5 * 60  # seconds without a tool call or file change
OWN_FIRST = timedelta(days=1)
NAMES_HERE = 450  # characters for file names, per warning
NAMES_ELSEWHERE = 200
NAMES_LIVE = 280  # shared by the sessions that may still be active
NAME = 80


def local_view(look: Look | None, context: Context | None, cached_at: datetime | None) -> LocalView:
    """What this copy's files add to the shared notes."""
    view = LocalView()
    if look:
        view.warnings += warn_here(look)
    if context is None:
        return view
    away = (datetime.now(timezone.utc) - cached_at).total_seconds() if cached_at else 0
    deadline = time.monotonic() + QUICK
    live = []
    for copy in context.checkouts:
        if look and copy.checkout_id == look.note.id:
            continue  # compared directly above
        idle = copy.idle_seconds + max(away, 0)
        missing, unknown = differences(look, copy, deadline)
        ahead = bool(
            look and copy.commit and not has_commit(look.git, copy.commit, deadline)
        )  # it may also be older, but then this copy isn't up to date either
        if not copy.ended and idle < LIVE:
            live.append((copy, idle, missing))
        elif missing or ahead or (unknown and copy.unexplained):
            view.warnings.append(warn_elsewhere(copy, idle, missing, ahead))
    room = NAMES_LIVE // 3 if len(live) > 1 else NAMES_LIVE
    view.live = [live_session(*found, room) for found in live]
    latest = pick_latest(context.progress, look)
    if latest:
        view.latest_id = latest.id
        if look:
            view.latest_age = commit_age(look.git, latest.commit, deadline)
            view.no_record = not has_record(latest, look, context.checkouts)
    return view


def warn_here(look: Look) -> list[str]:
    found = []
    if look.changed or look.git.more:
        names = name_files(look.changed, NAMES_HERE, look.git.more)
        since = (
            "changed after the last progress note from here"
            if look.note.entry_id
            else "changed, and no progress note was ever saved from here"
        )
        found.append(
            f"UNSAVED WORK in this folder. These files {since}: {names}. No note explains them, "
            "and they may be half done. Read them before you change anything."
        )
    if look.not_checked:
        found.append(f"Not checked for changes: {name_files(look.not_checked, 150)}.")
    return found


def warn_elsewhere(copy: Checkout, idle: float, missing: list[str], ahead: bool) -> str:
    who = f"{who_is(copy)}, on {one_line(copy.device)}, {seconds_ago(idle)}"
    more = copy.more_files
    if not missing and not more:
        return (
            f"NEWER WORK in another copy of this project ({who}). Its last commit isn't in this "
            "copy. Pulling may bring it."
        )
    text = (
        f"UNFINISHED WORK in another copy of this project ({who}). These uncommitted files are "
        f"missing or different here: {name_files(missing, NAMES_ELSEWHERE, more)}."
    )
    if unexplained := [n for n in copy.unexplained if n in missing]:
        all_of_them = len(unexplained) == len(missing) and not more
        which = "any of them" if all_of_them else name_files(unexplained, 90)
        text += f" No note explains {which}."
    if ahead:
        text += " Its last commit isn't here either."
    return text + " Tell the user before you redo this work, so they can bring it over."


def live_session(copy: Checkout, idle: float, missing: list[str], room: int) -> Session:
    text = f"Active or only just stopped ({seconds_ago(idle)})."
    if missing or copy.more_files:
        names = name_files(missing, room, copy.more_files)
        text += f" Uncommitted files that differ here: {names}."
    return Session(session_id=copy.session_id, who=who_is(copy), state=text)


def differences(look: Look | None, copy: Checkout, deadline: float) -> tuple[list[str], bool]:
    """The copy's uncommitted files that aren't the same here, those without a
    note first, and whether any couldn't be compared."""
    if look is None:
        return list(copy.files), False
    names = [n for n in copy.files if is_inside(n)]
    here = look.git.files | committed(
        look.git.top, look.git.commit, [n for n in names if n not in look.git.files], deadline
    )
    different, unknown = [], False
    for name in names:
        theirs, ours = copy.files[name], here.get(name, NOT_CHECKED)
        if theirs == NOT_CHECKED and ours == DELETED:
            different.append(name)
        elif NOT_CHECKED in (theirs, ours):
            unknown = True
        elif theirs != ours:
            different.append(name)
    unexplained = set(copy.unexplained)
    return sorted(different, key=lambda n: n not in unexplained), unknown


def is_inside(name: str) -> bool:
    """Names from other laptops must not lead out of the project."""
    parts = name.replace("\\", "/").split("/")
    return not name.startswith("/") and ".." not in parts and ":" not in parts[0]


def pick_latest(progress: list[Entry], look: Look | None) -> Entry | None:
    """Work from this copy first, if it is recent; then the same branch; then the newest."""
    if not progress:
        return None
    newest = progress[0]
    if look is None:
        return newest
    own = next((e for e in progress if e.id == look.note.entry_id), None)
    if own and newest.created_at - own.created_at < OWN_FIRST:
        return own
    return next((e for e in progress if e.branch == look.git.branch), newest)


def has_record(latest: Entry, look: Look, checkouts: list[Checkout]) -> bool:
    """Whether unfinished files beside this note would be known."""
    return latest.id == look.note.entry_id or any(
        c.session_id == latest.session_id or (c.author, c.device) == (latest.author, latest.device)
        for c in checkouts
    )


def who_is(copy: Checkout) -> str:
    who = [shorten(AGENTS.get(copy.agent, copy.agent)), copy.author]
    if copy.branch:
        who.append(f"branch {shorten(copy.branch)}")
    return one_line(", ".join(who))


def name_files(names: list[str], limit: int, more: int = 0) -> str:
    # The end of a long path says more than its start.
    short = [one_line(n) for n in names]
    short = [n if len(n) <= NAME else f"…{n[1 - NAME :]}" for n in short]
    text = listing(short, limit - len(" files"), more)
    return f"{text} files" if text.endswith(" more") else text


def seconds_ago(seconds: float) -> str:
    return age(datetime.now(timezone.utc) - timedelta(seconds=min(seconds, 10**9)))
