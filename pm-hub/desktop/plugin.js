/**
 * Pm-ai-hub, page half: the pages Inbox, Projects and Roles, each with a sidebar entry.
 *
 * Hermes loads this file as it is, without a build step: plain JavaScript, no JSX, and imports only
 * from the plugin SDK and React.
 */
import {
  Badge,
  Button,
  ConfirmDialog,
  CopyButton,
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  fmtDateTime,
  formatAgo,
  host,
  Input,
  isEditableTarget,
  Loader,
  MessageTextContent,
  OVERLAY_SURFACE_SELECTOR,
  queryClient,
  ROUTES_AREA,
  RowButton,
  SearchField,
  SegmentedControl,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SIDEBAR_NAV_AREA,
  Tabs,
  TabsList,
  TabsTrigger,
  Textarea,
  useQuery
} from '@hermes/plugin-sdk'
import { useEffect, useRef, useState } from 'react'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'

// Events arrive at once, but only from agents running inside the gateway. Polling covers the rest
// (a terminal chat, a scheduled job) and a dropped connection.
const POLL_MS = 15_000

const LOAD_HELP =
  'Check that the pm-hub plugin is switched on for the selected agent. After an update, switch Pm-ai-hub off and on in Hermes Market.'

const CELL = 'border-b border-(--ui-stroke-secondary) px-3 py-2 text-left'

function OutOfDate() {
  return jsx('p', {
    className: 'text-xs text-(--ui-text-tertiary)',
    role: 'status',
    children: 'The last refresh failed. This list may be out of date.'
  })
}

// --- CEO Inbox -----------------------------------------------------------------------------------

const INBOX_PATH = '/ceo-inbox'
const INBOX_TITLE = 'Company · Inbox'
const REQUESTS = ['pm-hub', 'requests']
const INBOX_POLL_MS = 5_000

const STATUS = { needs_you: 'Needs you', with_pm: 'With PM', done: 'Done' }
const STATUS_BADGE = { needs_you: 'default', with_pm: 'muted', done: 'outline' }
const PRIORITY = { urgent: 'Urgent', high: 'High', normal: 'Normal' }
const PRIORITY_BADGE = { urgent: 'destructive', high: 'warn', normal: 'muted' }
const KIND = { approval: 'Approval', information: 'Information' }
const DECISION = { approved: 'Approved', denied: 'Denied', replied: 'Replied in the chat' }
const EMPTY = {
  needs_you: 'Nothing is waiting for you.',
  with_pm: 'No agent is working on an answer.',
  done: 'No closed requests yet.'
}
const AGO = {
  ageNow: 'now',
  ageSeconds: () => 'now',
  ageMinutes: n => `${n}m ago`,
  ageHours: n => `${n}h ago`,
  ageDays: n => `${n}d ago`
}

const ALL = 'all'
const COMPANY = 'company'
// A project's short name could also be "all" or "company", so its filter value gets a prefix.
const projectKey = request => (request.project ? `project:${request.project}` : COMPANY)
const projectName = request => (request.project ? request.project_name || request.project : 'Company')
const waiting = requests => requests.filter(request => request.status === 'needs_you').length

const GOAL_TRIES = 10
const GOAL_WAIT_MS = 500
const pause = ms => new Promise(done => setTimeout(done, ms))

// How every message begins that this page sends to a Project Manager.
const OURS = /^(Pm-ai-hub: |Answer from the owner to your request #)/

/** Load a chat. A turn that a crash of Hermes cut off holds up every later message until somebody discards it.
 *  Hermes keeps it because it does not know what the turn had already done, and never runs it again. The messages
 *  sent here tell the agent to look first, so discarding is safe. Without `all` only our own turns are discarded. */
async function openWork(chat, all) {
  const opened = await host.request('session.resume', { ...chat, omit_messages: true })
  const lost = (opened?.pending || []).filter(turn => turn.status === 'unknown' && (all || OURS.test(turn.text)))

  for (const { admission_id, execution_generation } of lost) {
    await host.request('prompt.resolve_unknown', { ...chat, admission_id, execution_generation })
  }
}

/** Run Hermes' goal command in a chat. It needs the chat to be loaded, which sending a message does by itself. */
async function setGoal({ agent, goal, session_id }) {
  const chat = { session_id, profile: agent }

  await openWork(chat, true)

  return host.request('command.dispatch', { ...chat, name: 'goal', arg: goal })
}

/** Send the owner's answer into the session the request came from, open or not. For a Project Manager with an
 *  approved plan the plan becomes the goal first, so that Hermes keeps the agent working. */
async function deliver({ agent, delivery, session_id }) {
  const chat = { session_id, profile: agent }

  if (delivery.goal) {
    try {
      if (delivery.interrupt) {
        await openWork(chat, true)
        await host.request('session.interrupt', chat)
      }

      // Hermes takes no new goal while a turn runs. Then the old goal still counts, except after an interrupt.
      for (let tries = delivery.interrupt ? GOAL_TRIES : 1; tries > 0; tries--) {
        const done = await setGoal({ agent, goal: delivery.goal, session_id })

        if (done?.type === 'send' || tries === 1) {
          break
        }

        await pause(GOAL_WAIT_MS)
      }
    } catch {
      // The answer matters more. Without the goal the work stops after one turn, and the inbox says so.
    }
  }

  return host.request('prompt.submit', {
    ...chat,
    text: delivery.message,
    submission_id: delivery.submission_id
  })
}

// Restarts this page has already taken care of. Two open windows do no harm: Hermes runs the same id only once.
const recovered = new Set()

/** Start the work again that a restart of Hermes cut off. */
async function recover({ agent, message, session_id, submission_id }) {
  if (recovered.has(submission_id)) {
    return
  }

  recovered.add(submission_id)

  try {
    const chat = { session_id, profile: agent }

    await openWork(chat, false)
    const { control } = await host.request('session.control.read', chat)

    // The owner can have paused or cleared the goal in the chat. Then it stays so, and the inbox asks.
    if (control?.goal?.status === 'active') {
      await host.request('prompt.submit', { ...chat, text: message, submission_id })
    }
  } catch {
    recovered.delete(submission_id) // The next poll tries again.
  }
}

/** Start the turn of an agent that has to act on news. The news come with the turn, whoever starts it. An employee
 *  that never worked has no chat yet: `first` says how to begin one. */
async function wake(rest, { agent, first, message, session_id, submission_id }) {
  if (recovered.has(submission_id)) {
    return
  }

  recovered.add(submission_id)

  try {
    if (first) {
      // When another window was faster, the server refuses this one.
      await startAgent(rest, { ...first, agent, message, submission_id })

      return
    }

    const chat = { session_id, profile: agent }

    await openWork(chat, false)
    await host.request('prompt.submit', { ...chat, text: message, submission_id })
  } catch {
    recovered.delete(submission_id) // The next poll tries again.
  }
}

const openChat = request => host.openSession(request.session_id, { profile: request.agent })

// One slot for all messages about a setup, so an old error does not stay beside a later success.
const SETUP_NOTICE = 'pm-hub-setup'

/** A setup that failed and was undone. Shown in full, because Hermes shortens long errors. */
class SetupError extends Error {
  constructor(step, detail) {
    super(`Could not ${step}`)
    this.detail = detail
  }
}

function attempt(work) {
  return Promise.resolve()
    .then(work)
    .catch(error =>
      error instanceof SetupError
        ? host.notify({ id: SETUP_NOTICE, kind: 'error', title: error.message, message: error.detail })
        : host.notifyError(error, 'That did not work')
    )
}

function PriorityMenu({ onChange, request }) {
  const badge = jsx(Badge, { variant: PRIORITY_BADGE[request.priority], children: PRIORITY[request.priority] })

  if (request.status === 'done') {
    return badge
  }

  return jsxs(DropdownMenu, {
    children: [
      jsx(DropdownMenuTrigger, {
        asChild: true,
        children: jsx('button', {
          'aria-label': `Priority: ${PRIORITY[request.priority]}. Change it`,
          type: 'button',
          children: badge
        })
      }),
      jsx(DropdownMenuContent, {
        align: 'start',
        children: Object.entries(PRIORITY).map(([priority, label]) =>
          jsx(DropdownMenuItem, { onSelect: () => onChange(request, priority), children: label }, priority)
        )
      })
    ]
  })
}

function RequestActions({ onAsk, onSendAgain, request }) {
  if (request.setup && !request.setup.late) {
    return jsx('span', { className: 'text-xs text-(--ui-text-tertiary)', role: 'status', children: 'Setting up…' })
  }

  if (request.status === 'needs_you' && request.kind === 'approval') {
    const words = wordsFor(request)

    return jsxs(Fragment, {
      children: [
        jsx(Button, {
          onClick: () => onAsk({ request, decision: 'approved' }),
          size: 'xs',
          children: words.approved.label
        }),
        jsx(Button, {
          onClick: () => onAsk({ request, decision: 'denied' }),
          size: 'xs',
          variant: 'secondary',
          children: words.denied.label
        })
      ]
    })
  }

  if (request.status === 'needs_you') {
    return jsx(Button, {
      onClick: () => attempt(() => openChat(request)),
      size: 'xs',
      variant: 'secondary',
      children: 'Reply in chat'
    })
  }

  if (request.delivery?.late) {
    return jsx(Button, {
      onClick: () => onSendAgain(request),
      size: 'xs',
      title: 'The agent has not picked up your answer yet. Sending it again never runs it twice.',
      variant: 'secondary',
      children: 'Send again'
    })
  }

  return null
}

function RequestLine({ marked, onAsk, onPriority, onSendAgain, request }) {
  const small = [KIND[request.kind], DECISION[request.decision], formatAgo(request.created_at, AGO)].filter(Boolean)

  return jsxs('li', {
    'aria-current': marked === request.id || undefined,
    className: 'flex min-h-10 items-center gap-3 border-b border-(--ui-stroke-secondary) px-2 py-1.5 text-sm',
    style: marked === request.id ? { background: 'var(--ui-row-hover-background)' } : undefined,
    children: [
      jsx('div', { className: 'w-14 shrink-0', children: jsx(PriorityMenu, { onChange: onPriority, request }) }),
      jsxs(RowButton, {
        className: 'flex min-w-0 flex-1 items-center gap-3 text-left',
        onClick: () => attempt(() => openChat(request)),
        title: `${request.subject}\n\n${request.body}`,
        children: [
          jsx('span', { className: 'w-28 shrink-0 truncate text-(--ui-text-secondary)', children: projectName(request) }),
          jsx('span', { className: 'min-w-0 flex-1 truncate font-medium', children: request.subject }),
          jsx('span', { className: 'shrink-0 text-xs text-(--ui-text-tertiary)', children: small.join(' · ') })
        ]
      }),
      jsx(Badge, { className: 'shrink-0', variant: STATUS_BADGE[request.status], children: STATUS[request.status] }),
      jsx('div', {
        className: 'flex w-32 shrink-0 justify-end gap-1',
        children: jsx(RequestActions, { onAsk, onSendAgain, request })
      })
    ]
  })
}

function InboxFilters({ inProject, onProject, onStatus, project, projects, requests, status }) {
  const options = [
    { key: ALL, label: 'All projects', count: waiting(requests) },
    { key: COMPANY, label: 'Company', count: waiting(requests.filter(request => !request.project)) },
    ...projects.map(({ name, project: slug }) => ({
      key: `project:${slug}`,
      label: name,
      count: waiting(requests.filter(request => request.project === slug))
    }))
  ]

  return jsxs('div', {
    className: 'flex flex-wrap items-center gap-3',
    children: [
      jsx(SegmentedControl, {
        onChange: onStatus,
        options: Object.entries(STATUS).map(([id, label]) => ({
          id,
          label: id === 'done' ? label : `${label} (${inProject.filter(request => request.status === id).length})`
        })),
        sizing: 'content',
        value: status
      }),
      jsxs(Select, {
        onValueChange: onProject,
        value: project,
        children: [
          jsx(SelectTrigger, { 'aria-label': 'Project', className: 'w-52', children: jsx(SelectValue, {}) }),
          jsx(SelectContent, {
            children: options.map(({ count, key, label }) =>
              jsx(SelectItem, { value: key, children: `${label} (${count})` }, key)
            )
          })
        ]
      })
    ]
  })
}

const CONFIRM = {
  approved: { label: 'Approve', title: 'Approve this request?' },
  denied: { label: 'Deny', title: 'Deny this request?' }
}
const CONFIRM_PAUSED = {
  approved: { label: 'Continue', title: 'Let the Project Manager continue?' },
  denied: { label: 'Not now', title: 'Leave the work paused?' }
}
const wordsFor = request => (request.purpose === 'paused' ? CONFIRM_PAUSED : CONFIRM)

function RequestLines({ requests, ...actions }) {
  return jsx('ul', { children: requests.map(request => jsx(RequestLine, { ...actions, request }, request.id)) })
}

/** The requests, as lines or as another `View`, with everything the owner can do on them. */
function RequestList({ marked, refresh, requests, rest, View = RequestLines }) {
  const [asked, setAsked] = useState(null)
  const [comment, setComment] = useState('')
  const [lastDay, setLastDay] = useState('')

  const ask = next => {
    setComment('')
    setLastDay('')
    setAsked(next)
  }

  const send = request =>
    deliver(request).catch(() =>
      host.notify({
        kind: 'error',
        message: 'Your answer is saved, but it did not reach the agent. Use "Send again" under With PM.'
      })
    )

  const createProject = async request => {
    host.notify({
      id: SETUP_NOTICE,
      kind: 'info',
      message: 'Creating the project and its Project Manager. This can take a minute. Keep this window open.'
    })
    const working = setUp(rest, { leftover: request.setup?.id, request: request.id })
    // Shows "Setting up…" on the line as soon as the setup is on record.
    const soon = setTimeout(refresh, 500)

    try {
      const done = await working

      await send(done.request)
      await startAgent(rest, done.start).catch(() =>
        host.notify({
          kind: 'error',
          message: 'The project is ready, but its Project Manager did not start. Open the project and press "Start the agent".'
        })
      )
      host.notify({ id: SETUP_NOTICE, kind: 'success', message: 'The project is ready. Its Project Manager sends you a plan next.' })
    } finally {
      clearTimeout(soon)
    }
  }

  const decide = async ({ decision, request }) => {
    try {
      if (request.purpose === 'project' && decision === 'approved') {
        await createProject(request)

        return
      }

      if (request.setup) {
        await undoSetup(rest, request.setup.id)
      }

      // Saved first, sent second: if sending fails, the answer is not lost.
      const body = { decision }

      if (decision === 'denied' && comment.trim()) {
        body.comment = comment.trim()
      }

      if (decision === 'approved' && request.purpose === 'access' && lastDay) {
        body.ends_at = new Date(`${lastDay}T23:59:59.999`).getTime()
      }

      const saved = await post(rest, `/requests/${request.id}/answer`, body)

      // Work that stays paused has nothing to send.
      if (saved.request.delivery) {
        await send(saved.request)
      }
    } finally {
      await refresh()
    }
  }

  return jsxs(Fragment, {
    children: [
      jsx(View, {
        marked,
        onAsk: ask,
        onPriority: (row, priority) =>
          attempt(() => post(rest, `/requests/${row.id}/priority`, { priority })).then(refresh),
        onSendAgain: row => send(row).then(refresh),
        requests
      }),
      asked
        ? jsx(ConfirmDialog, {
            confirmLabel: wordsFor(asked.request)[asked.decision].label,
            // A long path must wrap: the owner has to see all of it.
            description: jsx('span', { className: 'wrap-anywhere', children: asked.request.subject }),
            destructive: asked.decision === 'denied',
            onClose: () => setAsked(null),
            // Closes at once. The line and the messages show how it goes, and a setup can take a minute.
            onConfirm: () => {
              setAsked(null)
              void attempt(() => decide(asked))
            },
            open: true,
            title: wordsFor(asked.request)[asked.decision].title,
            children: jsxs(Fragment, {
              children: [
                jsx('p', {
                  className: 'max-h-64 overflow-auto whitespace-pre-wrap wrap-anywhere text-sm text-(--ui-text-secondary)',
                  children: asked.request.body
                }),
                asked.decision === 'denied' && asked.request.purpose !== 'paused'
                  ? jsx(Textarea, {
                      'aria-label': 'Comment for the agent',
                      onChange: event => setComment(event.target.value),
                      // The dialog confirms on Enter and on the space bar, also from in here.
                      onKeyDown: event => event.key === 'Escape' || event.stopPropagation(),
                      placeholder: 'What should change? (optional)',
                      value: comment
                    })
                  : null,
                asked.decision === 'approved' && asked.request.purpose === 'access'
                  ? jsxs('label', {
                      className: 'flex items-center gap-3 text-sm',
                      children: [
                        'Last day of this access (optional)',
                        jsx(Input, {
                          className: 'w-44',
                          onChange: event => setLastDay(event.target.value),
                          onKeyDown: event => event.key === 'Escape' || event.stopPropagation(),
                          type: 'date',
                          value: lastDay
                        })
                      ]
                    })
                  : null
              ]
            })
          })
        : null
    ]
  })
}

// The request the inbox opens at, when a task on the board leads to it. Used once.
let requestToShow = null

function openRequest(task) {
  requestToShow = { id: task.request, project: projectKey({ project: task.request_project }), status: task.request_status }
  host.navigate(INBOX_PATH)
}

function InboxPage({ load, refresh, rest }) {
  const [wanted] = useState(requestToShow)
  const [status, setStatus] = useState(wanted?.status || 'needs_you')
  const [project, setProject] = useState(wanted?.project || ALL)
  const { data, isError } = useQuery({ queryKey: REQUESTS, queryFn: load, refetchInterval: INBOX_POLL_MS })

  useEffect(() => {
    requestToShow = null
  }, [])

  let body

  if (data) {
    const inProject = data.requests.filter(request => project === ALL || projectKey(request) === project)
    const shown = inProject
      .filter(request => request.status === status)
      .sort((a, b) => (b.id === wanted?.id) - (a.id === wanted?.id))

    body = jsxs(Fragment, {
      children: [
        jsx(InboxFilters, {
          inProject,
          onProject: setProject,
          onStatus: setStatus,
          project,
          projects: data.projects,
          requests: data.requests,
          status
        }),
        // Always there, so that a dialog stays open when the last line leaves the list.
        jsx(RequestList, { marked: wanted?.id, refresh, requests: shown, rest }),
        shown.length ? null : jsx(EmptyState, { title: EMPTY[status] })
      ]
    })
  } else if (isError) {
    body = jsx(EmptyState, { title: 'Could not load the requests', description: LOAD_HELP })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-4 overflow-auto p-6',
    children: [
      jsx('h1', { className: 'text-lg font-semibold', children: INBOX_TITLE }),
      data && isError ? jsx(OutOfDate, {}) : null,
      body
    ]
  })
}

