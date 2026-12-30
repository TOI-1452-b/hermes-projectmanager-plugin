# 13 Tasks and the Kanban board: answers

Ticket VITA-243. Hermes v1.1.1 (`4f19896848cf`), read in the source.

## Can Hermes' own Kanban hold our tasks?

**Technically yes, but we use our own table.** Hermes can have one board per project, and all agents share the boards. These points speak against it:

| What we need | What Hermes' Kanban does |
|---|---|
| A Project Manager sees and changes only its own project | An agent with the Kanban tools can name any board (`board` in every tool, `tools/kanban_tools.py`). Only workers that Hermes starts itself are held to one board. Our role check would not run at all |
| A task is a note about work in the Project Manager's own chat | A task is an order: Hermes' dispatcher starts a separate worker for a card that is ready and has an agent (`hermes_cli/kanban_db_dispatch.py`). The step would be done twice |
| Five states | Eight columns. "Running" is set by Hermes only, together with a worker |
| A link to the request in the CEO Inbox | No field for it. We would need a table of our own anyway |
| Only `hermes_sdk` in Python | The SDK has events about Kanban, but no function to read or write a task |

So the tasks are in the table `tasks` of our database, behind the same check and log as every other tool. Hermes' Kanban tools stay switched off for our agents, as before.

## Which components does the page SDK offer?

| Need | SDK (`apps/desktop/src/sdk/index.ts`) | Used |
|---|---|---|
| Board, column, card | none; Hermes' Kanban page builds its own and does not share them | our own, with theme variables |
| Project picker | `Select` with its parts. `SelectItem` has a `hint` for the status | yes |
| List / Kanban switch | `SegmentedControl` | yes |
| Search bar, detail window | `SearchField`, `Dialog` | yes |
| Remember a choice per browser | `ctx.storage` | yes |

## How tasks work

- `create_task`, `update_task`, `review_task` and `list_tasks` are for the Project Manager and its own project. The CEO can read all tasks, and decides only about tasks that wait for the CEO.
- A task can be created only after a plan was approved. Creating one that is open with the same title gives the open one, so a repeated turn makes no copies.
- **Waiting for you** needs an open request. The tool links the latest one; with several open requests the agent can name one. Without an open request the call is refused.
- When the owner answers, the task goes back to In progress by itself, so the column never shows something that no longer waits. An approved result sets its task to Done.
- When a newer plan or result replaces a waiting one, the task follows to the new request.
- The notes and reviews of a task are in its own row. News about tasks are in `task_news`, which is emptied by itself when its project is deleted.

## The review

Added to the ticket on 30 December 2026.

- **Who reviews**: the Project Manager reviews the tasks of other agents. Its own tasks go straight to Done. An agent whose project has a Project Manager cannot set its task to Done, and cannot take it out of the review.
- **The limit**: after two times Send back, the plugin turns the next one into a question to the CEO. This does not depend on the agent.
- **The CEO** approves or sends back. With `ask_owner` and the number of the task it asks the owner. The task is then in Waiting for you, and after the answer it is with the CEO again.
- **`review_task` has a third decision**, `ask_ceo`, for a Project Manager that is unsure.
- **How agents hear about it**: the plugin adds the news to the agent's next turn. When the agent has to act and is not at work, the page starts that turn. An approval starts nothing: the CEO reads it the next time it works. It costs no model call and no inbox line.
- **Limit**: only an open Hermes window can start a turn, as after a restart ([10-answers.md](10-answers.md), question 3). With the browser closed, a review waits.
- **No agent uses this yet.** There is no hiring and no way to give a task to another agent; both are later tickets. A new role can already get `update_task` and `list_tasks`.

## Agents and projects that already exist

- The role text of the Project Manager and the CEO changed, so the page updates existing agents by itself, as after every update (see [10-answers.md](10-answers.md)).
- A running project has no tasks and works as before. Its board says that there are none yet. The playbook tells the Project Manager to create tasks for the steps that are left.
- A chat that is already open can keep its old tool list ([04-answers.md](04-answers.md)). Then the tasks start with its next chat.

## Page

- The board reads `GET /projects/{slug}/tasks` every 5 seconds and at once after the events `projects.changed` and `requests.changed`.
- Paths in titles, descriptions and notes are cut to the name at their end, as in the project list.
- The first project shown is chosen once per visit, so the board does not jump to another project while somebody looks at it.
