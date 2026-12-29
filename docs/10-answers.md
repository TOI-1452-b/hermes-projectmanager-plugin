# 10 Long-running work: answers

Ticket VITA-239. Hermes v1.1.1. Read in the source and tried on a real local gateway with a stand-in model.

## 1. How does a plugin start and resume a goal without a person typing the command?

Only from the page. The plugin SDK for Python has no function for goals.

1. `session.resume` loads the chat.
2. `command.dispatch` with `name: "goal"` and the text saves the goal. It starts nothing.
3. `prompt.submit` sends a message. After that turn Hermes' judge looks at the goal, and Hermes starts the next turn by itself.

The page can close right after step 3: the work goes on in the gateway. Setting the goal again also resumes one that is paused, with all its turns. While a turn runs, Hermes refuses a new goal and keeps the old one.

Two traps in the goal text:

- Lines that begin with words like `Files:` or `Done:` are read as settings. So the plan is sent as one line.
- The judge reads only the first 2000 characters. So the rule when the goal is reached comes first.

## 2. Which event says that a goal paused, blocked or finished?

None. The plugin puts it together from these hooks:

| Hook | What it tells |
|---|---|
| `turn.before_start`, `turn.end` | Whether a turn runs, and whether it was stopped or failed |
| `model.auxiliary.finished` with the task `goal_judge` | The judge's verdict and reason. It names the agent but not the chat |
| tool and model hooks | Signs of life, also from subagents |

A pause at the turn limit has no sign of its own: the verdict is "continue" and no turn follows. The plugin counts the turns.

## 3. What happens to a goal when the gateway restarts?

The goal stays saved as active, but a turn that was cut off is not repeated and no new one starts. This was the same after a normal stop and after a kill, and also after opening the chat again. The work stands still until a message arrives.

So the page sends that message. It does this from any Hermes page, about 20 seconds after the restart at the earliest, and only when the goal is still active. After a crash (not after a normal stop) Hermes also keeps the cut-off turn as "lost" and holds up every later message until somebody discards it in the chat. The page discards its own lost turn first. It leaves one the owner typed alone, and then the inbox asks.

Python code cannot send the message: `inject_message` reaches only chats that are loaded, and after a restart none is.

**Limit: this needs an open Hermes window.** With the browser closed the work waits until somebody opens Hermes.

## 4. Do scheduled jobs fit better for work that spans days?

No. A scheduled job runs in a chat of its own, without the Project Manager's conversation, and costs a model call each time, also when nothing is to do. A goal continues the same chat.

## What was built from this

- Approving a plan makes it the goal. Every later answer from the inbox sets it again.
- `dashboard/work.py` decides the state: Working, Waiting for you, Paused, Stalled or Done.
- Paused: Hermes stopped the work, or no turn followed for 2 minutes. Stalled: a turn runs and nothing happened for 30 minutes.
- Both create one line in the CEO Inbox per stop. It leaves by itself when the work goes on.
- `roles/roles.json` holds the limits of the role: `goal_turns` (100) and `stalled_after_minutes` (30).
- A blocked agent is told, in its role text and in the goal, to call `ask_owner` first. Hermes gives no way to force it. When it forgets, the inbox line shows the judge's reason.
- After three restarts without a completed turn in between, the plugin stops trying and asks the owner.

The states are worked out when a page asks for them. A project whose plan was approved before version 0.8 has no goal and shows only its status.

## Tested and not tested

Passed on a real server: the goal over several turns, also with the browser closed, the pause with its inbox line and Continue, and the limit of turns.

Tested only locally, on a real Hermes with shortened times: the recovery after a restart, and a stalled Project Manager. Work over several hours is not tested yet.