// --- creating an agent -----------------------------------------------------------------------------

const PROJECTS_PATH = '/company-projects'
const PROJECTS_TITLE = 'Company · Projects'
const PROJECTS = ['pm-hub', 'projects']
// Hermes installs its standard plugins for every new agent, and the switch waits for that.
const CREATE_TIMEOUT_MS = 180_000

const post = (rest, path, body) => rest(path, { method: 'POST', body })

/** Why a call failed. Hermes puts the server's answer, JSON and all, into the message. */
function reason(error) {
  const text = error?.message || String(error)
  const [, detail] = /"detail"\s*:\s*("(?:[^"\\]|\\.)*")/.exec(text) || []

  return detail ? JSON.parse(detail) : text
}

/** Remove everything an unfinished setup made. */
async function undoSetup(rest, setup) {
  const { delete_agent: agent } = await post(rest, `/setups/${setup}/undo`)

  if (agent) {
    await host.deleteProfile(agent)
    await post(rest, `/setups/${setup}/undo`)
  }
}

/** Run a Hermes command for one agent. These settings have no call of their own. */
async function configure(agent, ...args) {
  const { code, output } = await host.request('cli.exec', { argv: ['-p', agent, 'config', ...args] }, CREATE_TIMEOUT_MS)

  if (code !== 0) {
    throw new Error(output)
  }

  return output
}

/** Switch off what the role may not use, on every channel, and let the agent work in its own folder. A role that
 *  works on a goal also says after how many turns it stops and asks. */
async function limit({ agent, folder, goal_turns: turns, toolsets_off: off }) {
  await configure(agent, 'set', 'agent.disabled_toolsets', JSON.stringify(off))
  await configure(agent, 'set', 'terminal.cwd', folder)

  if (turns) {
    await configure(agent, 'set', 'goals.max_turns', String(turns))
  }
}

// --- the vault --------------------------------------------------------------------------------------

const VAULT = ['pm-hub', 'vault']
const VAULT_NAME = { onepassword: '1Password', bitwarden: 'Bitwarden' }
const CHECKS = { installed: 'Tool installed', connected: 'Vault connected', read: 'Test read passed' }

/** Let Hermes read from the vault, and save whether that worked. It changes nothing in the vault, and neither the
 *  token nor a secret's value is in what Hermes prints. */
async function checkVault(rest, provider) {
  const run = command =>
    host.request('cli.exec', { argv: ['-p', 'default', 'secrets', provider, command] }, CREATE_TIMEOUT_MS)
  const [status, sync] = await Promise.all([run('status'), run('sync')])
  const result = await post(rest, '/vault/check', {
    provider,
    status: status.output,
    sync_code: sync.code,
    sync: sync.output
  })

  if (result.tell) {
    await deliver({ agent: result.tell.agent, delivery: result.tell, session_id: result.tell.session_id }).catch(() =>
      host.notify({ kind: 'warning', message: 'The vault is connected, but the CEO did not get the message. Tell the CEO in the chat.' })
    )
  }

  return result
}

function Command({ text }) {
  return jsxs('div', {
    className: 'flex items-center gap-2 rounded bg-(--ui-bg-secondary) px-2 py-1',
    children: [
      jsx('code', { className: 'min-w-0 flex-1 whitespace-pre-wrap wrap-anywhere text-xs', children: text }),
      jsx(CopyButton, { appearance: 'icon', label: 'Copy', text })
    ]
  })
}

const HERMES = 'hermes -p default secrets'

/** What the owner does, step by step: a text, and the command that belongs to it. */
function vaultSteps(provider, install) {
  const terminal = [
    'Open Hermes in a second browser tab and press Ctrl+` there. A terminal opens. Run the lines below in it, one after the other.'
  ]

  if (provider === 'bitwarden') {
    return [
      ['In Bitwarden, open Secrets Manager. Create a project with one secret in it, and a machine account that can read this project. Create an access token for the machine account.'],
      terminal,
      ['Connect it. Hermes asks for the token, your region and the project.', `${HERMES} bitwarden setup`]
    ]
  }

  return [
    ['In 1Password, create a vault named Hermes with one login named Test, with any password. Then create a service account that can read this vault, and copy its token.'],
    terminal,
    install
      ? ['Install the tool of 1Password, if it is missing in the list below.', install]
      : ['Install the 1Password CLI, if it is missing in the list below: developer.1password.com/docs/cli/get-started'],
    ['Hermes asks for the token. Paste it there.', `${HERMES} onepassword token`],
    ['Switch it on.', `${HERMES} onepassword setup`],
    ['Tell Hermes what to read for the test.', `${HERMES} onepassword set PM_HUB_VAULT_TEST "op://Hermes/Test/password"`]
  ]
}

