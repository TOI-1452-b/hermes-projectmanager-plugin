# Old tools and the new list

The full definitions are in [tools.json](tools.json). The new list is the one in ticket VITA-238.

| Old tool | Closest new tool | Note |
|---|---|---|
| `pm_hub_create_project` | `propose_project` | |
| `pm_hub_explain` (with a project) | `get_project` | The help topics have no new tool |
| `pm_hub_request_connection` | `request_access` | Was for connections; now for folders |
| `pm_hub_set_role` | `propose_role`, `update_role` | Was the role of a member; now the role itself |
| `pm_hub_notify` | `report_status` | Was a message to a person |
| `pm_hub_add_agent` | none | Approving a project now creates the Project Manager. Hiring is parked in VITA-240. |
| `pm_hub_create_board` | none | Hermes has Kanban |
| `pm_hub_my_connections`, `pm_hub_test_connection`, `pm_hub_submit_connection` | none | Connections are not in the plan |

New, without an old version: `ask_owner`, `list_projects`, `update_brief`, `submit_plan`, `submit_result`, `list_roles`, `start_vault_setup`.

## Worth keeping

- The description says what the tool does **not** do ("only files a request, never grants anything").
- It says what to do next ("after the owner approved, repeat the identical call").
- `project` was an argument, but only accepted when the agent was a member. In the new plan the project always comes from Hermes, never from an argument.
