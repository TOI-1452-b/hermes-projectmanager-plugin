# 14 Deleting a project: answers

Ticket VITA-244. Hermes v1.1.1. Read in the source and tried on a real local gateway in a throwaway home.

## 1. How does Hermes delete an agent, and may the page do it?

Yes. Hermes' own Agents view calls `DELETE /api/profiles/{name}`. Plugins have the same call as `host.deleteProfile(name)`. It refuses the default agent. The Python SDK has no such function, so only the page can do it.

Hermes stops the agent's gateway, then removes its whole folder: settings, keys, memory, chats, scheduled jobs and channel settings. It notes the name in `profiles/.deleted/`, first as `incomplete`, then as `deleted`. The plugin itself stays: the agent only had a link to it.

**Hermes gives no warning when the agent is working.** In the trial an agent was deleted in the middle of a turn. So the plugin checks this itself.

## 2. What is left afterwards?

- The agent is gone from the list, and so are its chats and finished scheduled runs. They lived in its own folder. Checked through the API, not in the browser.
- Its name can still be found in Hermes' own log files.

## 3. Is the record of who created an agent reliable?

Yes, for agents that the plugin created: up to version 0.8.4 only a finished setup ever wrote a row. A new column `created_here` keeps this true when an agent gets its role in another way.

The record holds only a name, and Hermes has no other id for an agent. Somebody could delete an agent and make a new one with the same name. So the plugin also looks for the agent's main chat, or, when there is none, for the project's folder in its role text. **When it is not certain, the agent stays.**

## 4. How does the plugin see running work?

| What | Where |
|---|---|
| Running turn | A row in `session_turn_leases` in the agent's `state.db`. Hermes renews it every minute. After a crash it can stay for five minutes |
| Goal | `goal:<session>` in `state_meta`, with the status `active` or `paused` |
| Scheduled jobs | `cron/jobs.json` of the agent |
| Channels | `platforms` in the agent's `config.yaml`, and `gateway_state.json` |

`session.active_list` is no use: it was empty while a turn was running.

These files are not part of the plugin SDK. The plugin only reads them. **Check them again after a Hermes update.** When they cannot be read, nothing is deleted.

## 5. Who does what

The server decides everything. The page calls it again and again. Each time the server does what it can and names the one thing only the page can do: stop goals and jobs, or delete one agent. Then it looks for itself whether that worked.

Every step is saved. After a failure or a closed page the next try goes on from there.

## 6. Decisions

- The log of tool calls stays, and the window says so. It holds the beginning of what was sent and returned.
- The approved proposal stays: it belongs to the CEO, not to the project.
- An agent that stays loses its role, and with it the limits of Pm-ai-hub. The window says so.
- After a deletion has begun, the project cannot be reopened.
- A project folder that is a link, or lies behind one, is refused. Links inside it are removed, what they point to stays, and they are not in the download.
- An agent that was not in the list the owner saw stops the deletion.
- One line stays in the table `deletions`: name, dates, number of files and agents. No page shows it.

## 7. Limits

When a Project Manager is the selected agent, Hermes runs the plugin in that agent's own Python environment. In a trial `yaml` was missing there. The plugin needs it to recognise a renamed agent, so it then refuses to delete and asks to select the default agent.

Hermes ends every request to a plugin after 60 seconds. Packing 200 MB took 5 seconds in a trial, so a folder of about 2 GB can be too large to download in the window. The window then shows an error and nothing is deleted.