function VaultDialog({ onClose, onProvider, provider, refresh, rest }) {
  const [busy, setBusy] = useState(false)
  const [checked, setChecked] = useState(null)
  const { data } = useQuery({ queryKey: VAULT, queryFn: () => rest('/vault') })
  const result = checked?.provider === provider ? checked : null

  const check = async () => {
    setBusy(true)
    await attempt(async () => setChecked({ provider, ...(await checkVault(rest, provider)) }))
    setBusy(false)
    await refresh()
  }

  return jsx(Dialog, {
    onOpenChange: open => open || onClose(),
    open: true,
    children: jsxs(DialogContent, {
      children: [
        jsx(DialogHeader, { children: jsx(DialogTitle, { children: 'Connect a vault' }) }),
        jsx(SegmentedControl, {
          onChange: onProvider,
          options: Object.entries(VAULT_NAME).map(([id, label]) => ({ id, label })),
          sizing: 'content',
          value: provider
        }),
        jsx('p', {
          className: 'text-sm',
          children: 'Type the token only into the Hermes terminal, never into a chat. This window never asks for it.'
        }),
        jsx('ol', {
          className: 'flex list-decimal flex-col gap-2 overflow-auto pl-5 text-sm',
          // Only the steps scroll, so that the checklist and the button stay in view.
          style: { maxHeight: '38vh' },
          tabIndex: 0,
          children: vaultSteps(provider, data?.install_op).map(([text, command], index) =>
            jsxs('li', { children: [text, command ? jsx(Command, { text: command }) : null] }, index)
          )
        }),
        jsx('ul', {
          'aria-label': 'Checklist',
          className: 'flex flex-col gap-1 text-sm',
          role: 'status',
          children: Object.entries(CHECKS).map(([key, label]) =>
            jsx('li', { children: `${result ? (result[key] ? '✓' : '✗') : '○'} ${label}` }, key)
          )
        }),
        result?.read ? jsx('p', { className: 'text-sm', children: `${VAULT_NAME[provider]} is connected. Projects are unlocked.` }) : null,
        result && !result.read
          ? jsx('p', { className: 'text-sm wrap-anywhere text-(--ui-text-secondary)', children: result.detail || 'Hermes gave no reason.' })
          : null,
        jsxs('div', {
          className: 'flex justify-end gap-2',
          children: [
            jsx(Button, { onClick: onClose, size: 'sm', variant: 'secondary', children: 'Close' }),
            jsx(Button, { disabled: busy, onClick: check, size: 'sm', children: busy ? 'Checking…' : 'Check again' })
          ]
        })
      ]
    })
  })
}

/** Creating a project needs a vault that works now, not only one that worked once. */
async function needVault(rest) {
  const { connected, provider } = await rest('/vault')
  const result = connected ? await checkVault(rest, provider) : null

  if (!result?.read) {
    throw new SetupError(
      'create the project',
      connected
        ? `Hermes cannot read from ${VAULT_NAME[provider]} any more. ${result.detail} Open ${PROJECTS_TITLE} and connect the vault again.`
        : `Connect a vault first. You can do that under ${PROJECTS_TITLE}.`
    )
  }
}

/** Create the Project Manager of an approved proposal, or the CEO when there is no request. Only the last
 *  step saves the project and the approval, so a failure before it can be undone completely. */
async function setUp(rest, { leftover, request = null }) {
  if (leftover) {
    await undoSetup(rest, leftover)
  }

  if (request) {
    await needVault(rest)
  }

  const setup = await post(rest, '/setups', { request })
  let step = 'create the agent'

  try {
    await host.request(
      'profiles.create',
      { name: setup.agent, description: setup.description, soul: setup.soul, no_alias: true },
      CREATE_TIMEOUT_MS
    )
    step = request ? 'create the project folder' : 'prepare the agent'
    await post(rest, `/setups/${setup.id}/files`)
    // The name Hermes shows for the agent. Not worth failing for.
    await host
      .request('profiles.configure', { name: setup.agent, ui_meta: { 'hermes-bots': { title: setup.title } } })
      .catch(() => undefined)
    step = 'limit the tools of the agent'
    await limit(setup)
    step = 'switch the plugin on for the agent'
    await host.request(
      'plugins.manage',
      { action: 'toggle', name: 'pm-hub', enable: true, profile: setup.agent },
      CREATE_TIMEOUT_MS
    )
    step = 'save the setup'

    return await post(rest, `/setups/${setup.id}/finish`)
  } catch (error) {
    let left = 'Nothing was left behind.'

    try {
      await undoSetup(rest, setup.id)
    } catch (failure) {
      left = `Undoing it failed too: ${reason(failure)}`
    }

    throw new SetupError(step, `${reason(error)} ${left}`)
  }
}

/** Open the first chat of a new agent and send its first message. */
async function startAgent(rest, start) {
  const chat = await host.request('session.create', { profile: start.agent, title: start.title, cwd: start.cwd })
  const session = chat.stored_session_id || chat.session_id
  const save = started => post(rest, `/agents/${start.agent}/chat`, { session_id: session, started })

  await save(false)
  await host.request('prompt.submit', {
    session_id: session,
    profile: start.agent,
    text: start.message,
    submission_id: start.submission_id
  })
  await save(true)

  return session
}

// --- searchable tables ------------------------------------------------------------------------------

// Hermes' stylesheet has only the classes Hermes uses itself, so what it lacks is here. A narrow table hides its
// less important columns: `hide` is the width in rem below which a column goes.
const TABLE_CSS = `
.pm-hub-table { container-type: inline-size; min-height: 12rem; scroll-padding-top: 2.5rem; }
.pm-hub-table table { table-layout: fixed; border-collapse: separate; border-spacing: 0; }
.pm-hub-table th { position: sticky; top: 0; z-index: 1; background: var(--ui-bg-editor); }
.pm-hub-table tbody tr { cursor: pointer; }
.pm-hub-table tbody tr:hover, .pm-hub-table tbody tr:focus-within { background: var(--ui-row-hover-background); }
.pm-hub-table tbody tr:has([data-row]:focus-visible) { outline: 1px solid var(--ui-accent); outline-offset: -1px; }
.pm-hub-table [data-row] { outline: none; }
${[74, 60, 56, 48, 36].map(rem => `@container (width < ${rem}rem) { .pm-hub-hide-${rem} { display: none; } }`).join('\n')}
`

const NO_VIEW = { search: '', sort: null }

const compare = (a, b) =>
  typeof a === 'string' ? a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }) : a - b

/** The rows in the order of a clicked header, or as they came. */
function sorted(rows, columns, sort) {
  const value = columns.find(column => column.id === sort?.id)?.sort

  return value ? [...rows].sort((a, b) => compare(value(a), value(b)) * (sort.down ? -1 : 1)) : rows
}

/** The next click on a header: its first direction, the other one, then the default order again. */
function nextSort({ down = false, id }, sort) {
  if (sort?.id !== id) {
    return { id, down }
  }

  return sort.down === down ? { id, down: !down } : null
}

/** "/" puts the cursor into the search bar, unless somebody types or a window is open. */
function useSlash(input) {
  useEffect(() => {
    const focus = event => {
      if (
        event.key !== '/' ||
        event.defaultPrevented ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        isEditableTarget(event.target) ||
        document.querySelector(OVERLAY_SURFACE_SELECTOR) ||
        !input.current?.offsetParent
      ) {
        return
      }

      event.preventDefault()
      input.current.focus()
    }

    window.addEventListener('keydown', focus)

    return () => window.removeEventListener('keydown', focus)
  }, [input])
}

const ARROWS = { ArrowDown: 1, ArrowUp: -1 }

/** From a row to the next one, or from the search bar to the first one. */
function onArrow(event) {
  const step = ARROWS[event.key]

  if (step) {
    const rows = [...event.currentTarget.closest('.pm-hub-search').querySelectorAll('[data-row]')]

    event.preventDefault()
    rows[Math.max(rows.indexOf(event.currentTarget) + step, 0)]?.focus()
  }
}

/** A search bar above a table that scrolls by itself, below a header row that stays.
 *
 *  A column has: id, label, cell(row), and as needed width, sort(row), down (the first click sorts downwards),
 *  hide, title(row), `opens` for the one whose text opens the row, `own` when its buttons are not the row's, and
 *  `bare` when the header shows no label.
 *  `kept` is a state of the page, for a search that must outlive this table. */
function SearchTable({ children, columns, empty, kept, keyOf, label, noMatch, onOpen, rows, words }) {
  const own = useState(NO_VIEW)
  const [view, setView] = kept || own
  const [current, setCurrent] = useState(null)
  const input = useRef(null)
  const wanted = view.search.trim().toLowerCase()
  const shown = sorted(rows.filter(row => words(row).join('\n').toLowerCase().includes(wanted)), columns, view.sort)
  // The tab key stops at one row only. The arrow keys go on from there.
  const stop = shown.some(row => keyOf(row) === current) ? current : shown.length ? keyOf(shown[0]) : null
  const hidden = column => (column.hide ? ` pm-hub-hide-${column.hide}` : '')

  useSlash(input)

  const head = column => {
    const sort = view.sort?.id === column.id ? view.sort : null

    return jsx(
      'th',
      {
        'aria-label': column.label,
        'aria-sort': sort ? (sort.down ? 'descending' : 'ascending') : undefined,
        className: `${CELL} font-medium${hidden(column)}`,
        scope: 'col',
        style: { width: column.width },
        children: column.sort
          ? jsxs('button', {
              className: 'text-left font-medium',
              onClick: () => setView({ ...view, sort: nextSort(column, view.sort) }),
              type: 'button',
              children: [column.label, sort ? (sort.down ? ' ↓' : ' ↑') : '']
            })
          : column.bare
            ? null
            : column.label
      },
      column.id
    )
  }

  const cell = (row, column) =>
    jsx(
      'td',
      {
        className: `${CELL}${column.own ? '' : ' truncate'}${column.opens ? ' font-medium' : ' text-(--ui-text-secondary)'}${hidden(column)}`,
        onClick: column.own ? event => event.stopPropagation() : undefined,
        title: column.title?.(row),
        children: column.opens
          ? // The click goes on to the row, so that the row opens once.
            jsx(RowButton, {
              className: 'block w-full truncate text-left',
              'data-row': true,
              onFocus: () => setCurrent(keyOf(row)),
              onKeyDown: onArrow,
              tabIndex: keyOf(row) === stop ? 0 : -1,
              children: column.cell(row)
            })
          : column.cell(row)
      },
      column.id
    )

  return jsxs('div', {
    className: 'pm-hub-search flex min-h-0 flex-1 flex-col gap-3',
    children: [
      jsx('style', { children: TABLE_CSS }),
      jsxs('div', {
        className: 'flex shrink-0 flex-wrap items-center gap-3',
        children: [
          jsx(SearchField, {
            'aria-label': label,
            containerClassName: 'w-full max-w-sm',
            escapeClears: true,
            inputRef: input,
            onChange: search => setView({ ...view, search }),
            onKeyDown: event => event.key === 'ArrowDown' && onArrow(event),
            placeholder: `${label} ( / )`,
            value: view.search,
            variant: 'box'
          }),
          children
        ]
      }),
      shown.length
        ? jsx('div', {
            className: 'pm-hub-table flex-1 overflow-auto',
            children: jsxs('table', {
              className: 'w-full text-sm',
              children: [
                jsx('thead', {
                  className: 'text-xs text-(--ui-text-tertiary)',
                  children: jsx('tr', { children: columns.map(head) })
                }),
                jsx('tbody', {
                  children: shown.map(row =>
                    jsx(
                      'tr',
                      { onClick: () => onOpen(row), children: columns.map(column => cell(row, column)) },
                      keyOf(row)
                    )
                  )
                })
              ]
            })
          })
        : wanted && rows.length
          ? jsx(EmptyState, { title: noMatch })
          : empty
    ]
  })
}

const exactTime = time => fmtDateTime.format(new Date(time))

// --- Company Projects ------------------------------------------------------------------------------

const PROJECT_STATUS = {
  planning: 'Planning',
  working: 'Working',
  waiting: 'Waiting for you',
  paused: 'Paused',
  stalled: 'Stalled',
  finished: 'Done'
}
const PROJECT_BADGE = {
  planning: 'muted',
  working: 'default',
  waiting: 'warn',
  paused: 'warn',
  stalled: 'destructive',
  finished: 'outline'
}
// A project whose plan was approved before version 0.8 has no notes about its work, and shows its status.
const stateOf = project => (project.status === 'working' && project.work?.state) || project.status

const openAgentChat = agent => host.openSession(agent.chat_session, { profile: agent.agent })
const managerOf = project => ({ agent: project.project_manager, chat_session: project.chat_session })

