// The page half, loaded the way Hermes loads it: its imports are swapped for stand-ins.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const source = await readFile(new URL('../pm-hub/desktop/plugin.js', import.meta.url), 'utf8')

const sdk = `
export const Badge = 'Badge', Button = 'Button', ConfirmDialog = 'ConfirmDialog', RowButton = 'RowButton'
export const DropdownMenu = 'DropdownMenu', DropdownMenuContent = 'DropdownMenuContent'
export const DropdownMenuItem = 'DropdownMenuItem', DropdownMenuTrigger = 'DropdownMenuTrigger'
export const SegmentedControl = 'SegmentedControl', Select = 'Select', SelectContent = 'SelectContent'
export const SelectItem = 'SelectItem', SelectTrigger = 'SelectTrigger', SelectValue = 'SelectValue'
export const formatAgo = () => '5m ago'
export const host = new Proxy({}, { get: (_, name) => (...args) => globalThis.hostCall(name, args) })
export const EmptyState = 'EmptyState', Loader = 'Loader'
export const fmtDateTime = { format: date => date.toISOString() }
export const queryClient = { invalidateQueries: query => globalThis.invalidated.push(query),
  // Like the real one: a second fetch joins the running one, unless that was cancelled.
  cancelQueries: async () => { globalThis.running = undefined },
  fetchQuery: query => (globalThis.running ??= query.queryFn().finally(() => (globalThis.running = undefined))) }
export const ROUTES_AREA = 'routes', SIDEBAR_NAV_AREA = 'sidebar.nav'
export const useQuery = options => { globalThis.query = options; return globalThis.answer }
`
const runtime = `
const node = (type, props, key) => typeof type === 'function' ? type(props) : { type, props, key }
export const jsx = node, jsxs = node, Fragment = 'Fragment'
`
// State survives between two renders, in call order.
const react = `
export const useState = initial => {
  const slot = globalThis.slot++
  if (!(slot in globalThis.states)) globalThis.states[slot] = initial
  return [globalThis.states[slot], value => (globalThis.states[slot] = value)]
}
`
const url = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const { default: plugin } = await import(
  url(
    source
      .replace("'@hermes/plugin-sdk'", `'${url(sdk)}'`)
      .replace("'react/jsx-runtime'", `'${url(runtime)}'`)
      .replace("'react'", `'${url(react)}'`)
  )
)

const row = (id, changes = {}) => ({
  id,
  agent: 'agent-a',
  session_id: `s${id}`,
  project: 'alpha',
  project_name: 'Alpha',
  kind: 'approval',
  priority: 'normal',
  status: 'needs_you',
  subject: `Subject ${id}`,
  body: `Body ${id}`,
  created_at: 0,
  ...changes
})

function load({ requests = [], rest } = {}) {
  const listeners = {}
  const shown = new Map()
  const called = []
  const data = { requests, projects: [{ project: 'alpha', name: 'Alpha' }] }
  globalThis.invalidated = []
  globalThis.states = []
  globalThis.running = undefined
  globalThis.hostCall = (name, args) => (called.push([name, ...args]), Promise.resolve())
  const register = item => {
    shown.set(item.id, item)
    return () => shown.delete(item.id)
  }
  plugin.register({
    rest: rest ?? (async (path, options) => (options && called.push([path, options]), data)),
    onEvent: (type, listener) => (listeners[type] = listener),
    setInterval: () => () => undefined,
    register,
    registerMany: items => items.forEach(register)
  })
  const draw = id => {
    globalThis.slot = 0
    return shown.get(id).render()
  }
  return {
    called,
    listeners,
    shown,
    text: () => JSON.stringify(draw('page')),
    inbox: () => {
      globalThis.answer = { data }
      return draw('inbox')
    }
  }
}

/** Every drawn element that passes the test. */
function all(node, wanted, found = []) {
  if (Array.isArray(node)) {
    node.forEach(child => all(child, wanted, found))
  } else if (node?.type) {
    if (wanted(node)) found.push(node)
    all(node.props?.children, wanted, found)
  }
  return found
}
const button = (page, label) => all(page, node => node.type === 'Button' && node.props.children === label)
const settled = () => new Promise(done => setTimeout(done, 5))

test('each sidebar entry opens its page', () => {
  const { shown } = load()
  assert.equal(shown.get('nav').data.path, shown.get('page').data.path)
  assert.equal(shown.get('inbox-nav').data.path, shown.get('inbox').data.path)
})

test('the page lists the rows of the REST route', async () => {
  const { text } = load({ rest: async path => path })
  globalThis.answer = { data: { pings: [{ id: 1, agent: 'agent-a', session_id: 's1', created_at: 0 }] } }
  assert.match(text(), /agent-a.*s1.*1970-01-01/)
  assert.equal(await globalThis.query.queryFn(), '/pings')
})

test('a new ping refreshes the list', () => {
  const { listeners, text } = load()
  text()
  listeners['plugin.pm-hub.ping.added']({})
  assert.deepEqual(globalThis.invalidated, [{ queryKey: globalThis.query.queryKey }])
})

test('empty, failed and out-of-date lists each say so', () => {
  const { text } = load()
  globalThis.answer = { data: { pings: [] } }
  assert.match(text(), /No pings yet/)
  globalThis.answer = { isError: true }
  assert.match(text(), /Could not load the pings/)
  globalThis.answer = { data: { pings: [] }, isError: true }
  assert.match(text(), /may be out of date/)
})

