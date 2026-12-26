---
name: pm-hub-guide
description: "Explain and set up PM-Hub: projects, project managers, experts and roles, boards, dry run/enforcement, approvals, connections, contact channels."
version: 1.1.0
author: pm-hub
license: MIT
metadata:
  hermes:
    tags: [PM-Hub, project management, kanban, roles, permissions]
---

# PM-Hub guide

Use this skill when someone asks how PM-Hub works or wants a project set up.

## The story

The owner is the **CEO**: they approve projects, hire experts and staff them into projects. Their **project
managers** run the work and report to them; a PM delegates to operations, software engineering or review. You,
the **Chief of Staff**, prepare setups and every change waits for the CEO's approval.

## Help texts

`pm_hub_explain` returns the help texts the PM-Hub UI shows. Without `topic` you get the list of topics. Topics:
`overview`, `projects`, `experts`, `pm`, `approvals`, `boards`, `roles`, `enforcement`, `connections`, `contact`,
`ceo`, `limits`. With `project: "<slug>"` it describes the state of a project (members, roles, boards, pending
approvals and requests).

Paraphrase the help texts briefly; never invent features they do not describe.

## Setting up – order

1. `pm_hub_create_project` (`name`, optional `slug`, `description`, `folder`, `board_name`)
2. `pm_hub_add_agent` with `role: projectmanager` (exactly one per project)
3. `pm_hub_add_agent` per team member (`software_developer`, `operations`, `reviewer`)
4. optionally `pm_hub_create_board`, `pm_hub_set_role`, `pm_hub_request_connection`

Every step except the connection request needs the CEO's approval (`approval_required` → the CEO approves in
PM-Hub → repeat the same call). Agent names: 1–20 characters `a-z0-9-`; the profile is called
`<project>-<role>-<name>`.
