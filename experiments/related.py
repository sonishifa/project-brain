"""Does an agent start with the old decision that its next step touches?

Twelve decisions are hidden under 500 newer ones. For each, a note names a next
step that touches it, and a new agent reads the memory. The pairs were written
before the feature was. In the last three, the step and the decision share no
words, so matching words can't find them.
"""

import lib

PAIRS = [
    ("Add a page where students upload their college ID card.",
     "Uploaded files may not be larger than 2 MB, because the free host has little space."),
    ("Write the refund button for the payment page.",
     "Refunds are approved by the treasurer, except when an event is cancelled."),
    ("Export the list of participants for the quiz.",
     "Exports never include phone numbers."),
    ("Send a reminder email the day before each event.",
     "Emails go out between 9 in the morning and 8 in the evening only."),
    ("Show how many seats are left on the event page.",
     "Keep five seats of every event for walk-in guests, and don't show them online."),
    ("Let an organiser change the time of an event.",
     "After registration opens, only the head organiser may move an event."),
    ("Add a waitlist for events that are full.",
     "The waitlist is first come, first served, but hostel students go last for late events."),
    ("Create certificates as PDF files.",
     "Certificates use the name on the college record, not the one typed in the form."),
    ("Add a search box to the admin page.",
     "The admin page must work without JavaScript on the old lab computers."),
    ("Store login sessions.",
     "Nobody signs in with a password. Use the college's Google accounts."),
    ("Make a leaderboard for the coding contest.",
     "Never display marks of individual students in public."),
    ("Speed up the home page.",
     "Images are served by the college CDN and must not be bundled."),
]  # fmt: skip
NEWER = 500
AREAS = ["colours", "emails", "exports", "logging", "fees", "forms", "dates", "errors"]


def main() -> None:
    args = lib.arguments(__doc__).parse_args()
    brain = args.brain.absolute()
    with lib.server(brain) as (url, base):
        folder, home = base / "app", base / "home"
        folder.mkdir()
        lib.run(["git", "init", "-q"], folder, home)
        lib.run(
            [brain, "init", "--server", url, "--me", "Asha", "--setup-key", lib.SETUP_KEY],
            folder,
            home,
        )
        agent = lib.Agent(brain, folder, home)
        for number, (_, choice) in enumerate(PAIRS):
            agent.call("record_decision", topic=f"rule {number}", choice=choice, why="Agreed.")
        for n in range(NEWER):
            area = AREAS[n % len(AREAS)]
            choice = f"Use option {'ABCD'[n % 4]} for the {area} on page {n} of the event app."
            agent.call("record_decision", topic=f"{area} {n}", choice=choice, why="Agreed.")
        runs = []
        for step, choice in PAIRS:
            agent.call("save_progress", done="The last step works.", next=step)
            brief = agent.call("get_context")
            runs.append({"next_step": step, "decision": choice, "shown_whole": choice in brief})
        agent.close()
    first, last = runs[:-3], runs[-3:]
    summary = {
        "decisions_shown": f"{sum(r['shown_whole'] for r in first)} of {len(first)}",
        "decisions_shown_without_shared_words": f"{sum(r['shown_whole'] for r in last)} of 3",
    }
    lib.write_results("related", args, summary, runs)


if __name__ == "__main__":
    main()
