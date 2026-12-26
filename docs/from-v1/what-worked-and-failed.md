# What worked and what failed in the first build

From its changelog, hook study, security notes and tickets, and from the newest branch (a `hermes_sdk` version, never merged). Tested by its author on Hermes v1.0.6; **nothing here was checked again on v1.1.1**.

## Worked

- **The check runs outside the prompt.** The role text only guides. A hook before every tool call decides from the tool, its arguments, the agent and the database. Talking an agent into something does not help.
- **Refuse when unsure.** Unknown tools and errors were refused.
- **An approval for exactly one request**, once, for 24 hours. See [rules.md](rules.md).
- **Agents could only ask**, never grant.
- **A central database in the Hermes root**, so all agents see the same data.
- **Tests with a scripted model** in a throwaway Hermes: fast, free and repeatable.
- **Separate tools per agent** as a second wall behind the hook.

## Failed, or had to be fixed

| Fault | What to do now |
|---|---|
| Switching a tool off with `tools disable` changed only the `cli` channel. The same agent kept its shell in a gateway chat. | Switch off for every channel and test each. The old fix was `agent.disabled_toolsets`, which worked everywhere. |
| An agent without the plugin had no check at all | Install and enable the plugin when creating an agent, and verify it |
| The plugin in an agent's own folder never got updates | One root copy with links, see [02-skeleton-answers.md](../02-skeleton-answers.md) |
| Backend calls ran as the selected agent and saw only that agent's settings | Always start from the root home |
| Parallel requests shared one database connection and mixed up rows | One connection per call, as our store does |
| An internal error told the agent "your role does not allow this" | Refusals name the real reason |
| Approving one agent's request gave the same to others in the grant | Give exactly what was asked, to the agent that asked |
| A slow page: about 17 seconds until connections showed | Show stored data first |
| A new role permission did not switch on the matching Hermes tools | Update both together |
| New installs started in a "dry run" that blocked nothing | Decide on purpose whether the wall is on from the start |
| Fixed brand colours looked wrong in the redesign | Theme variables only |
| Vault access was stored as plain text in Hermes' `.env` | The plugin never takes the vault token (VITA-234) |

## Too much

It grew to about 38,000 lines with tests and docs: boards, connections, notifications, live sessions, sandboxed servers. The page alone had 9,000 lines. Much of it repeated Hermes or was not needed for the core.

## Limits of Hermes itself

- Code execution cannot be held inside a folder by checking its text. It counted as a shell.
- All agents run as the same system user. The wall is the hook, not file permissions.
- A human in the shell can bypass everything.
- "Talk only to the Project Manager" was a rule of the page, not a hard one.

## A first hint for VITA-238

The old hook study says that a call through `tool_call` reached the older `pre_tool_call` hook with the **real tool name and arguments**. That was v1.0.6 and the old hook style, so ticket 04 must test it again with the SDK hook on v1.1.1.
