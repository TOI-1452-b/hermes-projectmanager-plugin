# Behaviour the old tests promised

Written from the test files of the first build. The old code is not here. Each line can become a test when its slice is built.

## Requests (VITA-230, VITA-231)

- A request changes nothing until the owner approves: no project, no folder, no agent.
- The same request twice gives one open request and one message.
- Changed arguments need a new approval.
- A rejected request does nothing. Asking again opens a new request.
- An approval is used once.
- The asking agent cannot approve its own request.
- What an agent writes in a chat never approves anything.
- A decision made in one place closes the request everywhere.
- Every request and decision is in the log, with who asked and who decided.

## Roles (VITA-238, VITA-232)

- Every role has a written list of what it may do, and a test checks every role against every action.
- Someone who is not in the project is refused every project action.
- An unknown tool is refused, not allowed.
- An error in the check refuses the call.
- A broken rule file refuses project calls and leaves other agents alone.
- An agent outside our projects is never touched by the check.
- An agent cannot change roles or permissions, even if its stored role was tampered with.
- Bad input is refused, not a crash.
- A refusal names the real reason.
- There is exactly one Project Manager per project.
- An archived project is read-only for its members.
- The check is fast enough to run on every call.

## Folder wall (VITA-232, VITA-233)

- File actions stay inside the project's folders.
- The Hermes home and the plugin's own folder are refused.
- Another project's folder is refused.
- The same folder cannot belong to two projects.
- Shell text that reaches outside the folder or calls `hermes` is refused.

## Access (VITA-233)

- An agent's request goes to that agent only, not to its whole role.
- A refusal gives the owner's reason back to the agent.
- Open requests expire.
- Taking access away works at once.

## Secrets (VITA-234)

- No secret value appears in the log, the API or any file.

## Data

- An update keeps existing rows.
- If one step of creating a project fails, the finished steps are undone.
- Removing the plugin keeps the data.
