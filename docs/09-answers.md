# Ticket 09: vault gate

Read in the Hermes source at v1.1.1 and tested with `./test.sh`.

## Does the Webapp have a screen for this?

No. Settings has "Passwords & Logins", but that is something else: website logins for the browser. What this ticket means is called *secret sources* in Hermes, and they are set up only with `hermes secrets onepassword …` and `hermes secrets bitwarden …`.

## What is the simplest route on a server?

The Webapp's own terminal (Ctrl+`). It runs on the server, as the user Hermes runs as, and only for a signed-in user. The token is typed there, into Hermes' own masked prompt. So our window shows the commands, each with a copy button, and the owner runs them in a second browser tab.

- **Bitwarden**: one command. Hermes fetches its tool `bws` itself and asks for the token, the region and the project. It means Bitwarden *Secrets Manager*, not the password manager.
- **1Password**: four commands. Install the tool `op`, give the token, switch it on, and name one entry for the test read. Without a named entry Hermes has nothing to read, so there would be no real test.

## How does the plugin read the status?

The page runs two of Hermes' own commands for the default agent, `status` and `sync`, and `dashboard/vault.py` reads what they print. `sync` without `--apply` is a real read from the vault, without the cache, and it changes nothing. Neither command prints the token or a value.

The exit code is not enough: for 1Password, Hermes ends with 0 also when nothing could be read, or when there was nothing to read. So at least one entry must be marked "would export".

Only the result is saved, in the table `vault`: which vault, passed or not, and when.

## Can `op` be installed without touching the image?

Yes, when it is on the volume. Hermes does not install it and looks for it on `PATH` or at `secrets.onepassword.binary_path`. The folders on `PATH` can be outside the volume, and a redeploy empties those. So our window's command puts `op` into `plugin-data/pm-hub/bin` in Hermes' data folder and sets `binary_path`. The token and the settings are on the same volume. `bws` is fetched again by Hermes if it is ever missing.

The window shows this command only when Hermes really looks in that folder. Otherwise it points to 1Password's own instructions.

## How does the CEO open the window?

`request_client`, where a tool waits for an answer of the page, is not part of `hermes_sdk`. So `start_vault_setup` sends an event, and the page opens the window on Company Projects. The tool does not wait, because connecting takes minutes. The chat is saved, and when the check passes the page sends the CEO a message there.

## Where is the gate?

| Way to a project | What happens without a vault |
|---|---|
| the CEO calls `propose_project` | refused, with the reason and the next step |
| the owner approves a proposal that already waits | the page checks the vault first, and creates nothing when the check fails |
| a direct call to create one (`POST /setups`) | refused |

The vault is read again right before every new project. If that fails, projects are locked until a check passes.

## Decisions

- **Projects that exist already go on.** The gate is for new ones.
- **The CEO can be created without a vault**, because the CEO helps to connect it.
- **Trying the second vault does not lock** projects when the first one works.

## Limits

- The connection belongs to the default agent. Other agents have settings of their own in Hermes, so a Project Manager cannot use the vault yet.
- The plugin does not notice a revoked token by itself, only at the next check.
- If the owner writes a token into the chat, it is in the chat's history. The CEO does not use it and says to revoke it.
