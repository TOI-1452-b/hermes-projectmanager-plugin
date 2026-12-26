# Ticket 07: roles and the folder wall

Read in the Hermes source at v1.1.1 and tested with `./test.sh`.

## How are tools switched off on every channel?

`agent.disabled_toolsets` in the agent's `config.yaml`. Hermes applies it last, for each channel. What Settings saves (`platform_toolsets.cli`) covers only one. The page sets it with the gateway call `cli.exec` (`hermes -p <agent> config set …`), because no other call reaches it.

`tests/test_channels.py` runs the same attack in a terminal chat, a Webapp chat, the API, a scheduled job and a subagent. For the 14 channels Hermes lists, it also checks which tools the setting leaves.

This setting is only the first wall. An agent does not see tools that are off, but somebody can change the setting.

## What is the second wall?

`wall.py`, a hook before every tool call. It does not depend on any setting.

1. **Tools**: a list of what is allowed. Everything else is refused, also a tool a later Hermes adds.
2. **Paths**: `tool.edit_args` turns the path into the one real path it means. `tool.before_call` then judges exactly that path.
3. **Leaving the company**: connected services (`mcp__…`, `connectors__…`) go to Hermes' approval, each call on its own.

When the hook fails, Hermes refuses the call. An agent without a role in Pm-ai-hub is not touched.

## Which ways around a path check exist?

| Way | Closed by |
|---|---|
| `..`, absolute paths, links, another agent's home | the real path is judged |
| `search_files` splits a path that does not exist at spaces and searches each part | the path must exist |
| `patch` can take a text with its own paths | only `path`, `old_string` and `new_string` are allowed |
| `device` and other extra arguments | arguments we do not know are refused |
| `vision_analyze` and the images of a subagent open local files | the same path check |
| `session_search` reads the chats of other agents | only its own chats |
| `manage_connections` can start a program | the tool is refused |
| `@file:` in the subject of a request, opened when the owner's answer is sent | the `@` in our message is made harmless |
| hidden files and `node_modules`, which other programs run or load | cannot be written |

## How does an existing agent get its role?

Each agent row keeps the version of the role it was set up with. When the page loads, agents with an older version get the current text and settings. The version also changes with every release of the plugin.

Hermes keeps the plugin's code in memory for each agent on its own. Switching the plugin off and on reloads it only for the agent that is selected. So after an update the page switches it off and on for each of our agents, and saves the new version only when Hermes confirms the reload. `tests/test_update.py` shows both: the wall is missing before, and present afterwards, also in a chat that was open.

While agents load the current code, the page shows a message that stays until all of them are done. One that fails is named, and the others still get their rules.

When the Role Hub opens, it also compares the settings themselves, puts back what was changed and tells the owner.

## Decisions

- **The two built-in roles are data in `roles/roles.json`**, proposed ones are rows in the table `roles`. The tools Hermes gives a role are the same for all of them.
- **A proposed role never gets more than the CEO**: no writing outside one project, and only `list_projects`, `get_project` and `ask_owner` of our tools.
- **The CEO may write in `company/`, but not in `company/projects/`.**

## Limits

- Without a shell, Project Managers write text files (Markdown, HTML, CSV). They cannot make PDF, Word or Excel files.
- When approvals are switched off in Hermes, calls to connected services run without a question.
- Hermes saves very long web results in the agent's home. The agent cannot open those files.
- No agent can be created with a proposed role yet. No ticket up to here asks for it.
- More folders come with `request_access`, see `08-answers.md`.
