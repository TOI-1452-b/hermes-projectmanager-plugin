# Carried over from the first build

Ticket VITA-228. Source: the private repository `hermes-pm-hub-plugin`, branch `main`, commit `661fcd2` (pm-hub 1.0.0 and later changes). MIT licence, same owner.

This is reference material. Nothing here is loaded by the plugin, and the plugin tickets decide the behaviour.

| File | What it is |
|---|---|
| [what-worked-and-failed.md](what-worked-and-failed.md) | Lessons, so the same faults are not rebuilt |
| [roles/ceo.md](roles/ceo.md), [roles/ceo-guide.md](roles/ceo-guide.md) | Text and skill of the old "Chief of Staff" agent. Exact copies. |
| [roles/project-manager.md](roles/project-manager.md) | Text of the Project Manager agent. Exact copy. |
| [roles/roles.default.yaml](roles/roles.default.yaml) | Permissions per role. Exact copy. |
| [rules.md](rules.md) | What must go to the owner, and what no agent may do |
| [texts.md](texts.md) | Welcome, requests, refusals, empty states |
| [tools.json](tools.json), [tools.md](tools.md) | The 10 old tool definitions, and how they relate to the new list |
| [behaviour.md](behaviour.md) | What the old tests promised, without their code |

## Read this first: the names changed

| | First build | Now |
|---|---|---|
| The human | "CEO" or "owner" | Owner |
| The agent that sets up projects | "Chief of Staff" | CEO |
| The agent that runs one project | "Project manager" or "PM" | Project Manager |

In the copied files, **"CEO" means the human**. Do not paste a text into the plugin before changing that.

## Left out on purpose

Boards and swimlanes, connections and MCP servers, notifications, live sessions, vault code, the software developer, operations and reviewer agent texts, and all code. Hermes has some of it already, and the rest is not in the plugin tickets.

Test code was not copied either: it calls the old service layer and would not run here.
