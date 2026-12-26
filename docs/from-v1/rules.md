# Rules per role in the first build

Taken from `roles.default.yaml`, `permissions.py`, the tool code and their tests. "CEO agent" is the old "Chief of Staff".

## What had to go to the owner

| Request | Who asked | What happened |
|---|---|---|
| Create a project | CEO agent | Waited for approval |
| Create or hire an agent | CEO agent | Waited for approval |
| Create a board | CEO agent | Waited for approval |
| Give a member another role | CEO agent | Waited for approval |
| Archive a project | CEO agent | Marked as needing approval, but no tool offered it |
| Access to a connection | Any role except the reviewer | Only a request; the owner granted it separately |
| A message to someone outside the project | Any role that sends messages | Waited for approval of that message |

## How an approval worked

1. The agent calls the tool. It answers `approval_required` with an id, and nothing else happens.
2. The owner approves or rejects on the page.
3. The agent repeats the same call, and it runs.

- An approval covers **exactly these arguments**. Changed arguments need a new approval.
- It works **once** and for **24 hours**. If the run fails, it can be used again.
- Asking twice for the same thing gives one request and one message, not two.
- A request the role could never make is refused at once. The owner is not asked.
- Only the owner decides. The asking agent cannot approve its own request, and text in a chat never approves anything.

The new tickets continue the agent's session after the answer, so step 3 changes. The other points still make sense.

## What no agent could ever do

- Change the permissions of a role
- Grant access
- Give out the role "Owner"
- Switch the protection on or off

These were blocked in the permission list, in the service and in the database, whatever the role said.

## Limits per role

| | CEO agent | Project Manager |
|---|---|---|
| Scope | All projects | Its own project |
| Shell, files, web | No | No |
| Work on cards | No | Yes |
| Assign work | No | Only to members of its project |
| Number | One per installation | Exactly one per project |

An agent was either the CEO agent or a project member, never both. An archived project was read-only for its members.

## Different in the new plan

The Project Manager now writes files in its project folder, and the CEO reads them. The first build gave neither of them file access.