function fileSize(bytes) {
  return bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`
}

const bytesOf = base64 => Uint8Array.from(atob(base64), letter => letter.charCodeAt(0))

function saveFile({ base64, name, parts = [bytesOf(base64)] }) {
  const address = URL.createObjectURL(new Blob(parts))
  const link = Object.assign(document.createElement('a'), { download: name, href: address })

  link.click()
  setTimeout(() => URL.revokeObjectURL(address), 10_000)
}

function Section({ children, title }) {
  return jsxs('section', {
    className: 'flex flex-col gap-2',
    children: [jsx('h2', { className: 'text-sm font-semibold', children: title }), children]
  })
}

const quiet = text => jsx('p', { className: 'text-sm text-(--ui-text-tertiary)', children: text })

/** The chat with an agent, or the button that starts an agent whose first message was never sent. */
function ChatButton({ agent, label, onStart, start }) {
  return start
    ? jsx(Button, { onClick: () => onStart(start), size: 'sm', children: 'Start the agent' })
    : jsx(Button, { onClick: () => attempt(() => openAgentChat(agent)), size: 'sm', children: label })
}

function CeoBar({ busy, ceo, onCreate, onStart, setup }) {
  if (ceo) {
    return jsx(ChatButton, { agent: ceo, label: 'Talk to the CEO', onStart, start: ceo.start })
  }

  const running = busy || (setup && !setup.late)

  return jsx(Button, {
    disabled: Boolean(running),
    onClick: () => onCreate(setup?.id),
    size: 'sm',
    children: running ? 'Creating the CEO…' : 'Create the CEO'
  })
}

const isPath = (text, parts) =>
  /^(file:|~?\.{0,2}[\\/]|[a-z]:[\\/])/i.test(text) ||
  /\.[a-z]\w{0,5}[.!?]*$/i.test(parts.at(-1)) ||
  (parts.length > 1 && /[\\/]$/.test(text)) ||
  (parts.length > 2 && !parts.every(part => /^\d+[.!?]*$/.test(part)))

/** A text for the list: a path becomes the name at its end. Web addresses, "and/or" and dates stay. */
function withoutPaths(text) {
  return text.replace(/\w+:\/\/\S+|(?:\b[a-z]:)?[^\s"'`()[\]<>,;:|]*[\\/][^\s"'`()[\]<>,;|]*/gi, found => {
    const parts = found.split(/[\\/]+/).filter(Boolean)

    return parts.length && !/^(?!file:)\w+:\/\//i.test(found) && isPath(found, parts) ? parts.at(-1) : found
  })
}

const PROJECT_FILTER = {
  all: { label: 'All', none: 'No projects yet', has: row => !row.archived_at },
  working: { label: 'Working', none: 'No project is being worked on', has: row => !row.archived_at && row.status !== 'finished' },
  waiting: { label: 'Waiting for you', none: 'Nothing is waiting for you', has: row => !row.archived_at && row.needs_you > 0 },
  finished: { label: 'Done', none: 'No finished projects', has: row => !row.archived_at && row.status === 'finished' },
  archived: { label: 'Archived', none: 'No archived projects', has: row => Boolean(row.archived_at) }
}

const statusOf = project =>
  project.deletion ? DELETION_INCOMPLETE : project.archived_at ? 'Archived' : PROJECT_STATUS[stateOf(project)]

/** The employees of a project with their mode. Right after an update the server part can still send none. */
const staffOf = (row, between = ', ') =>
  (row.employees || []).map(({ mode_name: mode, name }) => `${name} (${mode})`).join(between) || 'None'

const PROJECT_COLUMNS = [
  { id: 'name', label: 'Project', opens: true, cell: row => row.name, title: row => row.name, sort: row => row.name },
  {
    id: 'manager',
    label: 'Project Manager',
    width: '9.5rem',
    hide: 48,
    cell: row => row.project_manager || 'None',
    title: row => row.project_manager || undefined,
    sort: row => row.project_manager || ''
  },
  {
    id: 'employees',
    label: 'Employees',
    width: '10rem',
    hide: 74,
    cell: row => staffOf(row),
    title: row => staffOf(row, '\n'),
    sort: row => (row.employees || []).length
  },
  {
    id: 'report',
    label: 'Latest report',
    width: '26%',
    hide: 36,
    cell: row => row.shortReport || 'No report yet',
    title: row => row.shortReport || undefined,
    sort: row => row.shortReport
  },
  {
    id: 'open',
    label: 'Open requests',
    width: '7.5rem',
    down: true,
    cell: row => (row.needs_you ? jsx(Badge, { variant: 'warn', children: row.needs_you }) : '0'),
    sort: row => row.needs_you
  },
  {
    id: 'updated',
    label: 'Updated',
    width: '6rem',
    down: true,
    hide: 56,
    cell: row => formatAgo(row.updated_at, AGO),
    title: row => exactTime(row.updated_at),
    sort: row => row.updated_at
  },
  {
    id: 'status',
    label: 'Status',
    width: '11rem',
    cell: row =>
      jsx(Badge, {
        variant: row.deletion ? 'destructive' : row.archived_at ? 'muted' : PROJECT_BADGE[stateOf(row)],
        children: statusOf(row)
      }),
    sort: statusOf
  }
]

// The archived list has a button in each row, so these make room for the project's name.
const NOT_ARCHIVED = new Set(['manager', 'employees', 'open'])

/** What the list shows. No time of the last change is saved, so it is the latest one the page knows of: a report,
 *  a request and its answer, a task, the archiving or the start. */
function projectRows(projects, requests) {
  const times = {}

  for (const { answered_at: answered, closed_at: closed, created_at: created, project } of requests) {
    times[project] = Math.max(times[project] || 0, created || 0, answered || 0, closed || 0)
  }

  return projects
    .map(row => ({
      ...row,
      shortReport: withoutPaths(row.report || ''),
      updated_at: Math.max(times[row.project] || 0, row.created_at || 0, row.reported_at || 0, row.archived_at || 0, row.tasks_changed_at || 0)
    }))
    .sort((a, b) => (b.needs_you > 0) - (a.needs_you > 0) || b.updated_at - a.updated_at)
}

function ProjectList({ beside, filter, hasCeo, kept, onDelete, onFilter, onOpen, projects, requests }) {
  const rows = projectRows(projects, requests)
  const first = hasCeo
    ? 'Tell the CEO what you want to achieve.'
    : 'Create the CEO first. Then tell the CEO what you want to achieve.'

  if (!rows.length) {
    return jsx(EmptyState, { title: 'No projects yet', description: first })
  }

  return jsx(SearchTable, {
    columns: filter === 'archived' ? [...PROJECT_COLUMNS.filter(({ id }) => !NOT_ARCHIVED.has(id)), deleteColumn(onDelete)] : PROJECT_COLUMNS,
    empty: jsx(EmptyState, { title: PROJECT_FILTER[filter].none, description: filter === 'all' ? first : undefined }),
    kept,
    keyOf: row => row.project,
    label: 'Search projects',
    noMatch: 'No project matches your search',
    onOpen: row => onOpen(row.project),
    rows: rows.filter(PROJECT_FILTER[filter].has),
    words: row => [row.name, row.project_manager || '', staffOf(row), row.shortReport, statusOf(row)],
    children: jsxs(Fragment, {
      children: [
        beside,
        jsx('div', {
          className: 'max-w-full overflow-x-auto',
          children: jsx(SegmentedControl, {
            onChange: onFilter,
            options: Object.entries(PROJECT_FILTER).map(([id, { has, label }]) => ({ id, label: `${label} (${rows.filter(has).length})` })),
            sizing: 'content',
            value: filter
          })
        })
      ]
    })
  })
}

/** The requests of one project. The order is the one of the CEO Inbox. */
function RequestTable({ requests, ...actions }) {
  const decision = request => DECISION[request.decision] || ''
  const columns = [
    {
      id: 'priority',
      label: 'Priority',
      width: '5.5rem',
      own: true,
      cell: request => jsx(PriorityMenu, { onChange: actions.onPriority, request })
    },
    {
      id: 'subject',
      label: 'Subject',
      opens: true,
      cell: request => request.subject,
      title: request => `${request.subject}\n\n${request.body}`
    },
    { id: 'kind', label: 'Kind', width: '7rem', hide: 60, cell: request => KIND[request.kind] },
    { id: 'decision', label: 'Decision', width: '9.5rem', hide: 56, cell: decision },
    {
      id: 'age',
      label: 'Age',
      width: '5.5rem',
      hide: 48,
      cell: request => formatAgo(request.created_at, AGO),
      title: request => exactTime(request.created_at)
    },
    {
      id: 'status',
      label: 'Status',
      width: '7rem',
      hide: 36,
      cell: request => jsx(Badge, { variant: STATUS_BADGE[request.status], children: STATUS[request.status] })
    },
    {
      id: 'actions',
      label: 'Actions',
      width: '9rem',
      bare: true,
      own: true,
      cell: request =>
        jsx('div', { className: 'flex justify-end gap-1', children: jsx(RequestActions, { ...actions, request }) })
    }
  ]

  return jsx(SearchTable, {
    columns,
    empty: quiet('No requests yet.'),
    keyOf: request => request.id,
    label: 'Search requests',
    noMatch: 'No request matches your search',
    onOpen: request => attempt(() => openChat(request)),
    rows: requests,
    words: request => [
      request.subject,
      PRIORITY[request.priority],
      KIND[request.kind],
      decision(request),
      STATUS[request.status]
    ]
  })
}

const fileType = path => /[^/.][^/]*\.([^./]+)$/.exec(path)?.[1].toUpperCase() || 'File'

function ProjectFiles({ files, more, onOpen, onSave }) {
  const columns = [
    { id: 'name', label: 'Name', opens: true, cell: file => file.path, title: file => file.path, sort: file => file.path },
    { id: 'type', label: 'Type', width: '5.5rem', hide: 48, cell: file => fileType(file.path) },
    { id: 'size', label: 'Size', width: '5.5rem', down: true, cell: file => fileSize(file.size), sort: file => file.size },
    {
      id: 'changed',
      label: 'Changed',
      width: '6.5rem',
      down: true,
      hide: 36,
      cell: file => formatAgo(file.changed_at, AGO),
      title: file => exactTime(file.changed_at),
      sort: file => file.changed_at
    },
    {
      id: 'download',
      label: 'Download',
      width: '7rem',
      own: true,
      cell: file =>
        jsx(Button, {
          'aria-label': `Download ${file.path}`,
          onClick: () => onSave(file.path),
          size: 'xs',
          variant: 'secondary',
          children: 'Download'
        })
    }
  ]

  return jsxs(Fragment, {
    children: [
      jsx(SearchTable, {
        columns,
        empty: quiet('No files yet.'),
        keyOf: file => file.path,
        label: 'Search files',
        noMatch: 'No file matches your search',
        onOpen: file => onOpen(file.path),
        rows: files,
        words: file => [file.path, fileType(file.path)]
      }),
      more ? quiet('Only the first files are shown.') : null
    ]
  })
}

/** The brief as Hermes shows a chat message, but without pictures and with links only to public web pages. */
function Brief({ text }) {
  return jsx('div', {
    className: 'max-w-3xl text-sm',
    'data-selectable-text': 'true',
    // Hermes would read tags in the text as HTML. A word joiner after each "<" keeps them plain, visible text.
    children: jsx(MessageTextContent, { media: false, previewOnly: true, text: text.replaceAll('<', '<\u2060') })
  })
}

// --- the board --------------------------------------------------------------------------------------

const TASK_STATUS = { todo: 'To do', in_progress: 'In progress', in_review: 'In review', waiting: 'Waiting for you', done: 'Done' }
const TASK_BADGE = { todo: 'muted', in_progress: 'default', in_review: 'default', waiting: 'warn', done: 'outline' }
const REVIEW = { approve: 'Approved', send_back: 'Sent back', ask_ceo: 'Handed to the CEO' }
const OLD_MS = 14 * 24 * 60 * 60 * 1000

