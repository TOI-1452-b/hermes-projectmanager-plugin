/**
 * Pm-ai-hub, page half: the CEO Inbox, Company Projects, the Role Hub and the ping page, each with a sidebar entry.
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
  Loader,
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
  SIDEBAR_NAV_PREFS_AREA,
  Textarea,
  useQuery
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'

const PATH = '/pm-hub'
const PINGS = ['pm-hub', 'pings']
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

function PingTable({ pings }) {
  return jsxs('table', {
    className: 'w-full border-collapse text-sm',
    children: [
      jsx('thead', {
        className: 'text-xs text-(--ui-text-tertiary)',
        children: jsxs('tr', {
          children: ['Agent', 'Session', 'Time'].map(name =>
            jsx('th', { className: `${CELL} font-medium`, scope: 'col', children: name }, name)
          )
        })
      }),
      jsx('tbody', {
        children: pings.map(ping =>
          jsxs(
            'tr',
            {
              children: [
                jsx('td', { className: CELL, children: ping.agent }),
                jsx('td', {
                  className: `${CELL} break-all font-mono text-xs text-(--ui-text-secondary)`,
                  children: ping.session_id || 'No session'
                }),
                jsx('td', {
                  className: `${CELL} whitespace-nowrap text-(--ui-text-secondary)`,
                  children: fmtDateTime.format(new Date(ping.created_at))
                })
              ]
            },
            ping.id
          )
        )
      })
    ]
  })
}

function HubPage({ rest }) {
  const { data, isError } = useQuery({
    queryKey: PINGS,
    queryFn: () => rest('/pings'),
    refetchInterval: POLL_MS
  })

  let body

  if (data?.pings.length) {
    body = jsx(PingTable, { pings: data.pings })
  } else if (data) {
    body = jsx(EmptyState, { title: 'No pings yet', description: 'Ask an agent to ping the hub.' })
  } else if (isError) {
    body = jsx(EmptyState, {
      title: 'Could not load the pings',
      description: LOAD_HELP
    })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-4 overflow-auto p-6',
    children: [
      jsx('h1', { className: 'text-lg font-semibold', children: 'Pm-ai-hub' }),
      data && isError
        ? jsx(OutOfDate, {})
        : null,
      body
    ]
  })
}

// --- CEO Inbox -----------------------------------------------------------------------------------

const INBOX_PATH = '/ceo-inbox'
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

/** Send the owner's answer into the session the request came from, open or not. */
function deliver({ agent, delivery, session_id }) {
  return host.request('prompt.submit', {
    session_id,
    profile: agent,
    text: delivery.message,
    submission_id: delivery.submission_id
  })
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
    return jsxs(Fragment, {
      children: [
        jsx(Button, { onClick: () => onAsk({ request, decision: 'approved' }), size: 'xs', children: 'Approve' }),
        jsx(Button, {
          onClick: () => onAsk({ request, decision: 'denied' }),
          size: 'xs',
          variant: 'secondary',
          children: 'Deny'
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

function RequestLine({ onAsk, onPriority, onSendAgain, request }) {
  const small = [KIND[request.kind], DECISION[request.decision], formatAgo(request.created_at, AGO)].filter(Boolean)

  return jsxs('li', {
    className: 'flex min-h-10 items-center gap-3 border-b border-(--ui-stroke-secondary) px-2 py-1.5 text-sm',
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

/** The lines, with everything the owner can do on them. */
function RequestList({ refresh, requests, rest }) {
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

      await send(saved.request)
    } finally {
      await refresh()
    }
  }

  return jsxs(Fragment, {
    children: [
      jsx('ul', {
        children: requests.map(request =>
          jsx(
            RequestLine,
            {
              onAsk: ask,
              onPriority: (row, priority) =>
                attempt(() => post(rest, `/requests/${row.id}/priority`, { priority })).then(refresh),
              onSendAgain: row => send(row).then(refresh),
              request
            },
            request.id
          )
        )
      }),
      asked
        ? jsx(ConfirmDialog, {
            confirmLabel: CONFIRM[asked.decision].label,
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
            title: CONFIRM[asked.decision].title,
            children: jsxs(Fragment, {
              children: [
                jsx('p', {
                  className: 'max-h-64 overflow-auto whitespace-pre-wrap wrap-anywhere text-sm text-(--ui-text-secondary)',
                  children: asked.request.body
                }),
                asked.decision === 'denied'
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

function InboxPage({ load, refresh, rest }) {
  const [status, setStatus] = useState('needs_you')
  const [project, setProject] = useState(ALL)
  const { data, isError } = useQuery({ queryKey: REQUESTS, queryFn: load, refetchInterval: INBOX_POLL_MS })

  let body

  if (data) {
    const inProject = data.requests.filter(request => project === ALL || projectKey(request) === project)
    const shown = inProject.filter(request => request.status === status)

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
        jsx(RequestList, { refresh, requests: shown, rest }),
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
      jsx('h1', { className: 'text-lg font-semibold', children: 'CEO Inbox' }),
      data && isError ? jsx(OutOfDate, {}) : null,
      body
    ]
  })
}

// --- creating an agent -----------------------------------------------------------------------------

const PROJECTS_PATH = '/company-projects'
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

/** Switch off what the role may not use, on every channel, and let the agent work in its own folder. */
async function limit({ agent, folder, toolsets_off: off }) {
  await configure(agent, 'set', 'agent.disabled_toolsets', JSON.stringify(off))
  await configure(agent, 'set', 'terminal.cwd', folder)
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
        ? `Hermes cannot read from ${VAULT_NAME[provider]} any more. ${result.detail} Open Company Projects and connect the vault again.`
        : 'Connect a vault first. You can do that under Company Projects.'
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

// --- Company Projects ------------------------------------------------------------------------------

const PROJECT_STATUS = { planning: 'Planning', working: 'Working', finished: 'Finished' }
const PROJECT_BADGE = { planning: 'muted', working: 'default', finished: 'outline' }

const openAgentChat = agent => host.openSession(agent.chat_session, { profile: agent.agent })
const managerOf = project => ({ agent: project.project_manager, chat_session: project.chat_session })

function fileSize(bytes) {
  return bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`
}

function saveFile({ base64, name }) {
  const bytes = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0))
  const address = URL.createObjectURL(new Blob([bytes]))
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

function ProjectLine({ onOpen, project }) {
  return jsx('li', {
    className: 'border-b border-(--ui-stroke-secondary) text-sm',
    children: jsxs(RowButton, {
      className: 'flex min-h-10 w-full items-center gap-3 px-2 py-1.5 text-left',
      onClick: () => onOpen(project.project),
      children: [
        jsx('span', { className: 'w-44 shrink-0 truncate font-medium', children: project.name }),
        jsx('span', {
          className: 'w-36 shrink-0 truncate text-(--ui-text-secondary)',
          children: project.project_manager || 'No Project Manager'
        }),
        jsx('span', {
          className: 'min-w-0 flex-1 truncate text-(--ui-text-secondary)',
          title: project.report || undefined,
          children: project.report || 'No report yet'
        }),
        project.needs_you
          ? jsx(Badge, { className: 'shrink-0', variant: 'warn', children: `${project.needs_you} need${project.needs_you === 1 ? 's' : ''} you` })
          : null,
        jsx(Badge, {
          className: 'shrink-0',
          variant: PROJECT_BADGE[project.status],
          children: PROJECT_STATUS[project.status]
        })
      ]
    })
  })
}

function ProjectFiles({ files, more, onOpen, onSave }) {
  if (!files.length) {
    return quiet('No files yet.')
  }

  return jsxs(Fragment, {
    children: [
      jsx('ul', {
        children: files.map(file =>
          jsxs(
            'li',
            {
              className: 'flex items-center gap-3 border-b border-(--ui-stroke-secondary) py-1 text-sm',
              children: [
                jsx(RowButton, {
                  className: 'min-w-0 flex-1 truncate text-left',
                  onClick: () => onOpen(file.path),
                  children: file.path
                }),
                jsx('span', {
                  className: 'shrink-0 text-xs text-(--ui-text-tertiary)',
                  children: `${fileSize(file.size)} · ${formatAgo(file.changed_at, AGO)}`
                }),
                jsx(Button, { onClick: () => onSave(file.path), size: 'xs', variant: 'secondary', children: 'Download' })
              ]
            },
            file.path
          )
        )
      }),
      more ? quiet('Only the first files are shown.') : null
    ]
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

function ProjectPage({ inbox, onArchive, onBack, onRevoke, onStart, project, rest }) {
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

  return jsxs(Fragment, {
    children: [
      jsxs('div', {
        className: 'flex flex-wrap items-center gap-3',
        children: [
          jsx(Button, { onClick: onBack, size: 'sm', variant: 'secondary', children: 'All projects' }),
          jsx('h1', { className: 'text-lg font-semibold', children: project.name }),
          jsx(Badge, { variant: PROJECT_BADGE[project.status], children: PROJECT_STATUS[project.status] }),
          project.archived_at ? jsx(Badge, { variant: 'muted', children: 'Archived' }) : null,
          jsx('span', { className: 'flex-1' }),
          project.project_manager
            ? jsx(ChatButton, {
                agent: managerOf(project),
                label: 'Chat with the Project Manager',
                onStart,
                start: project.start
              })
            : null,
          jsx(Button, {
            onClick: () => onArchive(project),
            size: 'sm',
            variant: 'secondary',
            children: project.archived_at ? 'Reopen' : 'Archive'
          })
        ]
      }),
      jsx(Section, {
        title: 'Latest report',
        children: project.report
          ? jsx('p', { className: 'text-sm', children: `${project.report} (${formatAgo(project.reported_at, AGO)})` })
          : quiet('No report yet.')
      }),
      jsx(Section, { title: 'Requests', children: inbox }),
      jsx(Section, {
        title: 'Brief',
        children: data
          ? data.brief
            ? jsx('div', {
                className: 'max-h-96 overflow-auto whitespace-pre-wrap text-sm text-(--ui-text-secondary)',
                children: data.brief
              })
            : quiet('The file brief.md is missing.')
          : missing
      }),
      jsx(Section, {
        title: 'Files',
        children: data
          ? jsx(ProjectFiles, {
              files: data.files,
              more: data.more,
              onOpen: path => attempt(async () => setFile(await read(path))),
              onSave: path => attempt(async () => saveFile(await read(path)))
            })
          : missing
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
      }),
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

function ProjectsPage({ load, refresh, rest }) {
  const [vaultOpen, setVaultOpen] = useState(vaultWindow)
  const [open, setOpen] = useState(null)
  const [archived, setArchived] = useState('active')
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
      inbox: requests.length ? jsx(RequestList, { refresh, requests, rest }) : quiet('No requests yet.'),
      onArchive: row =>
        attempt(() => post(rest, `/projects/${row.project}/${row.archived_at ? 'reopen' : 'archive'}`)).then(refresh),
      onBack: () => setOpen(null),
      onRevoke: grant => attempt(() => post(rest, `/grants/${grant.request}/revoke`)).then(refresh),
      onStart: start,
      project,
      rest
    })
  } else if (data) {
    const shown = data.projects.filter(row => Boolean(row.archived_at) === (archived === 'archived'))
    const hidden = data.projects.some(row => row.archived_at)

    body = jsxs(Fragment, {
      children: [
        jsxs('div', {
          className: 'flex flex-wrap items-center gap-3',
          children: [
            jsx('h1', { className: 'text-lg font-semibold', children: 'Company Projects' }),
            hidden || archived === 'archived'
              ? jsx(SegmentedControl, {
                  onChange: setArchived,
                  options: [
                    { id: 'active', label: 'Active' },
                    { id: 'archived', label: 'Archived' }
                  ],
                  sizing: 'content',
                  value: archived
                })
              : null,
            jsx('span', { className: 'flex-1' }),
            jsx(CeoBar, { busy, ceo: data.ceo, onCreate: createCeo, onStart: start, setup: data.setup })
          ]
        }),
        data.vault ? jsx(VaultBar, { onOpen: openVault, vault: data.vault }) : null,
        shown.length
          ? jsx('ul', {
              children: shown.map(row => jsx(ProjectLine, { onOpen: setOpen, project: row }, row.project))
            })
          : jsx(EmptyState, {
              title: archived === 'archived' ? 'No archived projects' : 'No projects yet',
              description:
                archived === 'archived'
                  ? undefined
                  : data.ceo
                    ? 'Tell the CEO what you want to achieve.'
                    : 'Create the CEO first. Then tell the CEO what you want to achieve.'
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

async function applyRole(rest, agent) {
  await limit(agent)
  await host.request('profiles.configure', { name: agent.agent, soul: agent.soul })
  if (!agent.up_to_date) {
    await reload(agent.agent)
  }
  await post(rest, `/agents/${agent.agent}/role`, { version: agent.version })
}

// One slot, so each message about an update replaces the one before.
const UPDATE_NOTICE = 'pm-hub-update'

async function applyRolesNow(rest, look) {
  const { agents } = await rest('/roles')
  const old = agents.filter(agent => !agent.up_to_date)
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
    await applyRole(rest, agent).catch(error => failed.push(`${agent.agent}: ${reason(error)}`))
  }

  if (failed.length) {
    host.notify({
      id: UPDATE_NOTICE,
      kind: 'error',
      title: 'Not every agent has the current rules',
      message: `${failed.join(' ')} Reload the page to try again.`
    })
  } else if (old.length) {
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
  const shown = data?.roles.filter(role => `${role.name} ${role.access}`.toLowerCase().includes(wanted)) || []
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
              jsx('span', { className: 'text-(--ui-text-secondary)', children: role.access })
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
      jsx('h1', { className: 'text-lg font-semibold', children: 'Role Hub' }),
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
    ctx.onEvent('plugin.pm-hub.ping.added', () => {
      void queryClient.invalidateQueries({ queryKey: PINGS })
    })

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
        order: 39,
        data: { codicon: 'mail', label: count ? `CEO Inbox (${count})` : 'CEO Inbox', path: INBOX_PATH }
      })
    }

    let latest = 0

    const load = async () => {
      const mine = ++latest
      const data = await ctx.rest('/requests')

      if (mine === latest) {
        showCount(waiting(data.requests))
      }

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
        title: 'CEO Inbox',
        data: { path: INBOX_PATH },
        render: () => jsx(InboxPage, { load, refresh, rest: ctx.rest })
      },
      {
        id: 'projects',
        area: ROUTES_AREA,
        title: 'Company Projects',
        data: { path: PROJECTS_PATH },
        render: () => jsx(ProjectsPage, { load, refresh, rest: ctx.rest })
      },
      {
        id: 'projects-nav',
        area: SIDEBAR_NAV_AREA,
        order: 40,
        data: { codicon: 'briefcase', label: 'Company Projects', path: PROJECTS_PATH }
      },
      { id: 'page', area: ROUTES_AREA, title: 'Pm-ai-hub', data: { path: PATH }, render: () => jsx(HubPage, { rest: ctx.rest }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, order: 42, data: { codicon: 'checklist', label: 'Pm-ai-hub', path: PATH } },
      { id: 'roles', area: ROUTES_AREA, title: 'Role Hub', data: { path: ROLES_PATH }, render: () => jsx(RoleHub, { rest: ctx.rest }) },
      { id: 'roles-nav', area: SIDEBAR_NAV_AREA, order: 41, data: { codicon: 'organization', label: 'Role Hub', path: ROLES_PATH } },
      // Our entries come first among those that can move. Chats, Agents and Settings keep their place.
      {
        id: 'order',
        area: SIDEBAR_NAV_PREFS_AREA,
        data: { order: ['inbox-nav', 'projects-nav', 'roles-nav', 'nav'].map(id => `pm-hub:${id}`) }
      }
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
    void attempt(() => applyRoles(ctx.rest, false))
  }
}