test('the sidebar shows how many requests need the owner, and follows an event', async () => {
  const requests = [row(1), row(2), row(3, { status: 'done' })]
  const { listeners, shown } = load({ requests })
  await settled()
  assert.equal(shown.get('inbox-nav').data.label, 'CEO Inbox (2)')
  requests.splice(0)
  await listeners['plugin.pm-hub.requests.changed']({})
  assert.equal(shown.get('inbox-nav').data.label, 'CEO Inbox')
})

test('a change during a running refresh is not missed, and the older answer does not win', async () => {
  const replies = []
  const { listeners, shown } = load({ rest: () => new Promise(done => replies.push(done)) })
  await settled()
  void listeners['plugin.pm-hub.requests.changed']({})
  await settled()
  assert.equal(replies.length, 2)
  replies[1]({ requests: [], projects: [] })
  await settled()
  replies[0]({ requests: [row(1)], projects: [] })
  await settled()
  assert.equal(shown.get('inbox-nav').data.label, 'CEO Inbox')
})

test('a failing refresh keeps the count and does not throw', async () => {
  const { listeners, shown } = load({ rest: async () => Promise.reject(new Error('offline')) })
  await listeners['plugin.pm-hub.requests.changed']({})
  assert.equal(shown.get('inbox-nav').data.label, 'CEO Inbox')
})

test('a line shows priority, project, subject, status, kind and age', () => {
  const { inbox } = load({ requests: [row(1, { priority: 'urgent' }), row(2, { project: null, project_name: null })] })
  const lines = all(inbox(), node => node.type === 'li').map(line => JSON.stringify(line))
  assert.match(lines[0], /Urgent.*Alpha.*Subject 1.*Approval · 5m ago.*Needs you/)
  assert.match(lines[1], /Normal.*Company.*Subject 2/)
})

test('the filters show their counts and narrow the list', () => {
  const { inbox } = load({ requests: [row(1), row(2, { project: null }), row(3, { status: 'with_pm' })] })
  const subjects = () => all(inbox(), node => node.type === 'li').map(line => /Subject \d/.exec(JSON.stringify(line))[0])
  assert.deepEqual(subjects(), ['Subject 1', 'Subject 2'])
  assert.deepEqual(
    all(inbox(), node => node.type === 'SelectItem').map(item => item.props.children),
    ['All projects (2)', 'Company (1)', 'Alpha (1)']
  )
  all(inbox(), node => node.type === 'Select')[0].props.onValueChange('company')
  assert.deepEqual(subjects(), ['Subject 2'])
  all(inbox(), node => node.type === 'Select')[0].props.onValueChange('project:alpha')
  all(inbox(), node => node.type === 'SegmentedControl')[0].props.onChange('with_pm')
  assert.deepEqual(subjects(), ['Subject 3'])
})

test('opening a line goes to the session it came from', async () => {
  const { called, inbox } = load({ requests: [row(1)] })
  all(inbox(), node => node.type === 'RowButton')[0].props.onClick()
  await settled()
  assert.deepEqual(called, [['openSession', 's1', { profile: 'agent-a' }]])
})

test('an approval is confirmed with its details, saved, then sent into the session', async () => {
  const delivery = { message: 'APPROVED', submission_id: 'id-1', late: false }
  const order = []
  const { called, inbox } = load({
    requests: [row(1)],
    rest: async (path, options) => (options && order.push([path, options.body]), { request: row(1, { delivery }), requests: [] })
  })
  button(inbox(), 'Approve')[0].props.onClick()
  assert.deepEqual(order, [])
  const [dialog] = all(inbox(), node => node.type === 'ConfirmDialog')
  assert.match(JSON.stringify(dialog), /Subject 1.*Body 1/)
  await dialog.props.onConfirm()
  assert.deepEqual(order, [['/requests/1/answer', { decision: 'approved' }]])
  assert.deepEqual(called, [
    ['request', 'prompt.submit', { session_id: 's1', profile: 'agent-a', text: 'APPROVED', submission_id: 'id-1' }]
  ])
})

test('an answer that could not be sent says so and can be sent again', async () => {
  const delivery = { message: 'APPROVED', submission_id: 'id-1', late: true }
  const { called, inbox } = load({ requests: [row(1, { status: 'with_pm', decision: 'approved', delivery })] })
  globalThis.hostCall = (name, args) => (called.push(name), name === 'request' ? Promise.reject(new Error('offline')) : undefined)
  all(inbox(), node => node.type === 'SegmentedControl')[0].props.onChange('with_pm')
  await button(inbox(), 'Send again')[0].props.onClick()
  assert.deepEqual(called, ['request', 'notify'])
})

test('a question in words has no Approve button', () => {
  const { inbox } = load({ requests: [row(1, { kind: 'information' })] })
  assert.equal(button(inbox(), 'Approve').length, 0)
  assert.equal(button(inbox(), 'Reply in chat').length, 1)
})

test('the owner can change the priority of an open request', async () => {
  const { called, inbox } = load({ requests: [row(1)] })
  all(inbox(), node => node.type === 'DropdownMenuItem')[0].props.onSelect()
  await settled()
  assert.deepEqual(called, [['/requests/1/priority', { method: 'POST', body: { priority: 'urgent' } }]])
})

test('colours come from the theme', () => {
  assert.doesNotMatch(source, /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i)
})
