/**
 * Pm-ai-hub, page half: the CEO Inbox and the ping page, each with a sidebar entry.
 *
 * Hermes loads this file as it is, without a build step: plain JavaScript, no JSX, and imports only
 * from the plugin SDK and React.
 */
import {
  Badge,
  Button,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  fmtDateTime,
  formatAgo,
  host,
  Loader,
  queryClient,
  ROUTES_AREA,
  RowButton,
  SegmentedControl,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SIDEBAR_NAV_AREA,
  useQuery
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'

const PATH = '/pm-hub'
const PINGS = ['pm-hub', 'pings']
// Events arrive at once, but only from agents running inside the gateway. Polling covers the rest
// (a terminal chat, a scheduled job) and a dropped connection.
const POLL_MS = 15_000

const CELL = 'border-b border-(--ui-stroke-secondary) px-3 py-2 text-left'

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
      description: 'Check that the pm-hub plugin is switched on for the selected agent.'
    })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-4 overflow-auto p-6',
    children: [
      jsx('h1', { className: 'text-lg font-semibold', children: 'Pm-ai-hub' }),
      data && isError
        ? jsx('p', {
            className: 'text-xs text-(--ui-text-tertiary)',
            role: 'status',
            children: 'The last refresh failed. This list may be out of date.'
          })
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

function attempt(work) {
  return Promise.resolve()
    .then(work)
    .catch(error => host.notifyError(error, 'That did not work'))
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

function InboxPage({ load, refresh, rest }) {
  const [status, setStatus] = useState('needs_you')
  const [project, setProject] = useState(ALL)
  const [asked, setAsked] = useState(null)
  const { data, isError } = useQuery({ queryKey: REQUESTS, queryFn: load, refetchInterval: INBOX_POLL_MS })

  const change = (request, path, body) => rest(`/requests/${request.id}/${path}`, { method: 'POST', body })

  const send = request =>
    deliver(request).catch(() =>
      host.notify({
        kind: 'error',
        message: 'Your answer is saved, but it did not reach the agent. Use "Send again" under With PM.'
      })
    )

  // Saved first, sent second: if sending fails, the answer is not lost.
  const answer = async ({ decision, request }) => {
    try {
      const saved = await change(request, 'answer', { decision })

      await send(saved.request)
    } finally {
      await refresh()
    }
  }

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
        shown.length
          ? jsx('ul', {
              children: shown.map(request =>
                jsx(
                  RequestLine,
                  {
                    onAsk: setAsked,
                    onPriority: (row, priority) =>
                      attempt(() => change(row, 'priority', { priority })).then(refresh),
                    onSendAgain: row => send(row).then(refresh),
                    request
                  },
                  request.id
                )
              )
            })
          : jsx(EmptyState, { title: EMPTY[status] })
      ]
    })
  } else if (isError) {
    body = jsx(EmptyState, {
      title: 'Could not load the requests',
      description: 'Check that the pm-hub plugin is switched on for the selected agent.'
    })
  } else {
    body = jsx(Loader, {})
  }

  return jsxs('div', {
    className: 'flex h-full flex-col gap-4 overflow-auto p-6',
    children: [
      jsx('h1', { className: 'text-lg font-semibold', children: 'CEO Inbox' }),
      data && isError
        ? jsx('p', {
            className: 'text-xs text-(--ui-text-tertiary)',
            role: 'status',
            children: 'The last refresh failed. This list may be out of date.'
          })
        : null,
      body,
      asked
        ? jsx(ConfirmDialog, {
            confirmLabel: asked.decision === 'approved' ? 'Approve' : 'Deny',
            description: asked.request.subject,
            destructive: asked.decision === 'denied',
            dismissOnConfirm: true,
            onClose: () => setAsked(null),
            onConfirm: () => answer(asked),
            open: true,
            title: asked.decision === 'approved' ? 'Approve this request?' : 'Deny this request?',
            children: jsx('p', {
              className: 'max-h-64 overflow-auto whitespace-pre-wrap text-sm text-(--ui-text-secondary)',
              children: asked.request.body
            })
          })
        : null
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
    }

    ctx.registerMany([
      {
        id: 'inbox',
        area: ROUTES_AREA,
        title: 'CEO Inbox',
        data: { path: INBOX_PATH },
        render: () => jsx(InboxPage, { load, refresh, rest: ctx.rest })
      },
      { id: 'page', area: ROUTES_AREA, title: 'Pm-ai-hub', data: { path: PATH }, render: () => jsx(HubPage, { rest: ctx.rest }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, order: 40, data: { codicon: 'checklist', label: 'Pm-ai-hub', path: PATH } }
    ])
    showCount(0)

    ctx.onEvent('plugin.pm-hub.requests.changed', refresh)
    ctx.setInterval(refresh, POLL_MS)
    void refresh()
  }
}
