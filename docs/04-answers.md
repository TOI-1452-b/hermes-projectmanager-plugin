# 04 Tool layer: answers

Ticket VITA-238. Hermes v1.1.1 (`4f19896848cf`). Tested locally on 26 December 2026.

## What the decision hook sees through `tool_search` and `tool_call`

**The real tool name and the real arguments, never the bridge.** Hermes opens the bridge call before it runs any hook (`agent/tool_executor.py`, `tools/calls.py`). Tried on a running gateway with a throwaway plugin and a stand-in model:

| Call | What `tool.before_call` got | Result |
|---|---|---|
| Our tool through `tool_call` | Our tool's name and arguments, and the right agent | Ran |
| The same, hook answers "block" | The same | Did not run, the agent read our message |
| Two tools in one `tool_call` | One event for each | The allowed one ran, the other was blocked |
| Hermes' own `read_file` | `read_file` with the path | Ran |
| `read_file` from inside `execute_code` | First `execute_code`, then `read_file` | Both seen |
| The hook itself crashes | The call | **Blocked** |
| Wrong or missing arguments | Nothing, Hermes refuses earlier | Did not run |

For the folder wall (VITA-232) this means the hook can be relied on for Hermes' file tools. Two limits:

- `execute_code` can also open files with plain Python, which no hook sees. It has to stay off, like the shell.
- A hook that hangs was not tried.

**The role check does not use the hook.** It runs inside our own tools, so it holds even where a hook would not run.

## Where must shared data live?

In the root home, `$HERMES_HOME/plugin-data/pm-hub/pm-hub.db`. See [02-skeleton-answers.md](02-skeleton-answers.md).

## Does one gateway process serve all agents?

**Yes.** Calls from two agents ran in the same process. But do not build on it: Hermes can also run agents in processes of their own, for example Kanban workers. The layer keeps nothing in memory and reads role and project from the database on every call, so a changed role applies to the next call.

## Does a subagent carry the parent's role?

**Yes.** Hermes reports the parent's agent name for a subagent, with a new session id. So it has the parent's role and project, and the log shows it under the parent's name. `./test.sh` checks this.

## How the layer works

Everything is in `pm-hub/registry.py`. On every call:

1. The agent's name comes from Hermes, its role and project from our database. An argument that claims a name or role is refused.
2. A log row is written. If that fails, the tool does not run.
3. The role is checked, then the project. A Project Manager asking for another project gets the same answer whether that project exists or not.
4. The handler runs, and the log row gets the outcome: `ok`, `refused` or `failed`.

The log is the table `calls`. It keeps the arguments in full and the first 2,000 characters of the result. Hermes refuses calls with wrong arguments before our code runs, so those are not in it.

## Adding a tool

Write the function and add one line to `TOOLS`. Then run `hermes plugins manifest pm-hub`: Hermes also wants the names in `plugin.yaml`, and this command writes them. `./test.sh` fails if it was forgotten.

## Which tools exist now

`pm_ping` (every agent), `list_projects` and `get_project` (CEO and Project Manager), `list_roles` (CEO). The others in the ticket's table come with the slice that gives them something to do.

`needs_owner` is stored per tool and shown by `list_roles`. No tool uses it yet; the approval itself comes with VITA-230.

## Does an update need a restart?

**For tools and hooks, no.** Version 0.1.0 was installed from git in a running gateway, then updated to 0.2.0 with `hermes plugins update pm-hub`. The new tools worked in the next chat of the same gateway, and the old ping was still there. A chat that is already open keeps its old tool list.

**Correction (tickets 05 and 06): it depends on where you update.** An update with `hermes plugins update` in the terminal reloads tools and hooks, but the plugin's REST routes belong to the web part, which keeps the old ones. After the update to 0.3.0 the agent could ask, but the CEO Inbox got a 404 until the restart. The web part loads the new routes at once when it does the activation itself (`POST /api/dashboard/agent-plugins/activate`, tried locally: 404 before, 200 after, without a restart). So update with the button in the Webapp. After an update in the terminal, restart Hermes.
