# 05 ask_owner and CEO Inbox: answers

Ticket VITA-230. Hermes v1.1.1 (`4f19896848cf`). Tested locally on 26 December 2026.

## How does a page send a message into an existing session? Does it work for a closed one?

**With `host.request('prompt.submit', { session_id, profile, text, submission_id })`. Yes, it works for a closed session.** The app's own client opens the session on its connection first when needed. `profile` must be the agent the session belongs to.

Tried on a running gateway with a stand-in model:

| Session | What happened |
|---|---|
| Closed | The agent got the message and went on |
| Busy | The message waited and ran as the next turn, nothing was interrupted |
| Of another agent | Worked |
| After a gateway restart | Worked |
| Same `submission_id` sent twice | The agent got it once |

The plugin's Python side cannot do this for every session: its `inject_message` only finds sessions that are already live. So the page sends the answer.

## What does `emit_to_session` reach?

Only windows that show that session. An owner on the inbox page would get nothing. We use `events.emit`, which reaches every open window. The page also polls every 5 seconds, and the sidebar count every 15 seconds.

## Way A or way B for the answer?

**A, for approvals too.** B does not fit an inbox:

- Hermes offers a plugin's approval presenter only for shell commands and code, not for tool calls (`approval/gate.py`, `transport=False` for actions). In the trial our presenter was never asked.
- The waiting call ends after `approvals.timeout`, 5 minutes by default, and then counts as "no". An owner may answer hours later.

## How it works

1. `ask_owner` stores the request and tells the agent to stop and wait. Asking the same again while it is open gives the same request.
2. **Approve** or **Deny** is saved first, then sent into the session. If sending fails, "Send again" appears under With PM. It never runs twice.
3. A hook at the start of a turn (`turn.before_start`) sees the answer arrive. A hook at its end (`turn.end`) sets the request to Done. After a crash or a stop it stays With PM.
4. **A written reply is what the owner types in the chat itself.** It counts only when it comes from an app window, so a scheduled job, another agent or a background result never answers a request. The agent is told that a reply is an approval only if it clearly says yes.
5. Agents with a role get a short rule in their prompt: ask before anything they may not decide alone. Other agents' prompts do not change.

## Limits

- Any message the owner types in a chat with an open request counts as the reply to it, also an unrelated one. The agent is told to ask again if something is still undecided.
- A reply sent through a messaging app (Telegram and so on) reaches the agent but does not close the request, because Hermes does not name a client there.
- An approval is an instruction the agent follows, not a lock. Nothing technical stops an agent that ignores a denial. The tools of later tickets can check for an approval before they act.
- An agent with a shell on the server could call the REST route itself. The folder wall (VITA-232) has to close this.
- A subagent cannot ask. It is told to hand the question to the agent that started it.