const BOARD_CSS = `
.pm-hub-board { display: grid; grid-template-columns: repeat(5, minmax(11rem, 1fr)); grid-template-rows: minmax(0, 1fr); gap: 0.75rem; min-height: 14rem; }
.pm-hub-column { display: flex; flex-direction: column; min-height: 0; border-radius: 6px; background: var(--ui-bg-tertiary); }
.pm-hub-cards { flex: 1; min-height: 0; overflow-y: auto; padding: 0 0.5rem 0.5rem; }
.pm-hub-card { display: block; width: 100%; margin-bottom: 0.5rem; padding: 0.5rem 0.625rem; text-align: left; border: 1px solid var(--ui-stroke-secondary); border-radius: 6px; background: var(--ui-bg-editor); }
.pm-hub-card:hover { background: var(--ui-row-hover-background); }
.pm-hub-card:focus-visible { outline: 1px solid var(--ui-accent); outline-offset: -1px; }
`

/** What a card says about its reviews, or nothing. */
function ReviewMarks({ task }) {
  const ceo = task.with_ceo && task.status === 'in_review'

  return ceo || task.sent_back
    ? jsxs('span', {
        className: 'flex flex-wrap gap-1',
        children: [
          ceo ? jsx(Badge, { variant: 'warn', children: 'Waiting for CEO' }) : null,
          task.sent_back ? jsx(Badge, { variant: 'muted', children: `Sent back ${task.sent_back}×` }) : null
        ]
      })
    : null
}

/** What was said about a task over time: one line with who or what and when, and the words below. */
function Said({ entries, none }) {
  return entries.length
    ? jsx('ul', {
        className: 'flex flex-col gap-2 text-sm',
        children: entries.map(({ at, head, text }, index) =>
          jsxs(
            'li',
            {
              children: [
                jsx('p', { className: 'text-xs text-(--ui-text-tertiary)', children: `${head} · ${exactTime(at)}` }),
                jsx('p', { className: 'whitespace-pre-wrap wrap-anywhere', children: withoutPaths(text) })
              ]
            },
            index
          )
        )
      })
    : quiet(none)
}

/** One task in full, with the ways to its chat and to the request it is about. */
function TaskDetail({ onClose, task }) {
  const part = (title, children) => jsx(Section, { title, children })

  return jsx(Dialog, {
    onOpenChange: open => open || onClose(),
    open: true,
    children: jsxs(DialogContent, {
      className: 'max-w-2xl',
      children: [
        jsx(DialogHeader, { children: jsx(DialogTitle, { className: 'wrap-anywhere', children: withoutPaths(task.title) }) }),
        jsxs('div', {
          className: 'flex flex-wrap items-center gap-3 text-xs text-(--ui-text-tertiary)',
          children: [
            jsx(Badge, { variant: TASK_BADGE[task.status], children: TASK_STATUS[task.status] }),
            task.agent,
            jsx('span', { title: exactTime(task.updated_at), children: `changed ${formatAgo(task.updated_at, AGO)}` }),
            jsx(ReviewMarks, { task })
          ]
        }),
        jsxs('div', {
          className: 'flex max-h-[60vh] flex-col gap-4 overflow-auto',
          children: [
            part(
              'Description',
              jsx('p', { className: 'whitespace-pre-wrap wrap-anywhere text-sm', children: withoutPaths(task.description) })
            ),
            part(
              'Notes',
              jsx(Said, {
                entries: task.notes.map(({ at, note, status }) => ({ at, head: TASK_STATUS[status], text: note })),
                none: 'No notes yet.'
              })
            ),
            task.reviews.length
              ? part(
                  'Reviews',
                  jsx(Said, {
                    entries: task.reviews.map(({ at, by, comment, decision }) => ({ at, head: `${REVIEW[decision]} by ${by}`, text: comment }))
                  })
                )
              : null
          ]
        }),
        jsxs('div', {
          className: 'flex flex-wrap justify-end gap-3',
          children: [
            task.session_id
              ? jsx(Button, {
                  onClick: () => attempt(() => openChat(task)),
                  size: 'sm',
                  variant: 'secondary',
                  children: 'Open the chat'
                })
              : null,
            task.request
              ? jsx(Button, { onClick: () => openRequest(task), size: 'sm', children: 'Open the request' })
              : null
          ]
        })
      ]
    })
  })
}

function BoardColumn({ onOpen, status, tasks }) {
  const [older, setOlder] = useState(false)
  // The latest result first. The other columns keep the order of the plan.
  const all = status === 'done' ? [...tasks].sort((a, b) => b.updated_at - a.updated_at) : tasks
  const recent = status === 'done' ? all.filter(task => Date.now() - task.updated_at <= OLD_MS) : all
  const shown = older ? all : recent
  const hidden = all.length - recent.length

  return jsxs('section', {
    'aria-label': TASK_STATUS[status],
    className: 'pm-hub-column',
    children: [
      jsxs('h2', {
        className: 'flex shrink-0 items-center gap-2 px-3 py-2 text-xs font-semibold',
        children: [TASK_STATUS[status], jsx('span', { className: 'text-(--ui-text-tertiary)', children: all.length })]
      }),
      jsxs('div', {
        className: 'pm-hub-cards',
        children: [
          ...shown.map(task =>
            jsxs(
              RowButton,
              {
                className: 'pm-hub-card',
                onClick: () => onOpen(task.id),
                children: [
                  jsx('span', { className: 'block wrap-anywhere text-sm font-medium', children: withoutPaths(task.title) }),
                  jsx('span', {
                    className: 'block truncate text-xs text-(--ui-text-tertiary)',
                    title: exactTime(task.updated_at),
                    children: `${task.agent} · ${formatAgo(task.updated_at, AGO)}`
                  }),
                  jsx(ReviewMarks, { task })
                ]
              },
              task.id
            )
          ),
          hidden
            ? jsx(Button, {
                onClick: () => setOlder(!older),
                size: 'xs',
                variant: 'secondary',
                children: older ? 'Hide older' : `Show older (${hidden})`
              })
            : null
        ]
      })
    ]
  })
}

function BoardColumns({ project, rest, search }) {
  const [open, setOpen] = useState(null)
  const { data, isError } = useQuery({
    // Below the key of the projects, so everything that refreshes them refreshes the board too.
    queryKey: [...PROJECTS, project.project, 'tasks'],
    queryFn: () => rest(`/projects/${project.project}/tasks`),
    refetchInterval: INBOX_POLL_MS
  })

  if (!data) {
    return isError ? jsx(EmptyState, { title: 'Could not load the tasks', description: LOAD_HELP }) : jsx(Loader, {})
  }

  const wanted = search.trim().toLowerCase()
  const shown = data.tasks.filter(task => withoutPaths(task.title).toLowerCase().includes(wanted))
  const task = data.tasks.find(row => row.id === open)
  let body

  if (!data.tasks.length) {
    body = jsx(EmptyState, { title: 'No tasks yet.', description: 'Tasks appear once the plan is approved.' })
  } else if (!shown.length) {
    body = jsx(EmptyState, { title: 'No task matches your search' })
  } else {
    body = jsx('div', {
      className: 'pm-hub-board flex-1 overflow-x-auto',
      children: Object.keys(TASK_STATUS).map(status =>
        jsx(BoardColumn, { onOpen: setOpen, status, tasks: shown.filter(row => row.status === status) }, status)
      )
    })
  }

  return jsxs(Fragment, {
    children: [
      jsx('style', { children: BOARD_CSS }),
      isError ? jsx(OutOfDate, {}) : null,
      body,
      // Outside the columns, so that it stays open while its card moves.
      task ? jsx(TaskDetail, { onClose: () => setOpen(null), task }) : null
    ]
  })
}

/** The tasks of one project, below a search bar. `beside` goes next to the search bar, `corner` to the other side. */
function Board({ beside = null, corner = null, project, rest }) {
  const [search, setSearch] = useState('')
  const input = useRef(null)

  useSlash(input)

  return jsxs('div', {
    className: 'flex min-h-0 flex-1 flex-col gap-3',
    children: [
      jsxs('div', {
        className: 'flex shrink-0 flex-wrap items-center gap-3',
        children: [
          jsx(SearchField, {
            'aria-label': 'Search tasks',
            containerClassName: 'w-full max-w-sm',
            escapeClears: true,
            inputRef: input,
            onChange: setSearch,
            placeholder: 'Search tasks ( / )',
            value: search,
            variant: 'box'
          }),
          beside,
          jsx('span', { className: 'flex-1' }),
          corner
        ]
      }),
      jsx(BoardColumns, { project, rest, search }, project.project)
    ]
  })
}

function ViewSwitch({ onChange, value }) {
  return jsx(SegmentedControl, {
    onChange,
    options: [
      { id: 'list', label: 'List' },
      { id: 'kanban', label: 'Kanban' }
    ],
    value
  })
}

/** The board of one project inside Company Projects, with the picker that switches the project. `rows` come in the
 *  order of the list: projects that wait for the owner first, then the one updated last. */
function ProjectBoards({ beside, onOpen, rest, rows, storage }) {
  const first = rows.find(row => !row.archived_at) || rows[0]
  // Kept from the first look on, so the board does not jump when another project changes.
  const [picked, setPicked] = useState(storage.get('board', null) ?? first.project)
  const project = rows.find(row => row.project === picked) || first
  const choices = [...rows].sort((a, b) => Boolean(a.archived_at) - Boolean(b.archived_at) || compare(a.name, b.name))

  const pick = slug => {
    storage.set('board', slug)
    setPicked(slug)
  }

  return jsx(Board, {
    beside,
    corner: jsxs('div', {
      className: 'flex items-center gap-3',
      children: [
        jsxs(Select, {
          onValueChange: pick,
          value: project.project,
          children: [
            jsx(SelectTrigger, { 'aria-label': 'Project', className: 'w-52', children: jsx(SelectValue, {}) }),
            jsx(SelectContent, {
              children: choices.map(row => jsx(SelectItem, { hint: statusOf(row), value: row.project, children: row.name }, row.project))
            })
          ]
        }),
        jsx(Button, { onClick: () => onOpen(project.project), size: 'sm', variant: 'secondary', children: 'Open project' })
      ]
    }),
    project,
    rest
  })
}

const MODE = { read: 'Read', 'read-write': 'Read and write' }

/** The folders the owner opened for the Project Manager, besides its own. */
function Grants({ grants, onRevoke }) {
  return jsx('ul', {
    children: grants.map(grant =>
      jsxs(
        'li',
        {
          className: 'flex items-center gap-3 border-b border-(--ui-stroke-secondary) py-1 text-sm',
          children: [
            jsx('span', { className: 'min-w-0 flex-1 break-all', children: grant.folder }),
            jsx('span', {
              className: 'shrink-0 text-xs text-(--ui-text-tertiary)',
              children: `${MODE[grant.mode]} · ${grant.ends_at ? `until ${fmtDateTime.format(new Date(grant.ends_at))}` : 'no end date'}`
            }),
            jsx(Button, {
              'aria-label': `Revoke access to ${grant.folder}`,
              onClick: () => onRevoke(grant),
              size: 'xs',
              variant: 'secondary',
              children: 'Revoke'
            })
          ]
        },
        grant.request
      )
    )
  })
}

const STAFF_EVENT = { hired: 'hired as', mode: 'is now', released: 'released' }

/** What the owner allows: how many employees, and how many of them at work at once. */
function StaffLimits({ onSave, project }) {
  const [typed, setTyped] = useState(null)
  const values = typed || { employees: String(project.max_employees), working: String(project.max_working) }
  const valid = /^\d+$/.test(values.employees) && /^\d+$/.test(values.working) && +values.employees <= 20 && +values.working >= 1 && +values.working <= 20
  const field = (key, label) =>
    jsxs('label', {
      className: 'flex items-center gap-2 text-sm',
      children: [
        label,
        jsx(Input, {
          className: 'w-16',
          inputMode: 'numeric',
          onChange: event => setTyped({ ...values, [key]: event.target.value.trim() }),
          value: values[key]
        })
      ]
    })

  return jsxs('div', {
    className: 'flex flex-wrap items-center gap-4',
    children: [
      field('employees', 'Employees at most (0 to 20)'),
      field('working', 'At work at the same time (1 to 20)'),
      typed
        ? jsx(Button, {
            disabled: !valid,
            onClick: () => onSave({ employees: +values.employees, working: +values.working }).then(() => setTyped(null)),
            size: 'sm',
            children: 'Save'
          })
        : null
    ]
  })
}

