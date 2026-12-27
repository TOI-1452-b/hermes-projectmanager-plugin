"""Take notes while a Project Manager works on its approved plan, so the owner sees how it stands.

Hermes keeps the agent working (a "goal") and does not tell plugins when it stops. These hooks note each turn, each
sign of life and what Hermes' judge said. ``dashboard/work.py`` reads the state from the notes.
"""

import logging
import time

from hermes_sdk import HookContext, Plugin, model, tool, turn
from hermes_sdk.hooks import ApiReceived, AuxFinished, ToolFinished, ToolStarted, TurnEnded, TurnInput

from .dashboard import roles, store
from .dashboard import work as rules

logger = logging.getLogger(__name__)

# These hooks run for every tool and model call of every agent, so each agent writes at most this often.
_EVERY_S = 30
_next_note: dict[tuple[str, str], float] = {}


def register(plugin: Plugin) -> None:
    plugin.on(turn.before_start)(turn_starts)
    plugin.on(turn.end)(turn_ends)
    plugin.on(model.auxiliary.finished)(judged)
    plugin.on(tool.started)(tool_starts)
    plugin.on(tool.finished)(tool_ends)
    plugin.on(model.request.finished)(model_answered)


def _work(ctx: HookContext) -> dict | None:
    path = store.database(ctx.services.profile_home)
    return store.find_work(path, ctx.services.profile) if path.exists() else None


def _work_here(ctx: HookContext, session_id: str | None) -> dict | None:
    """The agent's work, when this turn is in the chat where it happens."""
    if not session_id or ctx.session.in_delegated_child() or ctx.session.fork_origin:
        return None
    row = _work(ctx)
    if row and row["session_id"] != session_id and row["session_id"] not in ctx.services.sessions.lineage(session_id):
        return None
    return row


def turn_starts(ctx: HookContext, event: TurnInput) -> None:
    row = _work_here(ctx, event.session_id)
    if row is None:
        return
    cut_off = row["last_activity"] < store.STARTED and (
        row["running"] or not rules.halted(row, roles.BUILT_IN[roles.PROJECT_MANAGER]["goal_turns"]))
    if store.work_turn_starts(store.database(ctx.services.profile_home), row["agent"], event.session_id,
                              bool(cut_off)):
        _announce(ctx, "requests.changed")
    _announce(ctx, "projects.changed")


def turn_ends(ctx: HookContext, event: TurnEnded) -> None:
    row = _work_here(ctx, event.session_id)
    if row is None:
        return
    # A shutdown of Hermes is no stop by the owner. The work goes on after the restart.
    stopped = event.interrupted and "shutdown" not in str(event.turn_exit_reason)
    ending = "failed" if event.failed else "stopped" if stopped else None
    completed = bool(event.completed) and ending is None
    store.work_turn_ends(store.database(ctx.services.profile_home), row["agent"], event.session_id, completed, ending)
    _announce(ctx, "projects.changed")


def judged(ctx: HookContext, event: AuxFinished) -> None:
    """Hermes names no chat here. The agent has one chat with a goal: the one with its work."""
    if event.aux_task != "goal_judge" or event.error:
        return
    found = rules.verdict(event.response_preview)
    if found and _work(ctx) and store.judge_work(
            store.database(ctx.services.profile_home), ctx.services.profile, found["verdict"], found["reason"],
            found["seconds"]):
        _announce(ctx, "projects.changed")


# Hermes checks the type of the event, so there is one function for each.
def tool_starts(ctx: HookContext, event: ToolStarted) -> None:
    _sign_of_life(ctx)


def tool_ends(ctx: HookContext, event: ToolFinished) -> None:
    _sign_of_life(ctx)


def model_answered(ctx: HookContext, event: ApiReceived) -> None:
    _sign_of_life(ctx)


def _sign_of_life(ctx: HookContext) -> None:
    key, now = (str(ctx.services.profile_home), ctx.services.profile), time.monotonic()
    if now < _next_note.get(key, 0):
        return
    _next_note[key] = now + _EVERY_S
    if _work(ctx) and store.touch_work(store.database(ctx.services.profile_home), ctx.services.profile):
        _announce(ctx, "requests.changed")


def _announce(ctx: HookContext, event: str) -> None:
    try:
        ctx.services.events.emit(event, {})
    except RuntimeError:
        logger.debug("pm-hub: no event service here", exc_info=True)
