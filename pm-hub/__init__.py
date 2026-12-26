"""Pm-ai-hub, agent half: the tools an agent can call."""

import logging

from hermes_sdk import Plugin, ToolCall

from .dashboard import store

logger = logging.getLogger(__name__)

plugin = Plugin()


@plugin.tool(toolset="pm_hub", summary="Leave a ping on the Pm-ai-hub page")
def pm_ping(ctx: ToolCall) -> dict:
    """Leave a ping on the Pm-ai-hub page. Use it when the user asks you to ping the hub or to
    check that Pm-ai-hub works. It records which agent called, in which session, and when."""
    services = ctx.services
    row = store.add_ping(store.database(services.profile_home), services.profile, ctx.session_id)
    try:
        services.events.emit("ping.added", {"id": row["id"]})
    except RuntimeError:
        # The row is saved. Without the event the page finds it on its next poll.
        logger.debug("pm-hub: no event service here", exc_info=True)
    return {"ok": True, "ping": row}