/** Who works for the project, with which access, who decided it, and the limits. */
function Employees({ log, onLimits, project }) {
  const staff = project.employees || []

  return jsxs('div', {
    className: 'flex max-w-3xl flex-col gap-3',
    children: [
      staff.length
        ? jsx('ul', {
            children: staff.map(({ agent, approved_by: by, extra, hired_at: hired, job, mode_name: mode, name, open_tasks: tasks }) =>
              jsxs(
                'li',
                {
                  className: 'flex flex-col gap-1 border-b border-(--ui-stroke-secondary) py-2 text-sm',
                  children: [
                    jsxs('div', {
                      className: 'flex flex-wrap items-center gap-2',
                      children: [
                        jsx('span', { className: 'font-medium', title: agent, children: name }),
                        jsx(Badge, { variant: extra ? 'warn' : 'muted', children: mode }),
                        jsx('span', {
                          className: 'text-xs text-(--ui-text-tertiary)',
                          children: hired ? `${counted(tasks, 'open task')} · approved by ${by === 'owner' ? 'you' : 'the CEO'}` : 'Is being created…'
                        })
                      ]
                    }),
                    jsx('p', { className: 'wrap-anywhere', children: withoutPaths(job) }),
                    extra ? jsx('p', { className: 'wrap-anywhere text-xs text-(--ui-text-secondary)', children: `Extra: ${extra}` }) : null
                  ]
                },
                agent
              )
            )
          })
        : quiet('No employees. The Project Manager asks the CEO when it needs one.'),
      project.max_employees === undefined || project.archived_at ? null : jsx(StaffLimits, { onSave: onLimits, project }),
      log?.length
        ? jsxs('details', {
            className: 'text-sm',
            children: [
              jsx('summary', { children: 'History' }),
              jsx('ul', {
                children: log.map(({ at, decided_by: by, event, extra, id, mode_name: mode, name }) =>
                  jsx(
                    'li',
                    {
                      className: 'text-xs text-(--ui-text-secondary) wrap-anywhere',
                      children:
                        `${exactTime(at)}: ${name} ${STAFF_EVENT[event]}${event === 'released' ? '' : ` ${mode}`}` +
                        `${extra && event !== 'released' ? ` (${extra})` : ''}, decided by ${by === 'owner' ? 'you' : 'the CEO'}`
                    },
                    id
                  )
                )
              })
            ]
          })
        : null
    ]
  })
}

const PROJECT_TABS = { overview: 'Overview', board: 'Board', requests: 'Requests', files: 'Files', brief: 'Brief' }

/** How the work on the approved plan stands, and the button that continues it. */
function Work({ onContinue, project }) {
  const { goal_turns: most, last_activity: last, restarted_at: restarted, resumed_at: resumed, state, turns, why } = project.work
  const lines = [
    why,
    `Last activity: ${formatAgo(last, AGO)}. Turns since your last answer: ${turns} of ${most}.`,
    restarted ? `Hermes was restarted at ${exactTime(restarted)}. The work went on at ${exactTime(resumed)}.` : ''
  ].filter(Boolean)

  return jsxs('div', {
    className: 'flex flex-col items-start gap-2 text-sm',
    children: [
      ...lines.map(line => jsx('p', { className: 'max-w-3xl wrap-anywhere', children: line }, line)),
      ['paused', 'stalled'].includes(state) && !project.archived_at
        ? jsx(Button, { onClick: () => onContinue(project), size: 'sm', children: 'Continue the work' })
        : null
    ]
  })
}

function ProjectPage({ inbox, onArchive, onBack, onContinue, onDelete, onLimits, onRevoke, onStart, project, rest }) {
  const [tab, setTab] = useState('overview')
  const [file, setFile] = useState(null)
  const { data, isError } = useQuery({
    queryKey: [...PROJECTS, project.project],
    queryFn: () => rest(`/projects/${project.project}`),
    refetchInterval: POLL_MS
  })
  const read = path => rest(`/projects/${project.project}/file?path=${encodeURIComponent(path)}`)
  // Right after an update the server part can still be the old one, which sends no grants.
  const grants = data?.grants || []
  const missing = isError ? quiet('Could not load this.') : jsx(Loader, {})
  const files = data ? `${data.files.length}${data.more ? ' or more' : ''}` : isError ? 'unknown' : '…'
  const panels = {
    overview: () =>
      jsxs(Fragment, {
        children: [
          project.work && project.status === 'working'
            ? jsx(Section, { title: `Work: ${PROJECT_STATUS[stateOf(project)]}`, children: jsx(Work, { onContinue, project }) })
            : null,
          jsx(Section, {
            title: 'Latest report',
            children: project.report
              ? jsxs('p', {
                  className: 'max-w-3xl whitespace-pre-wrap wrap-anywhere text-sm',
                  children: [
                    project.report,
                    ' ',
                    jsx('span', {
                      className: 'text-(--ui-text-tertiary)',
                      title: exactTime(project.reported_at),
                      children: `(${formatAgo(project.reported_at, AGO)})`
                    })
                  ]
                })
              : quiet('No report yet.')
          }),
          jsx(Section, {
            title: 'At a glance',
            children: jsxs('ul', {
              className: 'text-sm',
              children: [jsx('li', { children: `Open requests: ${project.needs_you}` }), jsx('li', { children: `Files: ${files}` })]
            })
          }),
          jsx(Section, {
            title: 'Employees',
            children: jsx(Employees, { log: data?.staff_log, onLimits: limits => onLimits(project, limits), project })
          }),
          jsx(Section, {
            title: 'Access',
            children: jsxs(Fragment, {
              children: [
                quiet(
                  `${project.project_manager || 'No Project Manager'} works in ${data?.folder || 'the project folder'} and has no shell. ` +
                    (grants.length ? 'You also opened these folders for it:' : 'It cannot read or write any other folder.')
                ),
                grants.length ? jsx(Grants, { grants, onRevoke }) : null
              ]
            })
          })
        ]
      }),
    board: () => jsx(Board, { project, rest }),
    requests: () => inbox,
    files: () =>
      data
        ? jsx(ProjectFiles, {
            files: data.files,
            more: data.more,
            onOpen: path => attempt(async () => setFile(await read(path))),
            onSave: path => attempt(async () => saveFile(await read(path)))
          })
        : missing,
    brief: () => (data ? (data.brief ? jsx(Brief, { text: data.brief }) : quiet('The file brief.md is missing.')) : missing)
  }

  return jsxs(Fragment, {
    children: [
      jsxs('div', {
        className: 'flex shrink-0 flex-wrap items-center gap-3',
        children: [
          jsx(Button, { onClick: onBack, size: 'sm', variant: 'secondary', children: 'All projects' }),
          jsx('h1', { className: 'text-lg font-semibold', children: project.name }),
          jsx(Badge, { variant: PROJECT_BADGE[stateOf(project)], children: PROJECT_STATUS[stateOf(project)] }),
          project.archived_at ? jsx(Badge, { variant: 'muted', children: 'Archived' }) : null,
          project.deletion ? jsx(Badge, { variant: 'destructive', children: DELETION_INCOMPLETE }) : null,
          jsx('span', { className: 'flex-1' }),
          project.project_manager
            ? jsx(ChatButton, {
                agent: managerOf(project),
                label: 'Chat with the Project Manager',
                onStart,
                start: project.start
              })
            : null,
          project.deletion
            ? null
            : jsx(Button, {
                onClick: () => onArchive(project),
                size: 'sm',
                variant: 'secondary',
                children: project.archived_at ? 'Reopen' : 'Archive'
              }),
          jsx(DeleteButton, { onDelete, project })
        ]
      }),
      jsx(Tabs, {
        className: 'max-w-full shrink-0 overflow-x-auto',
        onValueChange: setTab,
        value: tab,
        children: jsx(TabsList, {
          className: 'w-fit',
          children: Object.entries(PROJECT_TABS).map(([id, label]) => jsx(TabsTrigger, { value: id, children: label }, id))
        })
      }),
      // Only this part scrolls, so the header and the tabs stay.
      jsx('div', {
        'aria-label': PROJECT_TABS[tab],
        className: 'flex min-h-0 flex-1 flex-col gap-5 overflow-auto',
        role: 'tabpanel',
        children: panels[tab]()
      }, tab),
      file
        ? jsx(Dialog, {
            onOpenChange: open => open || setFile(null),
            open: true,
            children: jsxs(DialogContent, {
              className: 'max-w-3xl',
              children: [
                jsx(DialogHeader, { children: jsx(DialogTitle, { children: file.name }) }),
                file.text === null
                  ? quiet('This file is not text. Download it to open it.')
                  : jsx('pre', { className: 'max-h-[60vh] overflow-auto whitespace-pre-wrap text-xs', children: file.text })
              ]
            })
          })
        : null
    ]
  })
}

// --- deleting a project ----------------------------------------------------------------------------

const DELETION_INCOMPLETE = 'Deletion incomplete'
// Counting, packing and deleting many files takes a while. Hermes itself ends a request to a plugin after 60 seconds.
const DELETE_TIMEOUT_MS = 70_000
// The steps of the server, in its order: what each one is, and what is true when it is done.
const DELETION_STEPS = {
  check: ['Check that nobody works on the project', 'Checked: nobody works on the project'],
  stop: ['Stop goals and scheduled jobs', 'Goals and scheduled jobs stopped'],
  grants: ['Revoke the grants', 'Grants revoked'],
  requests: ['Close the open requests', 'Open requests closed'],
  tasks: ['Delete the tasks', 'Tasks deleted'],
  agents: ['Delete the agents', 'Agents deleted'],
  folder: ['Delete the project folder', 'Project folder deleted'],
  record: ['Delete the project record', 'Project record deleted']
}

const counted = (number, one, many = `${one}s`) => `${number} ${number === 1 ? one : many}`

/** What the server cannot do by itself: pause goals and scheduled jobs. It checks afterwards that they stand still. */
async function stopWork({ goals, jobs }) {
  for (const goal of goals) {
    await setGoal(goal)
  }

  for (const { agent, id } of jobs) {
    await host.request('cron.manage', { action: 'pause', name: id, profile: agent })
  }
}

/** Delete a project. The server decides each step and does most of them. It hands back what only a page can do, and
 *  looks for itself whether that worked. */
async function deleteProject(rest, project, name, agents) {
  let done = {}

  for (;;) {
    const answer = await rest(`/projects/${project}/deletion`, {
      method: 'POST',
      body: { name, agents, ...done },
      timeoutMs: DELETE_TIMEOUT_MS
    })
    const { todo } = answer

    if (!todo) {
      return answer
    }

    done = { did: todo.agent ? `agent:${todo.agent}` : 'stop' }

    try {
      // The same call that Hermes' own Agents view makes.
      await (todo.agent ? host.deleteProfile(todo.agent) : stopWork(todo.stop))
    } catch (error) {
      done.error = reason(error)
    }
  }
}

/** The whole project folder as one file. It comes in parts, so that a large folder works too. */
async function downloadAll(rest, project) {
  const { id, name, parts: count } = await rest(`/projects/${project}/download`, {
    method: 'POST',
    timeoutMs: DELETE_TIMEOUT_MS
  })
  const parts = []

  for (let part = 0; part < count; part++) {
    parts.push(bytesOf((await rest(`/projects/${project}/download/${id}?part=${part}`, { timeoutMs: DELETE_TIMEOUT_MS })).base64))
  }

  saveFile({ name, parts })
}

function DeleteButton({ onDelete, project }) {
  return project.archived_at
    ? jsx(Button, {
        onClick: () => onDelete(project),
        size: 'sm',
        variant: 'destructive',
        children: project.deletion ? 'Try again' : 'Delete project'
      })
    : null
}

const deleteColumn = onDelete => ({
  id: 'delete',
  label: 'Delete',
  width: '8.5rem',
  bare: true,
  own: true,
  cell: project => jsx(DeleteButton, { onDelete, project })
})

function DeletionList({ lines, title }) {
  return jsx(Section, {
    title,
    children: jsx('ul', {
      className: 'flex list-disc flex-col gap-1 pl-5 text-sm wrap-anywhere',
      children: lines.filter(Boolean).map(line => jsx('li', { children: line }, line))
    })
  })
}

