"""How the work of a Project Manager stands: the goal it works towards and the state the owner sees.

Hermes keeps an agent working on a goal and stops by its own rules, but it tells a plugin neither. So the agent half
notes every turn, every sign of life and every verdict of Hermes' judge, and the state is read from these notes.

Standard library only, and no import of ``store``: both halves of the plugin load this file.
"""

import json
import re

# The next turn follows within seconds. This long without one means the work stopped.
GRACE_MS = 120_000
# After a restart Hermes gets this long to go on by itself.
RESTART_MS = 20_000
MAX_RECOVERIES = 3
# Hermes repeats the goal in every turn, and its judge reads only the first 2000 characters.
_GOAL_LIMIT = 4000

# Verdicts of the judge after which Hermes goes on. After every other one the work stands still.
GOES_ON = (None, "continue", "wait")
_WHY = {
    "done": "It thinks the work is done, but it has not handed in a result.",
    "stopped": "Its last turn was stopped.",
    "failed": "Its last turn failed. Open the chat to see the error.",
}


def goal(project: str, plan: str) -> str:
    """The approved plan as the text of a goal. One line, because Hermes reads "Files:" or "Done:" at the start of a
    line as a setting of the goal. The rule for the judge comes first."""
    plan = " ".join(plan.replace("@", "\uff20").split())
    text = (
        f'Work plan for the project "{project}". This goal is reached only when the finished work was handed in with '
        "submit_result. When a decision or an answer from the owner is missing, send it with ask_owner and end the "
        "turn: the goal is then blocked on the user, and it is not reached. The same is true while a new plan or a "
        "request for access waits for the owner. When employees do the open tasks and nothing is left for the Project "
        "Manager to do right now, it ends the turn and must wait a fixed period of 600 seconds before it can act again. "
        f"The approved plan: {plan}")
    return text if len(text) <= _GOAL_LIMIT else f"{text[:_GOAL_LIMIT]} … The full plan is in this chat."


def verdict(preview: object) -> dict | None:
    """What the judge decided, from the start of its reply as Hermes shows it to plugins. None when unreadable."""
    try:
        text = str(preview["assistant_message"]["content"])
    except (KeyError, TypeError):
        return None
    found = re.search(r'"verdict"\s*:\s*"(\w+)"', text)
    if not found:
        return None
    why = re.search(r'"reason"\s*:\s*("(?:[^"\\]|\\.)*")', text)
    seconds = re.search(r'"wait_for_seconds"\s*:\s*(\d+)', text)
    return {"verdict": found[1].lower(), "reason": json.loads(why[1], strict=False) if why else "",
            "seconds": int(seconds[1]) if seconds else 0}


def halted(row: dict, turns: int) -> bool:
    """Whether Hermes stopped the work by its own rules, so that only the owner can continue it."""
    return row["verdict"] not in GOES_ON or (row["verdict"] == "continue" and row["turns"] >= turns)


def state(row: dict, limits: dict, started: int, now: int) -> dict:
    """``row``: the notes, with the project's status and how many requests of the agent wait for the owner,
    and ``helped``: whether employees have open tasks.
    ``started``: when this gateway started. ``restart`` in the result: a restart cut the work off."""
    def is_(name: str, why: str = "", restart: bool = False) -> dict:
        return {"state": name, "why": why, "restart": restart}

    turns, quiet = limits["goal_turns"], now - row["last_activity"]
    before_restart = row["last_activity"] < started
    if row["status"] == "finished":
        return is_("done")
    if row["running"] and not before_restart:
        silent = limits["stalled_after_minutes"]
        if quiet < silent * 60_000:
            return is_("working")
        return is_("stalled", f"Nothing happened for more than {silent} minutes, although a turn is still running.")
    if row["waiting"]:
        return is_("waiting")
    if not row["running"] and row.get("helped") and row["verdict"] not in ("stopped", "failed"):
        # Its employees work. What they hand in starts its next turn.
        return is_("working", "Its employees are working.")
    if not row["running"] and halted(row, turns):
        if row["verdict"] == "continue":
            return is_("paused", f"It used all {turns} turns it may take without you.")
        return is_("paused", _WHY.get(row["verdict"]) or row["reason"] or "It cannot go on without you.")
    if not row["running"] and row["verdict"] == "wait" and now < (row["wait_until"] or 0) + GRACE_MS:
        return is_("working", row["reason"])
    if before_restart:
        if row["recoveries"] >= MAX_RECOVERIES:
            return is_("paused", "Hermes restarted several times during this work.")
        return is_("paused", "Hermes was restarted during the work.", restart=True)
    if quiet < GRACE_MS:
        return is_("working")
    return is_("paused", "Its last turn ended and no new one began.")
