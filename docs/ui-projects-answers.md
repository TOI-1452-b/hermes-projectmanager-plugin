# Company Projects list and Project page: answers

Ticket VITA-241. Read in the Hermes source at v1.1.1 (`apps/desktop/src/sdk/index.ts`) and tested with `./test.sh` and in a local preview.

## Which components does the SDK offer?

| Need | SDK | Used |
|---|---|---|
| Table | none; Hermes' own pages write plain `<table>` elements | our own `SearchTable`, for all three tables |
| Search bar | `SearchField` (`inputRef`, `escapeClears`) | yes |
| Status filter | `SegmentedControl` | yes, as in the CEO Inbox |
| Tabs | `Tabs`, `TabsList`, `TabsTrigger`, but no part for the content | yes, the content is ours |
| Formatted text | `MessageTextContent` (what the chat uses) and `Streamdown` | `MessageTextContent` |

## Is the brief safe to show?

- `previewOnly` leaves out pictures, and links open only public web pages.
- Hermes' renderer reads HTML tags in a text. So an invisible character goes after each `<`, and tags stay visible as plain text. A hidden comment in a brief is visible too.

## Does the page have the data?

Yes, all of it. Two values are worked out from what is loaded:

- **Updated**: no such time is saved. It is the latest one the page knows of: a report, a request, its answer or its end, the archiving, or the start of the project.
- **Type** of a file: the ending of its name.

**Open requests** counts the requests that wait for the owner, as before.

## What else matters for page code?

- Hermes' stylesheet has only the classes Hermes uses itself. Others do nothing, without an error. So the few rules it lacks are in `TABLE_CSS`.
- Columns hide by the width of the table, not of the window, because the sidebar takes a part of it.
- `/` puts the cursor into the chat box in Hermes, but not on a full page like ours, so the key is free there.

## Decisions

- **Filter**: "All" leaves out archived projects, as the list did before. "Working" includes projects in planning. "Waiting for you" overlaps with the others.
- **Paths**: in the list a path becomes the name at its end, in the hover text too. Web addresses, "and/or" and dates stay. The Project page shows the report unchanged.
- **Third click** on a header goes back to the default order.
- **Requests** also have a column with Approve, Deny, Reply in chat and Send again. They keep the order of the CEO Inbox.
- **Access** with Revoke is on the Overview tab.
- **Very narrow**: after Updated and Project Manager, Latest report hides too.

## Limits

- `GET /projects` gets slow with many projects: about 5 seconds for 50 in the local preview. The server looks up its home folder again for each project. With one lookup it took 0.2 seconds. This ticket changes no backend file, so it is still open.
- A project folder shows at most 500 files, as before.
