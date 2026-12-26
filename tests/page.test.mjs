// The page half, loaded the way Hermes loads it: its imports are swapped for stand-ins.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const source = await readFile(new URL('../pm-hub/desktop/plugin.js', import.meta.url), 'utf8')

const sdk = `
export const Badge = 'Badge', Button = 'Button', ConfirmDialog = 'ConfirmDialog', RowButton = 'RowButton', CopyButton = 'CopyButton'
export const Dialog = 'Dialog', DialogContent = 'DialogContent', DialogHeader = 'DialogHeader', DialogTitle = 'DialogTitle'
export const Input = 'Input', Textarea = 'Textarea', SearchField = 'SearchField'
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
export const ROUTES_AREA = 'routes', SIDEBAR_NAV_AREA = 'sidebar.nav', SIDEBAR_NAV_PREFS_AREA = 'prefs'
export const useQuery = options => { globalThis.query = options; (globalThis.queries ??= []).push(options); return globalThis.answer }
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

function load({ requests = [], rest, call } = {}) {
  const listeners = {}
  const shown = new Map()
  const called = []
  const data = { requests, projects: [{ project: 'alpha', name: 'Alpha' }] }
  globalThis.invalidated = []
  globalThis.states = []
  globalThis.running = undefined
  globalThis.hostCall = (name, args) => (called.push([name, ...args]), Promise.resolve(call?.(name, ...args)))
  const register = item => {
    shown.set(item.id, item)
    return () => shown.delete(item.id)
  }
  const answer = rest ?? (async (path, options) => (options && called.push([path, options]), data))
  plugin.register({
    rest: async (path, options) => (path === '/roles' ? { agents: [], ...(await answer(path, options)) } : answer(path, options)),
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
    projects: answer => {
      globalThis.answer = { data: { requests, projects: [], ceo: null, setup: null, ...answer } }
      return draw('projects')
    },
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
  const rest = async path => (path === '/requests' ? new Promise(done => replies.push(done)) : { agents: [] })
  const { listeners, shown } = load({ rest })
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
  dialog.props.onConfirm()
  await settled()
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

// --- projects ---

const proposal = changes => row(7, { purpose: 'project', project: null, project_name: null, ...changes })
const start = { agent: 'pm-x', title: 'Project chat', cwd: '/x', message: 'Go', submission_id: 'go' }

/** The backend and Hermes, as far as creating an agent goes. `fail` is the step that breaks. */
function setupWorld({ fail, setup, vault } = {}) {
  const steps = []
  let exists = false
  const step = (name, answer) => {
    steps.push(name)
    if (name === fail) throw new Error(`500: {"detail":"It \\"broke\\""}`)
    return answer
  }
  const rest = async (path, options) => {
    if (path === '/vault') return { connected: vault !== 'none', provider: 'bitwarden' }
    if (path === '/vault/check') return step('vault', { read: vault !== 'broken', detail: 'Token revoked.' })
    if (!options) return { requests: [], projects: [] }
    if (path === '/setups') return step('begin', { id: 4, agent: 'pm-x', soul: 'S', description: 'D' })
    if (path.endsWith('/files')) return step('files', {})
    if (path.endsWith('/finish')) {
      const delivery = { message: 'APPROVED', submission_id: 'a7' }
      return step('finish', { request: proposal({ delivery }), start })
    }
    if (path.endsWith('/undo')) return step('undo', { delete_agent: exists ? 'pm-x' : null })
    if (path.endsWith('/chat')) return step(`chat ${options.body.started}`, {})
    return step(path, { request: proposal({ delivery: { message: 'NO', submission_id: 'n7' } }) })
  }
  const call = (name, method, params) => {
    if (name === 'deleteProfile') exists = false
    if (method.kind === 'error') {
      globalThis.shown = `${method.title}: ${method.message}`
      return steps.push('failed')
    }
    if (name === 'notifyError' || name === 'notify') return steps.push(name)
    if (params?.argv?.includes('secrets')) return step(`secrets ${params.argv.at(-1)}`, { code: 0, output: 'O' })
    const answer = step(name === 'request' ? method : name, { code: 0, output: '', ...(method === 'session.create' && { stored_session_id: 's9' }) })
    if (method === 'profiles.create') exists = true
    return answer
  }
  return { steps, ...load({ requests: [proposal({ setup })], rest, call }) }
}

async function press(world, label) {
  button(world.inbox(), label)[0].props.onClick()
  all(world.inbox(), node => node.type === 'ConfirmDialog')[0].props.onConfirm()
  assert.equal(all(world.inbox(), node => node.type === 'ConfirmDialog').length, 0)
  await settled()
}

test('approving a proposal creates the agent, saves last, then sends the answer and starts the agent', async () => {
  const world = setupWorld()
  await press(world, 'Approve')
  assert.deepEqual(world.steps.filter(step => step !== 'notify'), [
    'secrets status', 'secrets sync', 'vault',
    'begin', 'profiles.create', 'files', 'profiles.configure', 'cli.exec', 'cli.exec', 'plugins.manage', 'finish',
    'prompt.submit', 'session.create', 'chat false', 'prompt.submit', 'chat true'
  ])
})

for (const fail of ['profiles.create', 'files', 'cli.exec', 'plugins.manage', 'finish']) {
  test(`a setup that fails at "${fail}" is undone and reported`, async () => {
    const world = setupWorld({ fail })
    await press(world, 'Approve')
    const undone = fail === 'profiles.create' ? ['undo'] : ['undo', 'deleteProfile', 'undo']
    assert.deepEqual(world.steps.slice(-undone.length - 1), [...undone, 'failed'])
    assert.ok(!world.steps.includes('prompt.submit'))
    assert.match(globalThis.shown, /^Could not .+: It "broke" Nothing was left behind\.$/)
  })
}

for (const [vault, said] of [['none', /Connect a vault first/], ['broken', /cannot read from Bitwarden any more\. Token revoked/]]) {
  test(`with the vault "${vault}" an approval creates nothing`, async () => {
    const world = setupWorld({ vault })
    await press(world, 'Approve')
    assert.ok(!world.steps.includes('begin'))
    assert.equal(world.steps.at(-1), 'failed')
    assert.match(globalThis.shown, said)
  })
}

test('an interrupted setup is cleaned up before the next try', async () => {
  const world = setupWorld({ setup: { id: 3, late: true } })
  await press(world, 'Approve')
  assert.deepEqual(world.steps.filter(step => step !== 'notify').slice(0, 5), ['undo', 'secrets status', 'secrets sync', 'vault', 'begin'])
})

test('a running setup offers no buttons', () => {
  const { inbox } = setupWorld({ setup: { id: 3, late: false } })
  assert.equal(button(inbox(), 'Approve').length, 0)
  assert.match(JSON.stringify(inbox()), /Setting up/)
})

test('a denial takes the comment along', async () => {
  const order = []
  const rest = async (path, options) =>
    (options && order.push(options.body), { request: row(1, { delivery: { message: 'NO', submission_id: 'n' } }), requests: [] })
  const { inbox } = load({ requests: [row(1)], rest })
  button(inbox(), 'Deny')[0].props.onClick()
  const field = all(inbox(), node => node.type === 'Textarea')[0]
  let kept = 0
  for (const key of [' ', 'Enter', 'Escape']) field.props.onKeyDown({ key, stopPropagation: () => (kept += 1) })
  assert.equal(kept, 2) // a space must not confirm the dialog, Escape still closes it
  field.props.onChange({ target: { value: ' Smaller. ' } })
  all(inbox(), node => node.type === 'ConfirmDialog')[0].props.onConfirm()
  await settled()
  assert.deepEqual(order, [{ decision: 'denied', comment: 'Smaller.' }])
})

const project = changes => ({
  project: 'alpha', name: 'Alpha', status: 'working', report: 'Half done', reported_at: 0, archived_at: null,
  project_manager: 'pm-alpha', chat_session: 's5', start: null, needs_you: 2, ...changes
})

test('a project line shows name, manager, report, open requests and status', () => {
  const { projects } = load()
  const page = projects({ projects: [project(), project({ project: 'old', name: 'Old', archived_at: 1 })] })
  const lines = all(page, node => node.type === 'li').map(line => JSON.stringify(line))
  assert.equal(lines.length, 1)
  assert.match(lines[0], /Alpha.*pm-alpha.*Half done.*2 need you.*Working/)
})

test('without a CEO the page offers to create one, and otherwise to talk to it', async () => {
  const { called, projects } = load()
  assert.equal(button(projects({}), 'Create the CEO').length, 1)
  button(projects({ ceo: { agent: 'ceo', chat_session: 's1', start: null } }), 'Talk to the CEO')[0].props.onClick()
  await settled()
  assert.deepEqual(called, [['openSession', 's1', { profile: 'ceo' }]])
})

test('a project page shows its own requests, brief and files', async () => {
  const requests = [row(1), row(2, { project: 'beta' })]
  const { projects } = load({ requests })
  const answer = { projects: [project()], brief: 'THE BRIEF', files: [{ path: 'a/b.md', size: 2048, changed_at: 0 }], folder: '/f' }
  all(projects(answer), node => node.type === 'RowButton')[0].props.onClick()
  const drawn = JSON.stringify(projects(answer))
  assert.match(drawn, /Subject 1.*THE BRIEF.*a\/b\.md.*2 KB/)
  assert.doesNotMatch(drawn, /Subject 2/)
})

const locked = { connected: false, provider: null, checked_at: null }

test('without a vault the page says so, and Check again unlocks it and tells the CEO', async () => {
  const tell = { agent: 'ceo', session_id: 's1', message: 'CONNECTED', submission_id: 'v1' }
  const rest = async (path, options) =>
    path === '/vault/check' ? (assert.deepEqual(options.body, { provider: 'bitwarden', status: 'status', sync_code: 0, sync: 'sync' }),
      { installed: true, connected: true, read: true, detail: '', tell }) : { requests: [], projects: [] }
  const { called, projects } = load({ rest, call: (name, method, params) => ({ code: 0, output: params?.argv?.at(-1) }) })
  assert.equal(button(projects({ vault: { ...locked, connected: true, provider: 'bitwarden', checked_at: 0 } }), 'Connect a vault').length, 0)
  const page = projects({ vault: locked })
  assert.match(JSON.stringify(page), /Connect a vault first/)
  button(page, 'Connect a vault')[0].props.onClick()
  let open = projects({ vault: locked })
  assert.match(JSON.stringify(open), /onepassword token.*○ Tool installed/)
  all(open, node => node.type === 'SegmentedControl')[0].props.onChange('bitwarden')
  open = projects({ vault: locked })
  assert.match(JSON.stringify(open), /secrets bitwarden setup/)
  assert.equal(all(open, node => ['Input', 'Textarea', 'input'].includes(node.type)).length, 0) // no place for a token
  await button(open, 'Check again')[0].props.onClick()
  assert.match(JSON.stringify(projects({ vault: locked })), /✓ Test read passed.*Projects are unlocked/)
  assert.deepEqual(called.filter(([, method]) => method === 'cli.exec').map(call => call[2].argv.slice(0, 4)),
    Array(2).fill(['-p', 'default', 'secrets', 'bitwarden']))
  assert.equal(called.find(([, method]) => method === 'prompt.submit')[2].text, 'CONNECTED')
  button(projects({ vault: locked }), 'Close')[0].props.onClick()
  assert.equal(all(projects({ vault: locked }), node => node.type === 'Dialog').length, 0)
})

test('a failed check shows which step is missing and what Hermes said', async () => {
  const rest = async path => (path === '/vault/check' ? { installed: true, connected: false, read: false, detail: 'No token.', tell: null } : {})
  const { projects } = load({ rest, call: () => ({ code: 1, output: '' }) })
  button(projects({ vault: locked }), 'Connect a vault')[0].props.onClick()
  await button(projects({ vault: locked }), 'Check again')[0].props.onClick()
  const page = projects({ vault: locked })
  assert.match(JSON.stringify(page), /✓ Tool installed.*✗ Vault connected.*✗ Test read passed.*No token\./)
  button(page, 'Close')[0].props.onClick()
})

test('the CEO can open the vault window from any page', () => {
  const { called, listeners, projects } = load()
  listeners['plugin.pm-hub.vault.setup']({ payload: { provider: 'bitwarden' } })
  assert.deepEqual(called.at(-1), ['navigate', '/company-projects'])
  const page = projects({ vault: locked })
  assert.match(JSON.stringify(page), /secrets bitwarden setup/)
  button(page, 'Close')[0].props.onClick()
})

test('an agent that never started can be started', async () => {
  const { called, projects } = load({ call: (name, method) => (method === 'session.create' ? { stored_session_id: 's9' } : {}) })
  await button(projects({ ceo: { agent: 'pm-x', chat_session: null, start } }), 'Start the agent')[0].props.onClick()
  assert.deepEqual(called.filter(([name]) => name !== '/agents/pm-x/chat').map(([name, method]) => (name === 'request' ? method : name)),
    ['session.create', 'prompt.submit', 'openSession'])
})

// --- roles ---

const roles = [
  { role: 'ceo', name: 'CEO', access: 'Reads all projects' },
  { role: 'project-manager', name: 'Project Manager', access: 'Reads and writes its own project' }
]
const holder = changes => ({
  agent: 'pm-x', role: 'Project Manager', soul: 'S', folder: '/x', toolsets_off: ['terminal', 'code_execution'],
  version: 'v2', up_to_date: true, ...changes
})

test('the Role Hub lists the roles with their access and filters them', () => {
  const { shown } = load()
  const draw = () => {
    globalThis.slot = 0
    globalThis.answer = { data: { roles, agents: [] } }
    return shown.get('roles').render()
  }
  const lines = () => all(draw(), node => node.type === 'li').map(line => JSON.stringify(line))
  assert.equal(lines().length, 2)
  assert.match(lines()[0], /CEO.*Reads all projects/)
  all(draw(), node => node.type === 'SearchField')[0].props.onChange('manager')
  assert.equal(lines().length, 1)
  assert.match(lines()[0], /Project Manager/)
})

test('our entries come first in the sidebar', () => {
  const { shown } = load()
  assert.deepEqual(shown.get('order').data.order, ['pm-hub:inbox-nav', 'pm-hub:projects-nav', 'pm-hub:roles-nav', 'pm-hub:nav'])
  for (const id of shown.get('order').data.order) assert.ok(shown.has(id.replace('pm-hub:', '')), id)
})

for (const [name, agent, setting, soul, applied] of [
  ['an agent with an old role gets the current one', holder({ up_to_date: false }), '["terminal","code_execution"]', 'S', true],
  ['a tool that was switched on again is switched off', holder(), '["terminal"]', 'S', true],
  ['a role text that was edited is put back', holder(), '["terminal","code_execution"]', 'My own', true],
  ['an agent that fits its role is left alone', holder(), '["terminal","code_execution"]', 'S', false]
]) {
  test(name, async () => {
    const saved = []
    const reloads = true
    const rest = async (path, options) => (options && saved.push([path, options.body]), { requests: [], roles, agents: [agent] })
    const call = (kind, method, params) =>
      method === 'profiles.describe' ? { soul } : method === 'plugins.manage' ? { gateway_reloaded: reloads } : { code: 0, output: params?.argv?.includes('get') ? setting : '' }
    const { called, shown } = load({ rest, call })
    await settled()
    called.length = saved.length = 0
    globalThis.queries = []
    globalThis.slot = 0
    globalThis.answer = { data: { roles, agents: [agent] } }
    shown.get('roles').render()
    await globalThis.queries.find(query => query.queryKey.includes('check')).queryFn()
    const set = called.filter(([, method, params]) => method === 'cli.exec' && params.argv.includes('set')).map(call => call[2].argv)
    assert.deepEqual(set, applied ? [
      ['-p', 'pm-x', 'config', 'set', 'agent.disabled_toolsets', '["terminal","code_execution"]'],
      ['-p', 'pm-x', 'config', 'set', 'terminal.cwd', '/x']
    ] : [])
    const switched = called.filter(([, method]) => method === 'plugins.manage').map(call => [call[2].profile, call[2].enable])
    assert.deepEqual(switched, agent.up_to_date ? [] : [['pm-x', false], ['pm-x', true]])
    assert.deepEqual(saved, applied ? [['/agents/pm-x/role', { version: 'v2' }]] : [])
    assert.equal(called.filter(([kind]) => kind === 'notify').length, applied ? (agent.up_to_date ? 1 : 2) : 0)
  })
}

test('an agent that did not load the current code is reported and tried again', async () => {
  const saved = []
  const rest = async (path, options) =>
    (options && saved.push(path), { requests: [], roles, agents: [holder({ up_to_date: false })] })
  const call = (kind, method) => (method === 'plugins.manage' ? { gateway_reloaded: false } : { code: 0, output: '' })
  const { called } = load({ rest, call })
  await settled()
  assert.deepEqual(saved, [])
  const notices = called.filter(([kind]) => kind === 'notify').map(([, notice]) => notice)
  assert.deepEqual(notices.map(notice => [notice.id, notice.kind]), [['pm-hub-update', 'warning'], ['pm-hub-update', 'error']])
  assert.match(notices[1].message, /pm-x are not active yet/)
})

test('during an update a message names the agent until all are done, and a failure does not stop the others', async () => {
  const saved = []
  const agents = ['pm-a', 'pm-b', 'pm-c'].map(agent => holder({ agent, up_to_date: false }))
  const rest = async (path, options) => (options && saved.push(path), { requests: [], roles, agents })
  const call = (kind, method, params) =>
    method === 'plugins.manage' ? { gateway_reloaded: params.profile !== 'pm-a' } : { code: 0, output: '' }
  const { called } = load({ rest, call })
  await settled()
  const notices = called.filter(([kind]) => kind === 'notify').map(([, notice]) => notice)
  assert.ok(notices.every(notice => notice.id === 'pm-hub-update'))
  assert.deepEqual(notices.map(notice => notice.title), [
    'Updating your agents: 1 of 3', 'Updating your agents: 2 of 3', 'Updating your agents: 3 of 3',
    'Not every agent has the current rules'
  ])
  assert.match(notices[3].message, /pm-a/)
  assert.doesNotMatch(notices[3].message, /pm-b|pm-c/)
  assert.deepEqual(saved, ['/agents/pm-b/role', '/agents/pm-c/role'])
})

test('an approved access can get a last day, and only that kind of request asks for one', async () => {
  for (const [purpose, day, sent] of [
    ['access', '2030-01-31', { decision: 'approved', ends_at: new Date(2030, 0, 31, 23, 59, 59, 999).getTime() }],
    ['access', '', { decision: 'approved' }],
    ['plan', null, { decision: 'approved' }]
  ]) {
    const saved = []
    const request = row(1, { purpose })
    const rest = async (path, options) =>
      (options && saved.push(options.body), { request: { ...request, delivery: {} }, requests: [request], projects: [] })
    const { shown } = load({ rest })
    const draw = () => {
      globalThis.slot = 0
      globalThis.answer = { data: { requests: [request], projects: [] } }
      return shown.get('inbox').render()
    }
    button(draw(), 'Approve')[0].props.onClick()
    const [field] = all(draw(), node => node.type === 'Input')
    assert.equal(Boolean(field), purpose === 'access')
    if (day) field.props.onChange({ target: { value: day } })
    all(draw(), node => node.type === 'ConfirmDialog')[0].props.onConfirm()
    await settled()
    assert.deepEqual(saved, [sent])
  }
})

test('the project page lists the open folders, and Revoke closes one', async () => {
  const saved = []
  const { shown } = load({ rest: async (path, options) => (options && saved.push(path), { requests: [], projects: [] }) })
  const project = { project: 'alpha', name: 'Alpha', status: 'working', project_manager: 'pm-alpha', needs_you: 0 }
  const draw = grants => {
    globalThis.slot = 0
    globalThis.answer = { data: { requests: [], projects: [project], ceo: null, setup: null, folder: '/a', brief: 'B', files: [], grants } }
    return shown.get('projects').render()
  }
  all(draw([]), node => node.type === 'RowButton')[0].props.onClick()
  assert.match(JSON.stringify(draw([])), /cannot read or write any other folder/)
  const page = draw([
    { request: 7, folder: '/b', mode: 'read', ends_at: null },
    { request: 8, folder: '/c', mode: 'read-write', ends_at: 0 + 86_400_000 }
  ])
  assert.match(JSON.stringify(page), /\/b.*Read · no end date.*\/c.*Read and write · until 1970-01-02/)
  button(page, 'Revoke')[1].props.onClick()
  await settled()
  assert.deepEqual(saved, ['/grants/8/revoke'])
})

test('colours come from the theme', () => {
  assert.doesNotMatch(source, /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i)
})
