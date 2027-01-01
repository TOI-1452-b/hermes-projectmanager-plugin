# 15 Employees: answers

Ticket VITA-245. Hermes v1.1.1. Read in the source and tried on a real local gateway in a throwaway home, with a stand-in for the model.

## 1. Can an agent's tool create an agent, without the page?

**Yes. So the CEO hires without a click from the owner.** The Python SDK has no function for it, but Hermes' own command does it: `hermes profile create`, then `hermes config set` and `hermes plugins enable`. The tool `hire_employee` runs these. No page and no restart is needed. The new agent had its tools at once.

One hire took 72 to 96 seconds in the trials. Hermes' pages still answered within a second meanwhile. The tool may take seven minutes.

The new agent gets the model settings and the `.env` of the default agent, as with the button in Hermes. Keys for channels like Telegram are left out by Hermes.

When a step fails, the agent and its record are removed again. If Hermes is stopped in the middle, the next hire for the project cleans up. Only an agent with our mark in its description is removed.

## 2. How do the limits reach a new agent on every channel?

Two ways, as for the Project Manager:

| Limit | Where | Counts for |
|---|---|---|
| Tools switched off | `agent.disabled_toolsets` in the agent's own settings | Every channel. The model does not even see them |
| The wall | Our hook before every tool call. It reads the mode from the plugin's database each time | Every channel and every subagent |

The record with the mode is written **before** the agent is created, so there is no moment without limits. A change of the mode or a release counts from the next tool call on. The list of switched-off tools and the role text follow when a Hermes page is open.

An agent cannot change its mode: the database and all Hermes homes are outside its folder, no tool of its own does it, and it has no shell.

## 3. How does an agent with no open chat learn about a task?

It gets a line in the table `task_news`. An open Hermes page looks there and starts the agent. An employee that never worked gets its first chat this way. Two windows cannot both start it: the server lets only one.

**With no Hermes page open, nobody is started.** A running turn ends normally, the next one waits. The SDK has no way to start another agent's turn from the server.

When an employee stops before its task is finished, or a restart cuts it off, its Project Manager hears about it.

## 4. How many agents can work at once?

Hermes itself set no limit in the trial: six worked at the same time. Its `max_concurrent_sessions` is empty by default. What the model provider allows was not measured. So the limit is ours: three per project, set by the owner. The server only hands out as many starts as there are free places. An employee counts as working while Hermes has a running turn for it.

## 5. Decisions

- **Extended is one yes for one employee with exactly these values.** Another name, job or extra asks again.
- **A mode down counts at once,** a mode up to Extended only after the owner's yes.
- **Released employees** can use no tool at all. Their open tasks go back to To do and to the Project Manager. Their chat stays until the project is deleted. The place becomes free.
- **Two failed reviews** are counted for the employee that has the task. A new one starts at zero.
- **A question** of an employee is a note on its task. The Project Manager answers with `assign_task`.
- The Project Manager may still write in its folder. That it leaves the results to its employees is an instruction, not a lock.
- When another project is deleted that an Extended employee could read, the employee becomes a Worker.
- The history of a project's employees goes with the project.

## 6. The three extras

| Extra | How it works | Limit |
|---|---|---|
| Send messages | Opens the tools of **one** connected service | Hermes has no sending tool of its own. The owner connects the service for this agent in Hermes. Each call still asks the owner, because such a service can do more than send |
| Read one vault entry | Our tool asks `op` or `bws` for exactly this entry. The result is not in our log | The value is in the agent's chat and goes to the model provider. It needs the usual token names. Agents get their `.env` when they are created, so after a new token this stops working for them |
| Read another project | The wall opens that folder for reading | None known |

## 7. Limits

- Documents are Markdown or HTML, spreadsheets are CSV. Word, Excel and PDF need code.
- `session_turn_leases` in the agent's `state.db` is not part of the SDK. Check it again after a Hermes update. When it cannot be read, the employee counts as working and is not started.

## 8. Tests

`tests/test_employees.py` checks the decisions without a gateway. `tests/test_employee_channels.py` attacks as Reader and as Worker in the terminal, a subagent, the web app, the API and a scheduled job. `tests/test_hiring.py` runs a real hire up to the approved task and the release, without one question to the owner.

**Not tested:** a real model, a real vault, a real connected service, and the pages in a real browser.
