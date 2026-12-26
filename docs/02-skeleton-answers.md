# 02 Skeleton: answers

Ticket VITA-229. Hermes v1.1.1 (`4f19896848cf`). Tested locally on 26 December 2026.

## Result

The skeleton works on a real local gateway: an agent calls `pm_ping` in a chat, the row is stored, and the open page shows it about 0.1 seconds later without a reload.

Run all tests with one command:

```bash
./test.sh
```

It runs `hermes plugins manifest --check`, `hermes plugins validate --require-sdk`, `hermes plugins doctor --ci`, the Python tests, the page tests, and a real gateway with three agents and a stand-in model. It uses temporary homes and never touches `~/.hermes`. It needs the v1.1.1 source in `.hermes-src` and prints the command to get it when it is missing.

How each part was checked:

| Part | Checked by |
|---|---|
| Tool, storage, REST route, login required, two agents sharing rows | `./test.sh` |
| Page and sidebar entry in both shells, refresh without a reload, a chat typed in the Webapp | By hand in a browser |
| A real language model choosing `pm_ping` by itself | Not checked, the local model is a stand-in |
| The page on the exact v1.1.1 Webapp build | Not checked, see below |

The gateway was v1.1.1, but the browser page came from the v1.0.6 build inside the installed Mac app. No v1.1.1 build was available without installing packages. The v1.1.1 source was read for the areas and functions the page uses. Check this again on the first real install.

## 1. Does the page half of a unified package load in the browser Webapp?

**Yes.** No separate install is needed. When the Webapp asks for its plugins, the server copies `plugins/pm-hub/desktop/` to `$HERMES_HOME/desktop-plugins/pm-hub/` and the browser loads it from there (`hermes_cli/desktop_plugin_halves.py`, `hermes_cli/web_routers/desktop_plugins.py`).

There are two switches, and both start off:

1. The agent half: `hermes plugins enable pm-hub`. This also opens the REST route.
2. The page half: **Hermes Market → Plugins → Installed → Pm-ai-hub** (classic: **Capabilities → Plugins**). It is remembered per browser, so each person switches it on once in each browser.

The desktop SDK guide says a remote server's `plugins/` folder does not provide a page half. That is about the native desktop app. The Webapp is served by that same server, so it works there.

## 2. Where must shared data live so every agent sees the same rows?

**In the root home:** `$HERMES_HOME/plugin-data/pm-hub/pm-hub.db`.

- Each named agent has its own home, `<root>/profiles/<name>`. The SDK's `data_dir` points there, so rows saved in it would be seen by that agent only.
- We start from the SDK's `profile_home` and go up to the root. Kanban shares its board through the root in the same way.
- `plugin-data/` survives plugin updates and removal. The plugin's own folder does not.

## 3. Is the pm_hub toolset available to every agent, and can it be switched per agent?

**Not to every agent automatically. Yes, it can be switched per agent.**

- A named agent loads tools only from its own `plugins/` folder. Enabling the plugin in its config is not enough. Each agent needs the plugin in its own folder and in its own `plugins.enabled`.
- `hermes -p <agent> plugins install …` does that. A link from the agent's `plugins/pm-hub` to the root copy also worked, and keeps one copy to update.
- Once the plugin is there, the toolset is on by default. Switch it with `hermes -p <agent> tools disable pm_hub` or `enable`. This is per channel as well: without `--platform` it changes the `cli` channel only.
- `hermes plugins enable` took effect in the running gateway without a restart. Tools appear in the next session.
- Hermes hides plugin tools behind `tool_search` and `tool_call`. The model sees `pm_ping` in a list and calls it through that bridge.

**The page depends on this too.** It asks the backend through the agent that is selected in the Webapp. If that agent does not have the plugin enabled, the route answers 404 and the page says it could not load or refresh. The page half needs only the root copy and that agent's `plugins.enabled`; the tool also needs the agent's own `plugins/` entry. (The root-copy case is from the plugin guide; our test agent had a link.)

With many agents, this means a rollout step for each one. That should be its own decision in a later ticket.

## 4. How does our sidebar entry look in each shell?

| | Redesign (default) | Classic |
|---|---|---|
| Place | Left rail, below Inbox, under a dividing line | Session sidebar, last row below Scheduled jobs |
| Look | Checkbox icon and the label "Pm-ai-hub" | Checklist icon and the label "Pm-ai-hub" |
| Active | Highlighted while our page is open | Highlighted while our page is open |

The same code serves both; Hermes decides the place. When the rail is collapsed, the redesign shows only the icon, with the label as a tooltip (from the SDK guide, not checked).

## 5. Can our page open at start?

**Yes, but only if the plugin does it itself.** Hermes has no start page setting that we found.

- A direct link or bookmark to `#/pm-hub` does not work on a fresh load. Hermes checks the address before plugins are loaded, takes it for a chat, finds none and goes to the start screen. This happened in both shells.
- A plugin can call `host.navigate('/pm-hub')` when it loads. Tried in a throwaway copy, it opened our page at start in both shells. It is not in the skeleton.
- If we build it, make it a setting, and only act when the app opens on the start screen, so it never pulls someone out of a chat.

## Can a plugin create an agent?

**Yes.** From source reading; not built or run.

The bundled Agents plugin calls the gateway method `profiles.create` from its page (`apps/desktop/src/plugins/hermes-bots/create-dialog.tsx`). It sends a name, description, instructions (`soul`), model, provider and an optional agent to clone from. It then calls `profiles.configure` for skills and toolsets, and installs the chosen plugins into the new agent.

Our page can do the same with `host.request('profiles.create', …)`. The Python SDK has no function for it: `services.profiles` only lists agents. So an agent-side tool could not create agents through the SDK alone. A new agent also does not get pm-hub by itself; it needs the step from question 3.

## How it is built

- **No `register(ctx)` anywhere.** The tool, the event and the REST services all come from `hermes_sdk`, and `validate --require-sdk` passes.
- **Refresh:** the tool sends the event `ping.added`, and the page reloads its list. A 15-second poll covers agents that run outside the gateway. We do not use `ctx.socket`, because Hermes refuses plugin sockets for every agent except the default one.
- **No packages needed.** The plugin has no dependencies of its own.

## Before installing

- Back up the Hermes home before installing.
- Two plugins named `pm-hub` cannot share one Hermes home.
- After replacing a different plugin that was also named `pm-hub`, restart the gateway. It keeps serving the old plugin's REST routes until then, and our page cannot load. Switching the plugin off and on does not help (reproduced locally on v1.1.1). A first install, with no earlier `pm-hub`, needs no restart.
