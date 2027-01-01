# 06 Project setup through the CEO: answers

Ticket VITA-231. Hermes v1.1.1 (`4f19896848cf`). Tested locally on 26 December 2026.

## How does a new agent get its role text, model and tools?

The page calls `profiles.create` with `name`, `description`, `soul` and `no_alias`. Hermes writes the soul to the agent's `SOUL.md` and copies the model settings of the default agent. It takes one to two seconds.

- An agent has all Hermes toolsets at first. Limiting them is ticket 07.
- The name Hermes shows for an agent is the `title` in its `hermes-bots` metadata. The page sets it with `profiles.configure`.
- Role texts are in `pm-hub/roles/`. The playbooks are skills in `pm-hub/skills/`. An agent loads them as `pm-hub:ceo` and `pm-hub:project-manager`.

## How does a new agent get this plugin?

Plugins are per agent. The setup links `profiles/<agent>/plugins/pm-hub` to the one installed copy, so there is one copy to update. Then the page calls `plugins.manage` (`toggle`, `enable`, `profile`). The order matters: without the link, the call answers "not installed".

**This is the slow step.** Hermes installs its own standard plugins for every new agent, which includes downloads, and the switch waits until that is done. In the browser check a project took 40 seconds from the approval. The page allows three minutes per step.

## How does an agent without an open chat get its first message?

`session.create` with `profile`, `title` and `cwd` makes the chat, `prompt.submit` with a `submission_id` sends the message. The Project Manager's chat starts in the project folder.

The CEO's welcome message works the same way: the page asks a new CEO to introduce itself, and its role text says with which words. Hermes has no greeting that a plugin could set for one agent.

## How is this kept apart from Hermes' own projects?

Hermes' projects are coding folders. Ours are called "Company Projects" in the sidebar, and the CEO's role text says that the two are different.

## Why does the page create the agent?

A tool or a REST route of a plugin has no public way to create an agent. Only a connected page can call `profiles.create`. (Since VITA-245 employees are created with Hermes' own command instead, see [15](15-answers.md). A project still needs the page.) So an approval outside the Webapp cannot create a project, as the ticket says.

## How does a failed step leave nothing behind?

1. `POST /setups` reserves the short name and the agent's name in the table `setups`.
2. The page creates the agent.
3. `POST /setups/{id}/files` links the plugin and creates the folder with `brief.md`.
4. The page switches the plugin on.
5. `POST /setups/{id}/finish` saves the project, the role and the approval in one database transaction.

Before step 5 there is no project and the proposal still waits. When a step fails, the page undoes the others and names the step that failed. The undo removes the folder only when nothing but the brief is in it, and the agent only when its role text is exactly the one the setup wrote.

When the window is closed in the middle, the row in `setups` stays. After about seven minutes the buttons come back, and pressing one cleans up first.

## Decisions

- **The CEO is a new agent named CEO** (decided by the owner). The default agent stays as it is.
- **Proposals, plans and results are decided only with the buttons in the inbox.** They change a project, so a "yes" typed in the chat does not count. The agent is told to point to the inbox.
- **A new version replaces the waiting one.** The owner never sees two plans for one project.
- **An archived project can only be read** by its Project Manager. The folder and the agent stay.

## Not solved here

The Project Manager is told to stay in its folder. Nothing blocks it yet. That is ticket 07.
