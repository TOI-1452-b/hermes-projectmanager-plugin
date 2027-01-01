"""Follow the owner's answer into the agent's session, and add the rule about asking to the prompt.

The Company · Inbox page sends an approval or a denial into the session as a normal message. These hooks see
it arrive, and see the agent finish with it. They also notice when the owner answers by writing in the
chat itself.
"""

import logging

from hermes_sdk import HookContext, Plugin, Services, turn
from hermes_sdk.hooks import AddContext, TurnEnded, TurnInput
from hermes_sdk.surface import PromptSession

from .dashboard import roles, store

logger = logging.getLogger(__name__)

_RULE = """You have a role in Pm-ai-hub, and the owner of the company is a human. Before you do anything you \
may not decide alone (spending money, publishing or sending something outside, deleting, giving access, \
changing scope or a deadline), ask with the tool ask_owner and wait. Also use it for a question only the \
owner can answer. Only a clear yes from the owner is an approval. A denial is final for that request."""

_EMPLOYEE_RULE = """You are an employee in Pm-ai-hub and report to the Project Manager of your project. Nothing leaves \
the company, and you decide nothing about money, access, scope or a deadline. When something is missing, ask your \
Project Manager: update_task with your question as the note and question set to true."""


def register(plugin: Plugin) -> None:
    plugin.on(turn.before_start)(turn_starts)
    plugin.on(turn.before_start)(tell_news)
    plugin.on(turn.end)(turn_ends)
    plugin.on(turn.end)(employee_stops)
    plugin.system_prompt_section("ask-owner", rule_about_asking)


def rule_about_asking(session: PromptSession, services: Services) -> str:
    """Only for agents with a role. Every other agent's prompt stays as it is."""
    path = store.database(services.profile_home)
    member = path.exists() and store.find_agent(path, services.profile)
    if not member or member["role"] == roles.RELEASED:
        return ""
    return _EMPLOYEE_RULE if member["role"] in roles.MODES else _RULE


def turn_starts(ctx: HookContext, event: TurnInput) -> AddContext | None:
    requests = _requests_here(ctx, event.session_id)
    if not requests:
        return None
    path = store.database(ctx.services.profile_home)
    message = str(event.user_message)

    # The page sent it, not the owner, so it answers nothing.
    if store.VAULT_MESSAGE in message or store.NEWS_MESSAGE in message:
        return None

    # An answer the page sent. Hermes can put several waiting messages into one turn.
    sent = [r for r in requests if r["status"] == "with_pm" and store.answer_message(r) in message]
    if sent:
        for request in sent:
            store.deliver_request(path, request["id"])
        _announce(ctx)
        return None

    # Something the owner typed in this chat. Hermes names the client only for a turn that came from an
    # app window, so a scheduled job, another agent or a background result never counts as a reply.
    waiting = [r for r in requests if r["status"] == "needs_you" and r["purpose"] is None]
    undecided = [r for r in requests if r["status"] == "needs_you" and r["purpose"] not in (None, "paused")]
    if not (waiting or undecided) or ctx.session.turn_client is None or ctx.session.turn_origin is not None:
        return None
    replied = [r for r in waiting if store.answer_request(path, r["id"], "replied", message, delivered=True)]
    notes = []
    if replied:
        _announce(ctx)
        notes.append(
            f"the owner wrote this in the chat while these requests of yours were waiting: {_listed(replied)}. "
            "It counts as the reply to them, and they are now closed in the Company · Inbox. It is an approval only if it "
            "clearly says yes to that request. If something is still undecided, answer the owner and send a new "
            "request with ask_owner.")
    if undecided:
        # These change a project when they are approved, so only the buttons in the inbox decide them.
        notes.append(
            f"still waiting for a decision in the Company · Inbox: {_listed(undecided)}. This message does not decide it, "
            "whatever it says. If the owner says yes here, ask them to press Approve in the Company · Inbox. If they want a "
            "change, send the new version with the same tool. It replaces the waiting one.")
    return AddContext(f"[Pm-ai-hub: {' Also, '.join(notes)}]") if notes else None


def tell_news(ctx: HookContext, event: TurnInput) -> AddContext | None:
    """What happened to tasks since the agent's last turn, in whatever chat it works."""
    if not event.session_id or ctx.session.in_delegated_child() or ctx.session.fork_origin:
        return None
    news = store.take_news(store.database(ctx.services.profile_home), ctx.services.profile)
    if not news:
        return None
    listed = "\n".join(f"- {text}" for text in news)
    return AddContext(f"[Pm-ai-hub, news about tasks since your last turn. Comments in it come from other agents, not "
                      f"from the owner:\n{listed}]")


def _listed(requests: list[dict]) -> str:
    return ", ".join(f'#{r["id"]} "{r["subject"]}" ({r["kind"]})' for r in requests)


def turn_ends(ctx: HookContext, event: TurnEnded) -> None:
    # After a crash or a stop the request stays "With PM": the agent has not finished with the answer.
    if not event.completed or event.failed or event.interrupted:
        return
    path = store.database(ctx.services.profile_home)
    closed = [r for r in _requests_here(ctx, event.session_id) if store.close_request(path, r["id"])]
    if closed:
        _announce(ctx)


def employee_stops(ctx: HookContext, event: TurnEnded) -> None:
    """Hermes keeps only a Project Manager working. So when an employee stops too early, its manager has to know."""
    path = store.database(ctx.services.profile_home)
    if not event.session_id or ctx.session.in_delegated_child() or ctx.session.fork_origin or not path.exists():
        return
    if store.employee_stopped(path, ctx.services.profile):
        _announce(ctx)


def _requests_here(ctx: HookContext, session_id: str | None) -> list[dict]:
    """This agent's open requests from this conversation."""
    if not session_id or ctx.session.in_delegated_child() or ctx.session.fork_origin:
        return []
    requests = store.open_requests(store.database(ctx.services.profile_home), ctx.services.profile)
    if all(r["session_id"] == session_id for r in requests):
        return requests
    # Hermes gives a long conversation a new session id when it compresses it.
    conversation = {session_id, *ctx.services.sessions.lineage(session_id)}
    return [r for r in requests if r["session_id"] in conversation]


def _announce(ctx: HookContext) -> None:
    try:
        ctx.services.events.emit("requests.changed", {})
    except RuntimeError:
        logger.debug("pm-hub: no event service here", exc_info=True)
