/**
 * Pm-ai-hub, page half: one page and one sidebar entry.
 *
 * Hermes loads this file as it is, without a build step: plain JavaScript, no JSX, and imports only
 * from the plugin SDK and React.
 */
import {
  EmptyState,
  fmtDateTime,
  Loader,
  queryClient,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  useQuery
} from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'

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

export default {
  id: 'pm-hub',
  name: 'Pm-ai-hub',
  register(ctx) {
    ctx.onEvent('plugin.pm-hub.ping.added', () => {
      void queryClient.invalidateQueries({ queryKey: PINGS })
    })

    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, title: 'Pm-ai-hub', data: { path: PATH }, render: () => jsx(HubPage, { rest: ctx.rest }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, order: 40, data: { codicon: 'checklist', label: 'Pm-ai-hub', path: PATH } }
    ])
  }
}