/** One agent that goes, with what goes with it and what reaches outside. */
function agentLine({ agent, channels, chats, jobs, working }) {
  return [
    `Agent ${agent}, with ${counted(chats, 'chat')} and ${counted(jobs, 'scheduled job')}`,
    channels.length ? `. Its messaging channels are cut off: ${channels.join(', ')}` : '. No messaging channels',
    working ? '. It is working right now, so the project cannot be deleted yet.' : '. It is not working right now.'
  ].join('')
}

function DeletionPreview({ preview }) {
  const { agents, folder, record, stays } = preview
  const going = agents.filter(row => row.action === 'delete')

  return jsxs(Fragment, {
    children: [
      jsx(DeletionList, {
        title: 'This is deleted',
        lines: [
          `The project record, with ${[
            counted(record.requests, 'request'),
            counted(record.tasks, 'task'),
            counted(record.grants, 'grant'),
            counted(record.reports, 'report')
          ].join(', ')}`,
          folder.there
            ? `The project folder ${folder.path}, with ${counted(folder.files, 'file')} (${fileSize(folder.size)})` +
              (folder.links ? ` and ${counted(folder.links, 'link')}. What a link points to stays` : '')
            : `The project folder ${folder.path} is already gone`,
          ...going.map(agentLine)
        ]
      }),
      jsx(DeletionList, {
        title: 'This stays',
        lines: [
          stays.ceo ? `The CEO (${stays.ceo}), with the proposal of this project in its chat and under ${INBOX_TITLE}` : `The proposal of this project under ${INBOX_TITLE}`,
          counted(stays.projects, 'other project'),
          counted(stays.agents, 'other agent'),
          ...agents.filter(row => row.action !== 'delete').map(row => `Agent ${row.agent}: ${row.why}`),
          'All files outside the project folder',
          'The log of tool calls, and one line about this deletion: name, date, number of files and agents'
        ]
      })
    ]
  })
}

/** Where a deletion stopped, and what is gone already. */
function DeletionFailed({ done, error, removed, step }) {
  return jsxs('div', {
    className: 'flex flex-col gap-2',
    role: 'alert',
    children: [
      jsx('p', { className: 'text-sm font-semibold text-destructive', children: DELETION_INCOMPLETE }),
      jsx('p', {
        className: 'text-sm wrap-anywhere',
        children: step ? `This step failed: ${DELETION_STEPS[step][0]}. ${error}` : 'It was interrupted.'
      }),
      jsx(DeletionList, {
        title: 'Already done',
        lines: [...done.map(name => DELETION_STEPS[name][1]), ...removed.map(agent => `Agent ${agent} deleted`)]
      })
    ]
  })
}

/** Preview, download, typed name, deletion and its result, in one window. Not a ConfirmDialog: that one confirms on
 *  Enter. */
function DeleteDialog({ onClose, project, refresh, rest }) {
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState('')
  const [problem, setProblem] = useState('')
  const [finished, setFinished] = useState(null)
  const { data, error, isError, refetch } = useQuery({
    queryKey: [...PROJECTS, project.project, 'deletion'],
    queryFn: () => rest(`/projects/${project.project}/deletion`, { timeoutMs: DELETE_TIMEOUT_MS }),
    enabled: !busy && !finished,
    // Always counted now, never an older answer.
    gcTime: 0,
    refetchOnMount: 'always',
    staleTime: 0
  })
  const going = data ? data.agents.filter(row => row.action === 'delete').map(row => row.agent) : []
  const label = `Delete project and ${counted(going.length, 'agent')}`

  const run = async (what, work) => {
    setProblem('')
    setBusy(what)

    try {
      await work()
    } catch (failure) {
      setProblem(reason(failure))
    }

    setBusy('')
  }

  const remove = () =>
    run('delete', async () => {
      let answer

      try {
        answer = await deleteProject(rest, project.project, typed, going)
        setFinished(answer.finished || null)
      } finally {
        await refresh()

        if (!answer?.finished) {
          await refetch()
        }
      }
    })

  const body = finished
    ? jsx('p', {
        className: 'text-sm',
        role: 'status',
        children: `${finished.name} is deleted, with ${counted(finished.files, 'file')} and ${counted(finished.agents, 'agent')}.`
      })
    : data
      ? jsxs(Fragment, {
          children: [
            data.deletion && busy !== 'delete' ? jsx(DeletionFailed, data.deletion) : null,
            jsx(DeletionPreview, { preview: data }),
            jsx('p', {
              className: 'text-sm font-semibold',
              children: 'This is final. There is no trash and no undo. Download the files first if you may need them.'
            }),
            jsxs('label', {
              className: 'flex flex-col gap-1 text-sm',
              children: [
                `Type the name of the project to delete it: ${data.name}`,
                jsx(Input, {
                  autoComplete: 'off',
                  disabled: Boolean(busy),
                  onChange: event => setTyped(event.target.value),
                  spellCheck: false,
                  value: typed
                })
              ]
            })
          ]
        })
      : isError
        ? jsx('p', { className: 'text-sm wrap-anywhere', role: 'alert', children: reason(error) })
        : jsx(Loader, {})

  return jsx(Dialog, {
    // It cannot be closed while it deletes: closing would stop it half way.
    onOpenChange: open => open || busy === 'delete' || onClose(),
    open: true,
    children: jsxs(DialogContent, {
      className: 'max-w-xl',
      children: [
        jsx(DialogHeader, { children: jsx(DialogTitle, { children: `Delete ${project.name}` }) }),
        jsx('div', { className: 'flex flex-col gap-4 overflow-auto', style: { maxHeight: '60vh' }, tabIndex: 0, children: body }),
        problem ? jsx('p', { className: 'text-sm wrap-anywhere text-destructive', role: 'alert', children: problem }) : null,
        jsxs('div', {
          className: 'flex flex-wrap justify-end gap-2',
          children: [
            data?.folder.there && !finished
              ? jsx(Button, {
                  disabled: Boolean(busy),
                  onClick: () => run('download', () => downloadAll(rest, project.project)),
                  size: 'sm',
                  variant: 'secondary',
                  children: busy === 'download' ? 'Packing the files…' : 'Download all files'
                })
              : null,
            jsx(Button, {
              disabled: busy === 'delete',
              onClick: onClose,
              size: 'sm',
              variant: 'secondary',
              children: finished ? 'Close' : 'Cancel'
            }),
            data && !finished
              ? jsx(Button, {
                  disabled: Boolean(busy) || typed !== data.name,
                  onClick: remove,
                  // Enter never deletes, also not when this button has the focus.
                  onKeyDown: event => event.key === 'Enter' && event.preventDefault(),
                  size: 'sm',
                  type: 'button',
                  variant: 'destructive',
                  children: busy === 'delete' ? 'Deleting…' : data.deletion ? `Try again: ${label}` : label
                })
              : null
          ]
        })
      ]
    })
  })
}

// The vault window: which vault it shows, or null when it is closed. Kept outside the page, because the CEO can
// open it while another page is shown.
let vaultWindow = null
let showVaultWindow = () => undefined

function VaultBar({ onOpen, vault }) {
  if (vault.connected) {
    return jsxs('div', {
      className: 'flex items-center gap-2 text-xs text-(--ui-text-tertiary)',
      children: [
        `Vault: ${VAULT_NAME[vault.provider]}, checked ${formatAgo(vault.checked_at, AGO)}`,
        jsx(Button, { onClick: () => onOpen(vault.provider), size: 'xs', variant: 'secondary', children: 'Check' })
      ]
    })
  }

  return jsxs('section', {
    className: 'flex flex-wrap items-center gap-3 rounded border border-(--ui-stroke-secondary) p-3 text-sm',
    children: [
      jsxs('div', {
        className: 'min-w-0 flex-1',
        children: [
          jsx('h2', { className: 'font-semibold', children: 'Connect a vault first' }),
          quiet('New projects stay locked until Hermes can read from your 1Password or Bitwarden.')
        ]
      }),
      jsx(Button, { onClick: () => onOpen(vault.provider || 'onepassword'), size: 'sm', children: 'Connect a vault' })
    ]
  })
}

function ProjectsPage({ load, refresh, rest, storage }) {
  const [vaultOpen, setVaultOpen] = useState(vaultWindow)
  const [open, setOpen] = useState(null)
  const [deleting, setDeleting] = useState(null)
  // Kept here, so that they are still there after a look at one project.
  const [filter, setFilter] = useState('all')
  const view = useState(NO_VIEW)
  const [layout, setLayout] = useState(storage.get('layout', 'list'))
  const [busy, setBusy] = useState(false)
  const { data, isError } = useQuery({
    queryKey: PROJECTS,
    queryFn: () => rest('/projects'),
    refetchInterval: INBOX_POLL_MS
  })
  const inbox = useQuery({ queryKey: REQUESTS, queryFn: load, refetchInterval: INBOX_POLL_MS })

  const start = message =>
    attempt(async () => {
      const session = await startAgent(rest, message)

      await host.openSession(session, { profile: message.agent })
    }).then(refresh)

  const createCeo = async leftover => {
    setBusy(true)
    host.notify({ id: SETUP_NOTICE, kind: 'info', message: 'Creating the CEO. This can take a minute. Keep this window open.' })
    await attempt(async () => {
      const done = await setUp(rest, { leftover })

      await startAgent(rest, done.start)
      host.notify({ id: SETUP_NOTICE, kind: 'success', message: 'The CEO is ready.' })
    })
    setBusy(false)
    await refresh()
  }

  const openVault = provider => {
    vaultWindow = provider
    setVaultOpen(provider)
  }

  showVaultWindow = setVaultOpen

  const project = data?.projects.find(row => row.project === open)
  let body

  if (project) {
    const requests = inbox.data?.requests.filter(request => request.project === project.project) || []

    body = jsx(ProjectPage, {
      inbox: inbox.data
        ? jsx(RequestList, { refresh, requests, rest, View: RequestTable })
        : inbox.isError
          ? quiet('Could not load this.')
          : jsx(Loader, {}),
      onArchive: row =>
        attempt(async () => {
          const { pause: work } = await post(rest, `/projects/${row.project}/${row.archived_at ? 'reopen' : 'archive'}`)

          if (work) {
            await setGoal(work)
          }
        }).then(refresh),
      onContinue: row =>
        attempt(async () => deliver((await post(rest, `/projects/${row.project}/continue`)).request)).then(refresh),
      onBack: () => setOpen(null),
      onDelete: setDeleting,
      onLimits: (row, limits) => attempt(() => post(rest, `/projects/${row.project}/limits`, limits)).then(refresh),
      onRevoke: grant => attempt(() => post(rest, `/grants/${grant.request}/revoke`)).then(refresh),
      onStart: start,
      project,
      rest
    })
  } else if (data) {
    const requests = inbox.data?.requests || []
    const beside = jsx(ViewSwitch, {
      onChange: next => {
        storage.set('layout', next)
        setLayout(next)
      },
      value: layout
    })

    body = jsxs(Fragment, {
      children: [
        jsxs('div', {
          className: 'flex flex-wrap items-center gap-3',
          children: [
            jsx('h1', { className: 'text-lg font-semibold', children: PROJECTS_TITLE }),
            jsx('span', { className: 'flex-1' }),
            jsx(CeoBar, { busy, ceo: data.ceo, onCreate: createCeo, onStart: start, setup: data.setup })
          ]
        }),
        data.vault ? jsx(VaultBar, { onOpen: openVault, vault: data.vault }) : null,
        layout === 'kanban' && data.projects.length
          ? jsx(ProjectBoards, { beside, onOpen: setOpen, rest, rows: projectRows(data.projects, requests), storage })
          : jsx(ProjectList, {
              beside,
              filter,
              hasCeo: Boolean(data.ceo),
              kept: view,
              onDelete: setDeleting,
              onFilter: setFilter,
              onOpen: setOpen,
              projects: data.projects,
              requests
            })
      ]
    })
  } else if (isError) {
    body = jsx(EmptyState, { title: 'Could not load the projects', description: LOAD_HELP })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-5 overflow-auto p-6',
    children: [
      data && isError ? jsx(OutOfDate, {}) : null,
      body,
      deleting ? jsx(DeleteDialog, { onClose: () => setDeleting(null), project: deleting, refresh, rest }) : null,
      vaultOpen
        ? jsx(VaultDialog, {
            onClose: () => openVault(null),
            onProvider: openVault,
            provider: vaultOpen,
            refresh,
            rest
          })
        : null
    ]
  })
}

