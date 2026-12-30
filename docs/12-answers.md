# Ticket 12: the sidebar and the test page

Ticket VITA-242. Read in the Hermes source at v1.1.1. Paths are below `apps/desktop/src/` unless they say otherwise.

## Can a plugin add a group heading or its own section to the sidebar?

**No, in neither shell.** Only the shared prefix is possible.

- An entry in `SIDEBAR_NAV_AREA` has an icon name, a label, a path and a tier, nothing else (`app/routes.ts`, `SidebarNavContribution`). Without a label or a path Hermes leaves it out. So each one is a button that opens a page.
- Classic draws all entries as one list (`app/chat/sidebar/index.tsx`). The redesign draws two lists with a line between them: its own entries, then those of plugins (`app/chat/sidebar/simplified-global-nav.tsx`). Neither draws a heading or anything else from a plugin there.
- `SIDEBAR_NAV_PREFS_AREA` knows only `hide` and `order` (`store/sidebar-nav.ts`).
- The other sidebar area, `sidebar.profileGroup.header`, belongs to the groups in the chat list (`app/routes.ts`).

**There is no place for "Pm-ai-hub" either.** The tooltip is the label: in classic (`app/chat/sidebar/index.tsx`), and in the redesign, which shows it only while the rail is collapsed (`RailButton` in `simplified-global-nav.tsx`).

An entry "Company" that only looks like a heading would be a button with an icon that opens a page, so we do not build one. Changing Hermes' page from outside is no option either.

## What sets the position of our entries?

**`order` on the entry.** Hermes sorts the entries of all plugins by it, lowest first. One without `order` counts as 0, and equal ones stay in the order they came (`contrib/registry.ts`, `getArea`).

Both shells put the entries of plugins after Hermes' own (`app/chat/sidebar/nav-items.tsx`, `simplified-global-nav.tsx`). So `order` never moves an entry of Hermes, however low it is.

`SIDEBAR_NAV_PREFS_AREA` does the opposite: what it names goes to the top of all entries that can move, Hermes' own included (`store/sidebar-nav.ts`, `applySidebarNavPrefs`). Our old preference caused the mixed list. It is gone.

The line in the redesign stands above the last unbroken run of plugin entries. With our entries in the middle it could only stand below them. Classic has no line.

## Where do entries of other plugins land?

**In the same list, by their `order`.** Kanban has 50 (`plugins/kanban/plugin.tsx`). Ours have -30, -20 and -10, so they are above every plugin that sets no order or a positive one, and nobody else's entry is changed. Two cases put another plugin's entry above ours, and we leave both alone: an order below -30, and a preference in `SIDEBAR_NAV_PREFS_AREA`.

## Is the user's own order saved, and does it win?

**Hermes v1.1.1 has no way to reorder the sidebar by hand, so it saves no such order.** Nothing in its source except the sidebar itself reads or writes one. Only a plugin that manages the sidebar can offer it. It saves the choice itself, in its `ctx.storage`, and registers it in `SIDEBAR_NAV_PREFS_AREA` (`apps/docs/content/en/developer-guide/desktop-plugin-sdk.md`, "Sidebar nav visibility and order").

**Such an order now always wins.** Preferences come before `order`, and we register none. Before, ours could come first and win over the user's.

## Which icons look related?

The redesign redraws icons in its own pixel style, but only those in a list (`lib/pixel-icons.ts`). `mail` and `organization` are in it, `briefcase` is not. So the projects entry showed a classic icon between two pixel icons. `folder` is in the list. `project` is too, but Kanban uses it.

## Decisions

- **The ping page, the tool, its route, its event and its table are gone.** The table is dropped when the database is opened. The log of tool calls keeps its old `pm_ping` lines.
- **The end-to-end check** is now `ask_owner` from two agents to the route the CEO Inbox reads (`tests/test_gateway.py`).
- **Names**: Company · Inbox, Company · Projects and Company · Roles, on the entries and as page titles. The owner chose "Company" as a heading, with this prefix if no heading is possible.
- **Icons**: `mail`, `folder` and `organization`.
- **"CEO Inbox" stays in the texts of the agents**, their roles and skills, as the ticket changes no roles. The addresses of the pages stay too.
