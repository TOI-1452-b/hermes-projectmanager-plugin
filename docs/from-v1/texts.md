# Wording from the first build

Exact wording, sorted by where it was used. "CEO" means the human here, see [README.md](README.md).

## Welcome

There was **no welcome message from the CEO agent**. The first build had a tour for the human, titled "Welcome, CEO". Its first page:

> **You're the CEO**
> PM-Hub turns Hermes into your company. You're the CEO: you approve projects, hire experts and staff them into projects. Your project managers (PMs) run the work and report to you.

VITA-231 needs a new welcome message.

## Requests to the owner

- Page title: "Pending approvals", with a number: "Pending approvals (3)"
- Below it: "Nothing happens without your confirmation. After an approval the agent repeats exactly that step."
- Line under a request: who · project · when. Without a project: "new project".
- Request lines: `Create project "<name>" (<slug>), folder <folder>`, `Create agent "<profile>" (<role>) in project <slug> (new Hermes profile)`, `Set role "<role>" for <who> in project <slug>`
- Buttons: "Approve", "Reject"
- After the click: "Approved – the agent can run the step now.", "Rejected."

What the agent got back:

- "Waiting for the owner's approval: <request>"
- "The request is with the owner (Pending approvals). It grants nothing until the owner grants it."

## Refusals to an agent

Form: `PM-Hub: '<tool>' denied – <reason>. Work only within your project role's permissions; ask the project manager if in doubt.`

Reasons that fit the new plan:

- "your project role does not allow this"
- "you are not a member of this project"
- "the path is outside the project folders"
- "protected path (Hermes home / PM-Hub)"
- "this concerns another profile"
- "the project is archived"
- "this call needs the owner's approval – it has been requested; try again once it is approved"
- "internal PM-Hub error, denied to be safe"

## Empty states

| Where | Title | Text |
|---|---|---|
| Projects | No projects yet | A project bundles folders, boards, members and their permissions. Afterwards you only talk to its project manager. |
| Projects, filtered | No matches | No project matches the search and filter. |
| One project | Project not found | There is no project with id <id>. |
| Members | No members yet | Start with a project manager: an agent with the project manager role. |
| Activity | No activity yet | No entries yet. |
| Approvals | | Nothing is waiting for you. |
