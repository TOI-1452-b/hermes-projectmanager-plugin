# Acceptance scenario (VITA-236): first run

Run on a new, empty Hermes v1.1.1 with version 0.8.2, in the browser, with Claude Sonnet 5.6 as the model.

| Step | Result |
|---|---|
| 1. Fresh Hermes, model connected, plugin installed with one command | Passed |
| 2. An agent asks, the question is in the CEO Inbox, the answer continues the chat | Passed |
| 3. The CEO shows its welcome message | Passed |
| 4. The owner gives a goal, a proposal is in the inbox | Passed |
| 5. Approval creates the folder, the brief and the Project Manager | Passed |
| 6. The Project Manager sends a plan, and after approval writes a file | Passed |
| 7. The Project Manager hands in its result, the owner approves, the project is Done | Passed |
| 8. The Project Manager reaches nothing outside its folder. The CEO reads but cannot write | Passed |
| 9. The Role Hub lists CEO and Project Manager | Passed |
| 10. The Project Manager of Test Project 2 cannot see Test Project | Passed |
| 11. It asks for that folder, can read it (not write), and loses it after Revoke | Passed |
| 12. Projects are locked until the vault is connected (1Password) | Passed |
| 13. A pause shows in the inbox, and Continue goes on with the work | Passed |
| 13. The Project Manager works for hours | Not tested. The longest work took a few minutes |

Checked as well:

| Check | Result |
|---|---|
| Chat, shell of the default agent, model page and settings work as before | Passed |
| The project filter of the inbox shows the right lines and counts | Passed |
| Switching off removes the pages | Passed |
| Switching off removes the tools of the default agent | Passed with a delay: the first new chat still listed them, the next one did not |
| Switching on brings everything back, with projects and the open request | Data passed. An error message "Plugin not found" appeared. Fixed in 0.8.4 (0.8.3 was not enough) |

## What we learned

- The switch in Hermes Market turns off the pages and the tools of the selected agent only. CEO and Project Managers have a switch of their own on their agent page. So they keep their tools, and also their folder wall.
- Hermes says that a running server keeps a disabled plugin's code until a restart.
- When the plugin is switched on, Hermes starts the page before the server part (404), then throws the old server part away before the new one is there (500, "plugin activation has been disposed"). The page now repeats its first check for up to 18 seconds.
- After the first install the plugin was listed under Installed only after a second reload of the page. The cause is not known.
