# Ticket 08: access grants

Read in the Hermes source at v1.1.1 and tested with `./test.sh`.

## How does a grant work?

1. A Project Manager calls `request_access(path, mode, reason)`, mode `read` or `read-write`. The request goes to the CEO Inbox with the real path of the folder, without links or `..`.
2. The owner approves it, with a last day if wanted. The row in the table `grants` then counts.
3. `wall.py` reads the grants on every call. So a grant, a revoke and an end date work from the next call on, also in a chat that is open.
4. The project page lists the open folders, each with Revoke.

A row in `grants` is never deleted. It keeps when the access was given, when it ends and when it was revoked, so it is also the log. The table `calls` has the request itself and every refused call.

## What does a grant never cover?

| Case | Why it stays closed |
|---|---|
| Hermes' home, except the company folder | config, keys, memory and the database of this plugin |
| a folder that has Hermes' home in it, such as its parent | a grant covers what is inside |
| `/proc`, `/sys`, `/dev` | they show the settings and keys of running programs |
| the same home under another path (a mount) | the folders themselves are compared, not only their names |
| links in an open folder that lead somewhere else | the real path is judged |

This is checked twice: when the agent asks, and again on every file call.

## Decisions

- **Only the Project Manager can ask.** The CEO cannot get more access, and no agent has a proposed role yet.
- **The owner sets the end date**, not the agent. The access ends at the end of that day, in the time zone of the owner's browser.
- **The owner sees one exact path.** Paths with line breaks or characters that change how text is shown are refused, and the agent's reason comes after the facts, on one line.
- **Files in an archived project are only read**, also by an agent with a grant to write there.
- **Hidden files and `node_modules` are not written** in an open folder either.

## Limits

- The agent gets no message about a revoke. Its next call is refused, and the refusal says why.
- What an agent already read stays in its chat after a revoke.
- The folder must exist when the agent asks.
