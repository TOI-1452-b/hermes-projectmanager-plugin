# Pm-ai-hub

Project management for [Hermes Agent](https://github.com/NousResearch/hermes-agent). You tell a CEO agent what you want to achieve. It proposes a project, a Project Manager agent runs it and gets employees when it needs them, and you decide what happens in one inbox.

- **You stay in charge.** A project, a plan and a finished result each need your approval.
- **Every project has its own folder.** A Project Manager reaches only that folder, unless you open another one.
- **You are asked rarely.** The CEO hires employees by itself. You hear about the plan, the result, and an employee that needs special access.
- **Work goes on by itself.** After you approve a plan, the Project Manager works turn by turn and asks when it needs you.

The plugin is called `pm-hub` in Hermes. It needs Hermes 1.1.1 or newer and has no dependencies of its own.

## Install

Back up your Hermes home first. If you already have another plugin named `pm-hub`, remove it: the two cannot share one Hermes home.

1. Run this where Hermes runs:

   ```bash
   hermes plugins install TOI-1452-b/hermes-projectmanager-plugin/pm-hub --enable
   ```

2. Open Hermes in the browser and reload the page.
3. Go to **Hermes Market → Plugins → Installed** and switch on **Pm-ai-hub**. In the classic layout this is **Capabilities → Plugins**. Each browser needs this once.

The sidebar now shows **Company · Inbox**, **Company · Projects** and **Company · Roles**.

## Start your first project

1. Open **Company · Projects** and click **Create the CEO**.
2. Click **Connect a vault** and follow the window. It supports 1Password and Bitwarden Secrets Manager (Bitwarden is not tested yet). No new project can start before this works.
3. Click **Talk to the CEO** and say what you want to achieve.
4. Open **Company · Inbox** and approve the proposal. This creates the project folder, the brief and the Project Manager, which can take a minute.
5. Approve the plan when it arrives in the inbox. The Project Manager starts to work.
6. Approve the result when it is handed in. The project is then finished.

Never type a password or token into a chat. The vault window shows where it belongs.

## The pages

| Page | What you do there |
|---|---|
| **Company · Inbox** | Approve, deny or answer what the agents ask |
| **Company · Projects** | Search and filter all projects, or switch to **Kanban** to follow the tasks of one. Open a project for its board, brief, files, requests and access |
| **Company · Roles** | See what each role may do |

## What the agents may do

| | CEO | Project Manager |
|---|---|---|
| Job | Turns your goals into projects and tracks them | Does the work of one project |
| Project folders | Reads all, changes none | Reads and writes its own |
| More access | Not possible | Asks you, one folder at a time. You can set an end date or revoke it |
| Shell and code | No | No |

These limits are checked before every tool call, also in subagents. Agents without a Pm-ai-hub role are not touched.

## Employees

When a project needs more hands, the Project Manager asks the CEO, and the CEO hires. From then on the Project Manager hands out the tasks and reviews them. Each employee belongs to one project and has one of three access modes:

| Mode | May do | Who decides |
|---|---|---|
| **Reader** | Read the project folder and its own tasks | The CEO |
| **Worker** | Also write in the folder, search the web, read pages, make documents and spreadsheets | The CEO |
| **Extended** | Also exactly one extra: send messages with one connected service, read one entry of the vault, or read the folder of another project | You, in the inbox |

Nobody has a shell or can run code. Employees cannot ask you anything: their questions go to the Project Manager.

You see the employees on the project page, and there you set how many a project may have (5) and how many work at the same time (3).

- **Employees need an open Hermes window to start a task.** With the browser closed, a running turn ends normally, and the next one waits.
- **A value from the vault is shown to the agent.** So it reaches your model provider and stays in that agent's chat.

## Good to know

- **Long work needs an open Hermes window after a restart.** Work goes on with the browser closed, but if Hermes itself restarts, it waits until somebody opens Hermes again.
- **Text files only.** Project Managers and employees write Markdown, HTML, CSV and similar, not PDF, Word or Excel.
- **The vault belongs to the default agent.** Project Managers cannot use it. An employee can read one entry when you approve it.
- **Keep approvals switched on in Hermes.** Without them, calls to connected services run without asking you.
- **A denial is an instruction, not a lock.** The folder limits are enforced, but a "no" to a question relies on the agent following it.

## Delete a project

Archive the project first. Then **Delete project** appears on its page and in the Archived list. The window shows what goes and what stays, offers all files as one download, and asks you to type the project's name.

This deletes the project's record, its folder, and the agents Pm-ai-hub created for it, with their chats and scheduled jobs. **There is no trash and no undo.** Other agents, other projects and files outside the folder stay. So does the log of tool calls, which can hold short pieces of what the agents wrote.

If a step fails, the project is marked **Deletion incomplete**. **Try again** goes on where it stopped.

## Update, switch off, remove

**Update** with the button in Hermes' plugin list. You can also use the terminal:

```bash
hermes plugins update pm-hub
```

Then reload the page and keep it open for about two minutes, while the CEO and the Project Managers get the current rules. A message tells you when they are done.

**Switch off** in the same place where you switched it on. The pages disappear. The default agent can keep its tools until Hermes restarts, and the CEO and Project Managers each have a switch of their own.

**Remove** it with:

```bash
hermes plugins remove pm-hub
```

Your data stays in the Hermes home, outside the plugin's own folder: the project files in `workspace/company/projects/`, the requests and settings in `plugin-data/pm-hub/`.

## Development

| Path | What it is |
|---|---|
| `pm-hub/registry.py` | The tools the agents can call |
| `pm-hub/wall.py` | The limits around each role |
| `pm-hub/staff.py` | Creating the agent of an employee, reading one entry of the vault |
| `pm-hub/roles/`, `pm-hub/skills/` | Role texts, role settings and playbooks |
| `pm-hub/dashboard/` | The server part: routes, storage, projects, vault |
| `pm-hub/desktop/plugin.js` | The pages, in plain JavaScript without a build step |
| `tests/` | The tests |
| [`docs/`](docs/) | Decisions, limits and what was tested, one file per ticket |

To run all tests, you need Node and the Hermes 1.1.1 source:

```bash
git clone --depth 1 --branch v1.1.1 https://github.com/NousResearch/hermes-agent.git .hermes-src
```

```bash
./test.sh
```

The script uses the Python inside the Hermes Mac app. Set `HERMES_PYTHON` and `HERMES_SITE` to use another one. It works in temporary folders and never touches `~/.hermes`.

Good places to start reading: [how a tool is added](docs/04-answers.md), [the folder limits](docs/07-answers.md) and [the full test run in a real browser](docs/11-acceptance.md).

## Licence

[MIT](LICENSE)