// --- Role Hub --------------------------------------------------------------------------------------

const ROLES_PATH = '/role-hub'
const ROLES_TITLE = 'Company · Roles'
const ROLES = ['pm-hub', 'roles']

/** Load the plugin's current code for one agent. Hermes keeps the code of each agent on its own, so without this an
 *  agent would go on without the current wall after an update. "Off" alone changes only a setting. */
async function reload(agent) {
  const toggle = enable =>
    host.request('plugins.manage', { action: 'toggle', name: 'pm-hub', enable, profile: agent }, CREATE_TIMEOUT_MS)

  await toggle(false)
  const done = await toggle(true)

  if (!done.gateway_reloaded || done.restart_required) {
    throw new Error(`The limits of ${agent} are not active yet. Restart Hermes.`)
  }
}

/** Whether somebody changed what the role controls in the agent's settings. */
async function wasChanged({ agent, soul, toolsets_off: off }) {
  const [described, setting] = await Promise.all([
    host.request('profiles.describe', { name: agent }),
    configure(agent, 'get', 'agent.disabled_toolsets').catch(() => '')
  ])
  const disabled = new Set(setting.split(/[^a-z_]+/))

  return described.soul.trim() !== soul.trim() || off.some(name => !disabled.has(name))
}

// One at a time, so that no agent is switched off by one run while another one checks it.
let applying = Promise.resolve()

/** Give the agents what their role says: after an update of a role, and with `look` also after a change in the
 *  settings. The wall holds in the meantime, because it does not depend on these settings. */
function applyRoles(rest, look) {
  applying = applying.catch(() => undefined).then(() => applyRolesNow(rest, look))

  return applying
}

/** An employee got another mode. The wall knows it at once. Its text and its list of tools come from here. */
function newModes(rest, changed = []) {
  const fresh = changed.filter(id => !recovered.has(id))

  if (fresh.length) {
    // Once for each change. When it fails, a message says so, and the next start of the page tries again.
    fresh.forEach(id => recovered.add(id))
    void attempt(() => applyRoles(rest, false))
  }
}

async function applyRole(rest, agent) {
  await limit(agent)
  await host.request('profiles.configure', { name: agent.agent, soul: agent.soul })
  if (!agent.up_to_date) {
    await reload(agent.agent)
  }
  await post(rest, `/agents/${agent.agent}/role`, { version: agent.version })
}

// The version of this page, the same as in plugin.yaml. After an update Hermes can keep running the old server part.
const VERSION = '0.10.1'

// One slot, so each message about an update replaces the one before.
const UPDATE_NOTICE = 'pm-hub-update'

const START_WAIT_MS = 2_000

/** The first check after the page starts. When the plugin is switched on, Hermes starts the page before the server
 *  part, and replaces a running server part. Requests in that moment fail, so only a failure that stays counts. */
async function applyRolesAtStart(rest) {
  for (let tries = 1; tries < 10; tries++) {
    try {
      return await applyRoles(rest, false)
    } catch {
      await pause(START_WAIT_MS)
    }
  }

  return applyRoles(rest, false)
}

/** The failures that count. A second window can update the same agents at the same time: then Hermes tells one of the
 *  two that nothing changed. The project of an agent can also be deleted meanwhile. */
async function stillOld(rest, failed) {
  let left = failed

  for (let tries = 0; tries < 10 && left.length; tries++) {
    if (tries) {
      await pause(START_WAIT_MS)
    }
    const { agents, plugin } = await rest('/roles')
    left = left.filter(row => agents.some(agent => agent.agent === row.agent && (!agent.up_to_date || plugin !== VERSION)))
  }

  return left
}

async function applyRolesNow(rest, look) {
  const { agents, plugin } = await rest('/roles')
  // An old server part calls its old rules current. Loading the code of one agent brings the new server part.
  const old = agents
    .filter((agent, index) => !agent.up_to_date || (plugin !== VERSION && index === 0))
    .map(agent => ({ ...agent, up_to_date: false }))
  const failed = []

  for (const [done, agent] of old.entries()) {
    host.notify({
      id: UPDATE_NOTICE,
      // A warning stays until the next message.
      kind: 'warning',
      title: `Updating your agents: ${done + 1} of ${old.length}`,
      message: `${agent.agent} is loading the current rules. Until this is done, your agents can still work by the old rules. Keep this window open. It can take a few minutes.`
    })
    // One agent that fails must not keep the others from their rules.
    await applyRole(rest, agent).catch(error => failed.push({ agent: agent.agent, text: `${agent.agent}: ${reason(error)}` }))
  }

  const left = failed.length ? await stillOld(rest, failed) : []

  if (left.length) {
    host.notify({
      id: UPDATE_NOTICE,
      kind: 'error',
      title: 'Not every agent has the current rules',
      message: `${left.map(row => row.text).join(' ')} Reload the page to try again.`
    })
  } else if (old.length) {
    // When the server part was replaced on the way, the agents got the old rules a moment ago.
    const now = await rest('/roles')
    const versions = new Map(agents.map(agent => [agent.agent, agent.version]))

    if (now.agents.some(agent => agent.version !== versions.get(agent.agent))) {
      return applyRolesNow(rest, look)
    }

    if (now.plugin !== VERSION) {
      host.notify({
        id: UPDATE_NOTICE,
        kind: 'error',
        title: 'Pm-ai-hub is not completely updated',
        message: 'This page and the server part have different versions. Reload the page. If this message comes back, restart Hermes.'
      })

      return
    }

    host.notify({
      id: UPDATE_NOTICE,
      kind: 'success',
      durationMs: 0,
      message: `All agents have the current rules: ${old.map(agent => agent.agent).join(', ')}.`
    })
  }

  for (const agent of look ? agents.filter(row => row.up_to_date) : []) {
    if (await wasChanged(agent)) {
      await applyRole(rest, agent)
      host.notify({
        kind: 'warning',
        message: `The settings of ${agent.agent} did not fit its role, ${agent.role}. They were put back.`
      })
    }
  }
}

function RoleHub({ rest }) {
  const [search, setSearch] = useState('')
  const { data, isError } = useQuery({ queryKey: ROLES, queryFn: () => rest('/roles'), refetchInterval: POLL_MS })
  // Runs once each time the page is opened.
  useQuery({
    queryKey: [...ROLES, 'check'],
    queryFn: () => attempt(() => applyRoles(rest, true)).then(() => true),
    gcTime: 0,
    refetchOnWindowFocus: false
  })

  const wanted = search.trim().toLowerCase()
  // Right after an update the server part can still be the old one, which sends no employees.
  const holders = role => (role.employees || []).map(({ name, project }) => `${name} (${project})`).join(', ')
  const shown = data?.roles.filter(role => `${role.name} ${role.access} ${holders(role)}`.toLowerCase().includes(wanted)) || []
  let body

  if (shown.length) {
    body = jsx('ul', {
      children: shown.map(role =>
        jsxs(
          'li',
          {
            className: 'flex flex-wrap items-baseline gap-x-4 border-b border-(--ui-stroke-secondary) px-3 py-2 text-sm',
            children: [
              jsx('span', { className: 'min-w-40 font-medium', children: role.name }),
              jsx('span', { className: 'text-(--ui-text-secondary)', children: role.access }),
              holders(role)
                ? jsx('span', { className: 'w-full wrap-anywhere text-xs text-(--ui-text-tertiary)', children: `Employees: ${holders(role)}` })
                : null
            ]
          },
          role.role
        )
      )
    })
  } else if (data) {
    body = jsx(EmptyState, { title: 'No role matches your search' })
  } else if (isError) {
    body = jsx(EmptyState, { title: 'Could not load the roles', description: LOAD_HELP })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-4 overflow-auto p-6',
    children: [
      jsx('h1', { className: 'text-lg font-semibold', children: ROLES_TITLE }),
      jsx(SearchField, {
        'aria-label': 'Search roles',
        containerClassName: 'w-full max-w-sm',
        onChange: setSearch,
        placeholder: 'Search roles',
        value: search,
        variant: 'box'
      }),
      data && isError ? jsx(OutOfDate, {}) : null,
      body
    ]
  })
}

export default {
  id: 'pm-hub',
  name: 'Pm-ai-hub',
  register(ctx) {
    // The sidebar has no headings for plugins, so the shared "Company" shows that the three belong together. Their
    // icons are among those the redesign draws in its own style (briefcase is not).

    // Hermes puts the entries of plugins below its own, sorted by `order`. An entry without one counts as 0, so
    // ours are below that to stay together above those of other plugins. We register no order in
    // SIDEBAR_NAV_PREFS_AREA: that would lift ours above Hermes' own, and compete with an order the user set.

    // A sidebar entry has a label and no counter, so the count goes into the label.
    let removeEntry
    let shownCount

    const showCount = count => {
      if (count === shownCount) {
        return
      }

      shownCount = count
      removeEntry?.()
      removeEntry = ctx.register({
        id: 'inbox-nav',
        area: SIDEBAR_NAV_AREA,
        order: -30,
        data: { codicon: 'mail', label: count ? `${INBOX_TITLE} (${count})` : INBOX_TITLE, path: INBOX_PATH }
      })
    }

    let latest = 0

    const load = async () => {
      const mine = ++latest
      const data = await ctx.rest('/requests')

      if (mine === latest) {
        showCount(waiting(data.requests))
      }

      // Right after an update the server part can still be the old one, which sends none.
      data.restarts?.forEach(work => void recover(work))
      newModes(ctx.rest, data.new_modes)
      data.wakes?.forEach(news => void wake(ctx.rest, news))

      return data
    }

    // Fills the list of the open page too. A failure shows there, the count just stays as it was.
    const refresh = async () => {
      // A read that is already running may have missed the change, and a second one would only join it.
      await queryClient.cancelQueries({ queryKey: REQUESTS })
      await queryClient.fetchQuery({ queryKey: REQUESTS, queryFn: load, staleTime: 0 }).catch(() => undefined)
      await queryClient.invalidateQueries({ queryKey: PROJECTS })
      await queryClient.invalidateQueries({ queryKey: ROLES, exact: true })
    }

    ctx.registerMany([
      {
        id: 'inbox',
        area: ROUTES_AREA,
        title: INBOX_TITLE,
        data: { path: INBOX_PATH },
        render: () => jsx(InboxPage, { load, refresh, rest: ctx.rest })
      },
      {
        id: 'projects',
        area: ROUTES_AREA,
        title: PROJECTS_TITLE,
        data: { path: PROJECTS_PATH },
        render: () => jsx(ProjectsPage, { load, refresh, rest: ctx.rest, storage: ctx.storage })
      },
      {
        id: 'projects-nav',
        area: SIDEBAR_NAV_AREA,
        order: -20,
        data: { codicon: 'folder', label: PROJECTS_TITLE, path: PROJECTS_PATH }
      },
      { id: 'roles', area: ROUTES_AREA, title: ROLES_TITLE, data: { path: ROLES_PATH }, render: () => jsx(RoleHub, { rest: ctx.rest }) },
      { id: 'roles-nav', area: SIDEBAR_NAV_AREA, order: -10, data: { codicon: 'organization', label: ROLES_TITLE, path: ROLES_PATH } }
    ])
    showCount(0)

    ctx.onEvent('plugin.pm-hub.requests.changed', refresh)
    ctx.onEvent('plugin.pm-hub.projects.changed', () => {
      void queryClient.invalidateQueries({ queryKey: PROJECTS })
    })
    // The CEO asked for the window.
    ctx.onEvent('plugin.pm-hub.vault.setup', event => {
      vaultWindow = event?.payload?.provider in VAULT_NAME ? event.payload.provider : 'onepassword'
      showVaultWindow(vaultWindow)
      host.navigate(PROJECTS_PATH)
    })
    ctx.setInterval(refresh, POLL_MS)
    void refresh()
    // A failure must be seen: until it works, an agent may run without the current limits.
    void attempt(() => applyRolesAtStart(ctx.rest))
  }
}
