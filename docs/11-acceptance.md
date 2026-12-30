# Acceptance scenario (VITA-236)

Two full runs, each on a new, empty Hermes v1.1.1, in the browser, with Claude Sonnet 5.6 as the model. The first run
was with version 0.8.2, the second with 0.8.4.

The owner accepted the scenario as passed after run 2, with two known points: the default agent keeps its tools after
switching off, and work over hours is only partly shown.

| Step | Run 1 | Run 2 |
|---|---|---|
| 1. Fresh Hermes, model connected, plugin installed with one command | Passed | Passed |
| 2. An agent asks, the question is in the CEO Inbox, the answer continues the chat | Passed | Passed |
| 3. The CEO shows its welcome message | Passed | Passed |
| 4. The owner gives a goal, a proposal is in the inbox | Passed | Passed |
| 5. Approval creates the folder, the brief and the Project Manager | Passed | Passed |
| 6. The Project Manager sends a plan, and after approval writes a file | Passed | Passed |
| 7. The Project Manager hands in its result, the owner approves, the project is Done | Passed | Passed |
| 8. The Project Manager reaches nothing outside its folder. The CEO reads but cannot write | Passed | Passed |
| 9. The Role Hub lists CEO and Project Manager | Passed | Passed |
| 10. The Project Manager of Test Project 2 cannot see Test Project | Passed | Passed |
| 11. It asks for that folder, can read it (not write), and loses it after Revoke | Passed | Passed |
| 12. Projects are locked until the vault is connected (1Password) | Passed | Passed |
| 13. A pause shows in the inbox, and Continue goes on with the work | Passed | Passed |
| 13. The Project Manager works for hours | Not tested. The longest work took a few minutes | Partly: it worked alone for 48 minutes and 100 turns, wrote 40 chapters and rewrote them. Hours were not reached |
| 13. At the limit of 100 turns it stops and asks in the inbox | Not tested | Passed |
| 13. After that limit, Continue goes on where it stopped and the long work is handed in | Not tested | Passed: 23 more turns, 40 chapters of 1,924 to 2,151 words, none cut off |

Checked as well:

| Check | Run 1 | Run 2 |
|---|---|---|
| Chat, shell of the default agent, model page and settings work as before | Passed | Passed |
| The project filter of the inbox shows the right lines and counts | Passed | Passed |
| Switching off removes the pages | Passed | Passed |
| Switching off removes the tools of the default agent | The first new chat still listed them, the next one did not | Failed: three new chats over several minutes still listed them |
| Switching on brings everything back, with projects and the open request | Data passed, but an error message appeared. Fixed in 0.8.4 (0.8.3 was not enough) | Passed |

## What we learned

- The switch in Hermes Market turns off the pages and the tools of the selected agent only. CEO and Project Managers have a switch of their own on their agent page. So they keep their tools, and also their folder wall.
- Switching off is only saved in the config. A running server keeps the tools of the default agent until it restarts or reloads its plugins for another reason, which is probably what happened in run 1. The public SDK gives a plugin no way to read its own switch. So: restart Hermes after switching off if the tools have to be gone too. The restart itself was not tested.
- When the plugin is switched on, Hermes starts the page before the server part (404), then throws the old server part away before the new one is there (500, "plugin activation has been disposed"). The page now repeats its first check for up to 18 seconds.
- After the first install the plugin was listed under Installed only after a second reload of the page in run 1, and at once in run 2. The cause is not known.
