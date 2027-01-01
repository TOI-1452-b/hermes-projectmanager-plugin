// The page half, loaded the way Hermes loads it: its imports are swapped for stand-ins.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const { version: VERSION } = JSON.parse(await readFile(new URL('../pm-hub/dashboard/manifest.json', import.meta.url), 'utf8'))
const source = await readFile(new URL('../pm-hub/desktop/plugin.js', import.meta.url), 'utf8')

const sdk = `
export const Badge = 'Badge', Button = 'Button', ConfirmDialog = 'ConfirmDialog', RowButton = 'RowButton', CopyButton = 'CopyButton'
export const Dialog = 'Dialog', DialogContent = 'DialogContent', DialogHeader = 'DialogHeader', DialogTitle = 'DialogTitle'
export const Input = 'Input', Textarea = 'Textarea', SearchField = 'SearchField', MessageTextContent = 'MessageTextContent'
export const Tabs = 'Tabs', TabsList = 'TabsList', TabsTrigger = 'TabsTrigger'
export const OVERLAY_SURFACE_SELECTOR = '.overlay', isEditableTarget = target => Boolean(target.editable)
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
export const useQuery = options => { globalThis.query = options; (globalThis.queries ??= []).push(options); return globalThis.answer }
`
const runtime = `
// Each component has its own state, by its name.
const node = (type, props, key) => {
  if (typeof type !== 'function') return { type, props, key }
  const outer = [globalThis.scope, globalThis.slot]
  globalThis.scope = type.name
  globalThis.slot = 0
  try { return type(props) } finally { [globalThis.scope, globalThis.slot] = outer }
}
export const jsx = node, jsxs = node, Fragment = 'Fragment'
`
// State survives between two renders, in call order.
const react = `
export const useState = initial => {
  const slot = globalThis.scope + globalThis.slot++
  if (!(slot in globalThis.states)) globalThis.states[slot] = initial
  return [globalThis.states[slot], value => (globalThis.states[slot] = value)]
}
export const useRef = initial => useState({ current: initial })[0]
export const useEffect = effect => { globalThis.effect = effect }
`
const url = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const { default: plugin } = await import(
  url(
    source
      .replace('START_WAIT_MS = 2_000', 'START_WAIT_MS = 1')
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
  const registered = []
  const saved = globalThis.saved ?? {}
  const data = { requests, projects: [{ project: 'alpha', name: 'Alpha' }] }
  globalThis.invalidated = []
  globalThis.states = {}
  globalThis.running = undefined
  globalThis.hostCall = (name, args) => (called.push([name, ...args]), Promise.resolve(call?.(name, ...args)))
  const register = item => {
    registered.push(item)
    shown.set(item.id, item)
    return () => shown.delete(item.id)
  }
  const answer = rest ?? (async (path, options) => (options && called.push([path, options]), data))
  plugin.register({
    rest: async (path, options) => (path === '/roles' ? { agents: [], plugin: VERSION, ...(await answer(path, options)) } : answer(path, options)),
    onEvent: (type, listener) => (listeners[type] = listener),
    setInterval: () => () => undefined,
    storage: { get: (key, fallback) => saved[key] ?? fallback, set: (key, value) => (saved[key] = value) },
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
    registered,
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
const settled = (ms = 5) => new Promise(done => setTimeout(done, ms))

test('each sidebar entry opens its page', () => {
  const { shown } = load()
  for (const id of ['inbox', 'projects', 'roles']) assert.equal(shown.get(`${id}-nav`).data.path, shown.get(id).data.path)
})

test('empty, failed and out-of-date lists each say so', () => {
  const { shown } = load()
  const text = answer => {
    globalThis.slot = 0
    globalThis.answer = answer
    return JSON.stringify(shown.get('roles').render())
  }
  assert.match(text({ data: { roles: [], agents: [] } }), /No role matches/)
  assert.match(text({ isError: true }), /Could not load the roles/)
  assert.match(text({ data: { roles: [], agents: [] }, isError: true }), /may be out of date/)
})

test('every column that can hide has its rule, and the name of a project keeps its room', () => {
  const rules = source.match(/\$\{\[([\d, ]+)\]\.map\(rem => `@container/)[1].split(', ').map(Number)
  const hides = [...source.matchAll(/^\s*(?:\{.*)?hide: (\d+)/gm)].map(found => Number(found[1]))

  assert.ok(hides.length > 5)
  assert.deepEqual(hides.filter(rem => !rules.includes(rem)), [])

  const sizes = source
    .match(/const PROJECT_COLUMNS = \[([\s\S]*?)\n\]/)[1]
    .split(/\n  \},?/)
    .map(text => ({
      id: [...text.matchAll(/^\s*id: '(\w+)'/gm)][0]?.[1],
      hide: Number(text.match(/hide: (\d+)/)?.[1] || 0),
      size: text.match(/width: '([\d.]+)(rem|%)'/)
    }))
    .filter(({ size }) => size)
  const without = source.match(/NOT_ARCHIVED = new Set\(\[(.*?)\]\)/)[1].match(/\w+/g)
  const archived = [...sizes.filter(({ id }) => !without.includes(id)), { hide: 0, size: source.match(/id: 'delete',[\s\S]*?width: '([\d.]+)(rem)'/) }]

  // The name gets what the others leave. Widths of the list in rem, from a small to a wide window.
  for (const columns of [sizes, archived]) {
    for (let list = 36; list <= 120; list++) {
      const others = columns
        .filter(({ hide }) => list >= hide)
        .reduce((sum, { size: [, size, unit] }) => sum + (unit === '%' ? (list * size) / 100 : Number(size)), 0)

      assert.ok(list - others >= 7, `${list - others}rem are left at ${list}rem`)
    }
  }
})

test('the three entries share a prefix, and each page has the name of its entry', async () => {
  const { shown } = load()
  await settled()
  globalThis.answer = { data: { requests: [], projects: [], roles: [], agents: [], ceo: null, setup: null } }
  const names = ['inbox', 'projects', 'roles'].map(id => {
    globalThis.slot = 0
    const [heading] = all(shown.get(id).render(), node => node.type === 'h1')
    assert.equal(heading.props.children, shown.get(`${id}-nav`).data.label)
    assert.equal(shown.get(id).title, heading.props.children)
    return heading.props.children
  })
  assert.deepEqual(names, ['Company · Inbox', 'Company · Projects', 'Company · Roles'])
})

test('the sidebar shows how many requests need the owner, and follows an event', async () => {
  const requests = [row(1), row(2), row(3, { status: 'done' })]
  const { listeners, shown } = load({ requests })
  await settled()
  assert.equal(shown.get('inbox-nav').data.label, 'Company · Inbox (2)')
  requests.splice(0)
  await listeners['plugin.pm-hub.requests.changed']({})
  assert.equal(shown.get('inbox-nav').data.label, 'Company · Inbox')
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
  assert.equal(shown.get('inbox-nav').data.label, 'Company · Inbox')
})

test('a failing refresh keeps the count and does not throw', async () => {
  const { listeners, shown } = load({
    // Not the roles: that check goes on in the background, into the next tests.
    rest: async path => (path === '/roles' ? {} : Promise.reject(new Error('offline')))
  })
  await listeners['plugin.pm-hub.requests.changed']({})
  assert.equal(shown.get('inbox-nav').data.label, 'Company · Inbox')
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

const segments = (page, id) =>
  all(page, node => node.type === 'SegmentedControl' && node.props.options.some(option => option.id === id))[0]?.props
const rowsOf = page => all(page, node => node.type === 'tr' && node.props.onClick)
const names = page => all(page, node => 'data-row' in (node.props ?? {})).map(node => node.props.children)
const search = (page, text) => all(page, node => node.type === 'SearchField')[0].props.onChange(text)
const header = (page, label) =>
  all(page, node => node.type === 'th' && node.props['aria-label'] === label).flatMap(node => all(node, inner => inner.type === 'button'))[0]
const choose = (page, tab) => all(page, node => node.type === 'Tabs')[0].props.onValueChange(tab)

test('a project line shows name, manager, report, open requests and status, below headers', () => {
  const { projects } = load()
  const page = projects({ projects: [project(), project({ project: 'old', name: 'Old', archived_at: 1 })] })
  assert.deepEqual(all(page, node => node.type === 'th').map(node => node.props['aria-label']),
    ['Project', 'Project Manager', 'Employees', 'Latest report', 'Open requests', 'Updated', 'Status'])
  const lines = rowsOf(page).map(line => JSON.stringify(line))
  assert.equal(lines.length, 1)
  assert.match(lines[0], /Alpha.*pm-alpha.*Half done.*warn.*2.*5m ago.*Working/)
})

const fifty = Array.from({ length: 50 }, (_, i) =>
  project({
    project: `p${i}`, name: `Project ${i}`, project_manager: `pm-${i % 5}`, report: `Step ${i}`, reported_at: i, created_at: 0,
    needs_you: i < 3 ? 1 : 0, status: i % 10 === 9 ? 'finished' : i === 4 ? 'planning' : 'working', archived_at: i >= 45 ? 1 : null
  }))

test('with 50 projects the search narrows the rows and the filter shows its counts', () => {
  const { projects } = load()
  const draw = () => projects({ projects: fifty })
  const filter = () => segments(draw(), 'archived')
  assert.equal(rowsOf(draw()).length, 45)
  assert.deepEqual(filter().options.map(option => option.label),
    ['All (45)', 'Working (41)', 'Waiting for you (3)', 'Done (4)', 'Archived (5)'])
  for (const [text, found] of [['project 44', 1], ['PM-4', 9], ['step 12', 1], ['done', 4], ['planning', 1], ['nothing', 0], ['', 45]]) {
    search(draw(), text)
    assert.equal(rowsOf(draw()).length, found, text)
  }
  for (const [id, found] of [['working', 41], ['waiting', 3], ['finished', 4], ['archived', 5]]) {
    filter().onChange(id)
    assert.equal(rowsOf(draw()).length, found, id)
  }
  search(draw(), 'zzz')
  assert.match(JSON.stringify(draw()), /No project matches your search/)
})

test('open requests come first, then the last update, and a header changes the order', () => {
  const { projects } = load({ requests: [row(1, { project: 'p7', status: 'done', closed_at: 99 })] })
  const draw = () => projects({ projects: fifty })
  assert.deepEqual(names(draw()).slice(0, 5), ['Project 2', 'Project 1', 'Project 0', 'Project 7', 'Project 44'])
  header(draw(), 'Project').props.onClick()
  assert.deepEqual(names(draw()).slice(0, 3), ['Project 0', 'Project 1', 'Project 2'])
  header(draw(), 'Project').props.onClick()
  assert.equal(names(draw())[0], 'Project 44')
  assert.equal(all(draw(), node => node.props?.['aria-sort'] === 'descending').length, 1)
  header(draw(), 'Project').props.onClick()
  assert.equal(names(draw())[0], 'Project 2')
  header(draw(), 'Updated').props.onClick()
  assert.equal(names(draw())[0], 'Project 7')
})

test('the list shows no folder path, only the name at its end', () => {
  const { projects } = load()
  for (const [report, shown] of [
    ['Saved in /opt/data/workspace/company/projects/a/plan.md.', 'Saved in plan.md.'],
    ['See `~/work/b.md` and C:\\Users\\me\\c.txt', 'See `b.md` and c.txt'],
    ['Draft: docs/plan.md, folder /opt/data/x/', 'Draft: plan.md, folder x'],
    ['Path:/opt/a/b.md (reports/2026/q1)', 'Path:b.md (q1)'],
    ['file:///opt/a/b.md', 'b.md'],
    ['Yes and/or no, 24/7, 26/12/2026, https://example.com/a/b.html', 'Yes and/or no, 24/7, 26/12/2026, https://example.com/a/b.html']
  ]) {
    const page = projects({ projects: [project({ report })] })
    const cells = all(page, node => node.type === 'td').filter(node => node.props.title === shown)
    assert.equal(cells.length, 1, `${report} -> ${shown}`)
    assert.equal(cells[0].props.children, shown)
  }
})

test('the search outlives a look at one project, and the whole row opens it', () => {
  const { projects } = load()
  const draw = () => projects({ projects: fifty, brief: 'B', files: [], folder: '/f' })
  search(draw(), 'project 44')
  rowsOf(draw())[0].props.onClick()
  assert.match(JSON.stringify(draw()), /All projects.*Project 44/)
  button(draw(), 'All projects')[0].props.onClick()
  assert.deepEqual(names(draw()), ['Project 44'])
})

test('the arrow keys move between the rows, and / goes to the search bar', () => {
  const { projects } = load()
  const page = projects({ projects: fifty })
  const buttons = all(page, node => 'data-row' in (node.props ?? {}))
  assert.deepEqual(buttons.map(node => node.props.tabIndex).filter(index => index === 0).length, 1)
  const focused = []
  const elements = buttons.map((_, i) => ({ focus: () => focused.push(i), closest: () => ({ querySelectorAll: () => elements }) }))
  const press = (from, key) => from.props.onKeyDown({ key, preventDefault: () => undefined, currentTarget: elements[buttons.indexOf(from)] ?? elements.outside })
  elements.outside = { closest: () => ({ querySelectorAll: () => elements }) }
  press(buttons[3], 'ArrowDown')
  press(buttons[3], 'ArrowUp')
  press(buttons[0], 'ArrowUp')
  press(all(page, node => node.type === 'SearchField')[0], 'ArrowDown')
  press(buttons[3], 'a')
  assert.deepEqual(focused, [4, 2, 0, 0])

  let listener
  let overlay = null
  globalThis.window = { addEventListener: (_, listen) => (listener = listen), removeEventListener: () => (listener = null) }
  globalThis.document = { querySelector: () => overlay }
  let count = 0
  all(page, node => node.type === 'SearchField')[0].props.inputRef.current = { offsetParent: {}, focus: () => (count += 1) }
  const stop = globalThis.effect()
  const type = event => listener({ key: '/', target: {}, preventDefault: () => undefined, ...event })
  type()
  assert.equal(count, 1)
  type({ target: { editable: true } })
  type({ metaKey: true })
  type({ key: 'a' })
  overlay = {}
  type()
  assert.equal(count, 1)
  stop()
  assert.equal(listener, null)
  delete globalThis.window
  delete globalThis.document
})

test('without projects the page says what to do', () => {
  const { projects } = load()
  assert.match(JSON.stringify(projects({ ceo: { agent: 'ceo', chat_session: 's1' } })), /No projects yet.*"Tell the CEO what you want to achieve/)
})

test('without a CEO the page offers to create one, and otherwise to talk to it', async () => {
  const { called, projects } = load()
  assert.equal(button(projects({}), 'Create the CEO').length, 1)
  button(projects({ ceo: { agent: 'ceo', chat_session: 's1', start: null } }), 'Talk to the CEO')[0].props.onClick()
  await settled()
  assert.deepEqual(called, [['openSession', 's1', { profile: 'ceo' }]])
})

test('a project page has tabs for its overview, requests, files and brief', async () => {
  const requests = [row(1), row(2, { project: 'beta' }), row(3, { status: 'done', decision: 'denied', kind: 'information' })]
  const { called, projects } = load({ requests })
  const answer = { projects: [project()], brief: '# Goal\n<img src=x> **bold**', files: [{ path: 'a/b.md', size: 2048, changed_at: 0 }], folder: '/f' }
  const draw = () => projects(answer)
  rowsOf(draw())[0].props.onClick()
  assert.match(JSON.stringify(draw()), /Half done.*5m ago.*Open requests: 2.*Files: 1.*works in \/f/)
  assert.doesNotMatch(JSON.stringify(draw()), /Subject 1/)

  choose(draw(), 'requests')
  assert.deepEqual(all(draw(), node => node.type === 'th').map(node => node.props['aria-label']),
    ['Priority', 'Subject', 'Kind', 'Decision', 'Age', 'Status', 'Actions'])
  assert.deepEqual(names(draw()), ['Subject 1', 'Subject 3'])
  assert.equal(button(draw(), 'Approve').length, 1)
  search(draw(), 'denied')
  assert.deepEqual(names(draw()), ['Subject 3'])
  rowsOf(draw())[0].props.onClick()
  await settled()
  assert.deepEqual(called.at(-1), ['openSession', 's3', { profile: 'agent-a' }])

  choose(draw(), 'brief')
  const [brief] = all(draw(), node => node.type === 'MessageTextContent')
  assert.equal(brief.props.text, '# Goal\n<\u2060img src=x> **bold**') // no tag is left for Hermes to read as HTML
  assert.equal(brief.props.previewOnly, true)
})

test('a request can be approved in the table of its project', async () => {
  const saved = []
  const requests = [row(1)]
  const { projects } = load({ requests, rest: async (path, options) => (options && saved.push([path, options.body]), { request: row(1, { delivery: {} }), requests }) })
  const draw = () => projects({ projects: [project()], files: [] })
  rowsOf(draw())[0].props.onClick()
  choose(draw(), 'requests')
  let stopped = 0
  const cell = all(draw(), node => node.type === 'td' && button(node, 'Approve').length)[0]
  cell.props.onClick({ stopPropagation: () => (stopped += 1) })
  assert.equal(stopped, 1) // the click must not open the chat too
  button(draw(), 'Approve')[0].props.onClick()
  all(draw(), node => node.type === 'ConfirmDialog')[0].props.onConfirm()
  await settled()
  assert.deepEqual(saved, [['/requests/1/answer', { decision: 'approved' }]])
})

test('100 files can be searched, sorted, opened and downloaded', async () => {
  const files = Array.from({ length: 100 }, (_, i) => ({ path: `docs/note ${i}.${i % 2 ? 'md' : 'csv'}`, size: (i * 37) % 100, changed_at: 100 - i }))
  const asked = []
  const { projects } = load({ rest: async path => (asked.push(path), { name: 'n', text: 'TEXT', requests: [] }) })
  const draw = () => projects({ projects: [project()], files, more: true })
  rowsOf(draw())[0].props.onClick()
  assert.match(JSON.stringify(draw()), /Files: 100 or more/)
  choose(draw(), 'files')
  assert.equal(names(draw()).length, 100)
  assert.match(JSON.stringify(draw()), /Only the first files are shown/)
  search(draw(), 'CSV')
  assert.equal(names(draw()).length, 50)
  search(draw(), '')
  for (const [label, first] of [['Name', 'docs/note 0.csv'], ['Size', 'docs/note 27.md'], ['Changed', 'docs/note 0.csv']]) {
    header(draw(), label).props.onClick()
    assert.equal(names(draw())[0], first, label)
  }
  header(draw(), 'Changed').props.onClick()
  assert.equal(names(draw())[0], 'docs/note 99.md')
  rowsOf(draw())[0].props.onClick()
  await settled()
  assert.ok(asked.includes('/projects/alpha/file?path=docs%2Fnote%2099.md'))
  assert.match(JSON.stringify(draw()), /TEXT/)
  assert.equal(button(draw(), 'Download').length, 100)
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

test('our entries sit together below those of Hermes and above those of other plugins', async () => {
  const { registered, shown } = load({ requests: [row(1)] })
  await settled()
  assert.ok(registered.length > 3) // the count registered its entry again
  assert.deepEqual(new Set(registered.map(item => item.area)), new Set(['routes', 'sidebar.nav'])) // no order for others
  // As Hermes sorts them: by order, 0 without one, and as they came for the same.
  const others = [{ id: 'other' }, { id: 'kanban', order: 50 }]
  const nav = [...others, ...[...shown.values()].filter(item => item.area === 'sidebar.nav')]
  const sorted = nav.sort((a, b) => (a.order ?? 0) - (b.order ?? 0)).map(item => item.id)
  assert.deepEqual(sorted, ['inbox-nav', 'projects-nav', 'roles-nav', 'other', 'kanban'])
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
  await settled(100)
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
  await settled(100)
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

test('an agent that a second window updated, or that was deleted meanwhile, is no failure', async () => {
  let asked = 0
  const rest = async path => {
    if (path !== '/roles') return { requests: [] }
    asked += 1
    // pm-b is deleted during the update. The other window is done with pm-a a moment later.
    const agents = asked === 1 ? ['pm-a', 'pm-b'] : ['pm-a']
    return { requests: [], roles, agents: agents.map(agent => holder({ agent, up_to_date: asked > 2 })) }
  }
  const call = (kind, method) => (method === 'plugins.manage' ? { unchanged: true } : { code: 0, output: '' })
  const { called } = load({ rest, call })
  await settled(100)
  const last = called.filter(([kind]) => kind === 'notify').at(-1)[1]
  assert.equal(last.kind, 'success')
})

test('the page, the server part and the plugin have the same version', async () => {
  const yaml = await readFile(new URL('../pm-hub/plugin.yaml', import.meta.url), 'utf8')
  assert.ok(source.includes(`const VERSION = '${VERSION}'`))
  assert.ok(yaml.split('\n').includes(`version: ${VERSION}`))
})

for (const [name, first] of [['does not know the agents yet', 'none'], ['calls its old rules current', 'old']]) {
  test(`an old server part that ${name} is replaced, and the agents get the new rules`, async () => {
    let version = 'old'
    const has = { 'pm-a': first, 'pm-b': first }
    const rest = async (path, options) => {
      if (options) has[path.split('/')[2]] = options.body.version
      const limits = version === 'new' ? { goal_turns: 100 } : {}
      return {
        requests: [], roles, plugin: version === 'new' ? VERSION : undefined,
        agents: Object.keys(has).map(agent => holder({ agent, version, up_to_date: has[agent] === version, ...limits }))
      }
    }
    const { called } = load({
      rest,
      call: (kind, method) => {
        if (method === 'plugins.manage') version = 'new'
        return { code: 0, output: '', gateway_reloaded: true }
      }
    })
    await settled()
    assert.deepEqual(has, { 'pm-a': 'new', 'pm-b': 'new' })
    assert.equal(called.filter(([, method, params]) => method === 'cli.exec' && params.argv.includes('goals.max_turns')).length, 2)
    assert.equal(called.filter(([kind, notice]) => kind === 'notify' && notice.kind === 'success').length, 1)
  })
}

test('a server part that stays old is reported, and the agents are not updated again and again', async () => {
  const saved = []
  const rest = async (path, options) =>
    (options && saved.push(path), { requests: [], roles, plugin: '0.1.0', agents: [holder({ agent: 'pm-a' })] })
  const { called } = load({ rest, call: () => ({ code: 0, output: '', gateway_reloaded: true }) })
  await settled()
  assert.deepEqual(saved, ['/agents/pm-a/role'])
  const last = called.filter(([kind]) => kind === 'notify').at(-1)[1]
  assert.equal(last.title, 'Pm-ai-hub is not completely updated')
})

test('failures while the server part starts are waited out, and one that stays is reported', async () => {
  for (const starts of [true, false]) {
    let asked = 0
    const rest = async path => {
      // As seen on a server: not there yet, then the old server part is thrown away, then the new one answers.
      if (path === '/roles' && ++asked === 1) throw new Error('404: {"detail":"Plugin not found"}')
      if (path === '/roles' && (asked === 2 || !starts)) throw new Error('500: Internal Server Error')
      return { requests: [], roles, agents: [] }
    }
    const { called } = load({ rest })
    await new Promise(done => setTimeout(done, 100))
    assert.equal(asked, starts ? 3 : 10)
    assert.deepEqual(called.map(([kind]) => kind), starts ? [] : ['notifyError'])
  }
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
  rowsOf(draw([]))[0].props.onClick()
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

const chat = { session_id: 's1', profile: 'agent-a' }
const withGoal = changes =>
  row(1, { delivery: { message: 'Go', submission_id: 'id-1', goal: 'The plan', interrupt: false }, ...changes })

test('an approved plan becomes the goal before the answer is sent, and the answer goes out even without it', async () => {
  for (const fails of [false, true]) {
    const saved = withGoal()
    const { called, inbox } = load({
      requests: [row(1, { purpose: 'plan' })],
      rest: async path => (path === '/requests/1/answer' ? { request: saved } : { requests: [row(1, { purpose: 'plan' })], projects: [] }),
      call: (name, method) => {
        if (fails && method === 'command.dispatch') throw new Error('no')
        return { type: 'send' }
      }
    })
    button(inbox(), 'Approve')[0].props.onClick()
    all(inbox(), node => node.type === 'ConfirmDialog')[0].props.onConfirm()
    await settled()
    assert.deepEqual(called.filter(([name]) => name === 'request').map(([, method, params]) => [method, params]), [
      ['session.resume', { ...chat, omit_messages: true }],
      ['command.dispatch', { ...chat, name: 'goal', arg: 'The plan' }],
      ['prompt.submit', { ...chat, text: 'Go', submission_id: 'id-1' }]
    ])
  }
})

test('paused work offers Continue and Not now, and Not now sends the agent nothing', async () => {
  const line = row(1, { purpose: 'paused', subject: 'PM paused, continue?' })
  const { called, inbox } = load({
    requests: [line],
    rest: async path => (path === '/requests/1/answer' ? { request: { ...line, status: 'done' } } : { requests: [line], projects: [] })
  })
  assert.equal(button(inbox(), 'Continue').length, 1)
  button(inbox(), 'Not now')[0].props.onClick()
  const dialog = all(inbox(), node => node.type === 'ConfirmDialog')[0]
  assert.equal(all(dialog, node => node.type === 'Textarea').length, 0)
  dialog.props.onConfirm()
  await settled()
  assert.deepEqual(called, [])
})

test('work that a restart cut off is started again once, but not a goal the owner paused', async () => {
  for (const status of ['active', 'paused']) {
    const restarts = [{ agent: 'agent-a', session_id: 's1', message: 'Go on', submission_id: `restart-${status}` }]
    const { called, listeners } = load({
      rest: async () => ({ requests: [], projects: [], restarts }),
      call: (name, method) =>
        method === 'session.control.read'
          ? { control: { goal: { status } } }
          : {
              pending: [
                { admission_id: 'ours', execution_generation: 3, status: 'unknown', text: 'Pm-ai-hub: go on' },
                { admission_id: 'typed', execution_generation: 4, status: 'unknown', text: 'Hi' },
                { admission_id: 'next', execution_generation: 5, status: 'queued', text: 'Pm-ai-hub: go on' }
              ]
            }
    })
    await settled()
    await listeners['plugin.pm-hub.requests.changed']()
    await settled()
    assert.deepEqual(
      called.filter(([, method]) => method === 'prompt.submit').map(([, , params]) => params),
      status === 'active' ? [{ ...chat, text: 'Go on', submission_id: 'restart-active' }] : []
    )
    // The turn that the crash cut off is discarded, but never one the owner typed.
    assert.deepEqual(
      called.filter(([, method]) => method === 'prompt.resolve_unknown').map(([, , params]) => params),
      [{ ...chat, admission_id: 'ours', execution_generation: 3 }]
    )
  }
})

test('a project shows how its work stands, and paused work can be continued', async () => {
  const work = { state: 'stalled', why: 'Nothing happened.', turns: 3, goal_turns: 100, last_activity: 0, restarted_at: 1, resumed_at: 2 }
  const { called, projects } = load({
    rest: async path => (path.endsWith('/continue') ? { request: withGoal() } : { requests: [], projects: [] }),
    call: () => ({ type: 'send' })
  })
  const draw = (changes = {}) =>
    projects({ projects: [project({ status: 'working', work: { ...work, ...changes } })], files: [], folder: '/f' })
  assert.match(JSON.stringify(draw()), /Stalled/)
  rowsOf(draw())[0].props.onClick()
  assert.match(JSON.stringify(draw()), /Work: Stalled.*Nothing happened\..*3 of 100.*Hermes was restarted at/)
  assert.equal(button(draw({ state: 'working' }), 'Continue the work').length, 0)
  button(draw(), 'Continue the work')[0].props.onClick()
  await settled()
  assert.ok(called.some(([, method]) => method === 'command.dispatch'))
})

// --- tasks ---

const DAY = 24 * 60 * 60 * 1000
const task = (id, changes = {}) => ({
  id, project: 'alpha', title: `Task ${id}`, description: `About ${id}`, status: 'todo', agent: 'pm-alpha', session_id: 's5',
  request: null, request_status: null, request_project: null, with_ceo: false, notes: [], reviews: [], sent_back: 0, updated_at: Date.now(), ...changes
})
const cards = page => all(page, node => node.type === 'RowButton' && node.props.className === 'pm-hub-card')
const columns = page =>
  Object.fromEntries(all(page, node => node.props?.className === 'pm-hub-column').map(column =>
    [column.props['aria-label'], cards(column).map(card => card.props.children[0].props.children)]))
const picker = page => all(page, node => node.type === 'Select')[0].props

test('Kanban shows one project, the picker switches it, and both choices survive a reload', async t => {
  globalThis.saved = {}
  t.after(() => delete globalThis.saved)
  const asked = []
  const rest = async path => (asked.push(path), { requests: [], projects: [] })
  const listed = [
    project({ needs_you: 0, reported_at: 5 }),
    project({ project: 'beta', name: 'Beta', needs_you: 1 }),
    project({ project: 'gone', name: 'Aaa', archived_at: 9, needs_you: 3 })
  ]
  let { projects } = load({ rest })
  const draw = () => projects({ projects: listed, tasks: [task(1)], files: [] })
  assert.equal(all(draw(), node => node.type === 'Select').length, 0)
  segments(draw(), 'kanban').onChange('kanban')
  assert.equal(segments(draw(), 'archived'), undefined) // the columns show the status
  assert.equal(rowsOf(draw()).length, 0)
  assert.equal(picker(draw()).value, 'beta') // it waits for the owner
  assert.deepEqual(all(draw(), node => node.type === 'SelectItem').map(item => [item.props.children, item.props.hint]),
    [['Alpha', 'Working'], ['Beta', 'Working'], ['Aaa', 'Archived']])
  listed[1].needs_you = 0
  assert.equal(picker(draw()).value, 'beta') // no jump while somebody looks at it
  picker(draw()).onValueChange('alpha')
  globalThis.queries = []
  draw()
  const query = globalThis.queries.find(({ queryKey }) => queryKey.at(-1) === 'tasks')
  await query.queryFn()
  assert.ok(asked.includes('/projects/alpha/tasks'))
  assert.deepEqual(query.queryKey.slice(0, 2), ['pm-hub', 'projects']) // the events refresh it with the projects

  ;({ projects } = load({ rest }))
  assert.equal(picker(draw()).value, 'alpha')
  button(draw(), 'Open project')[0].props.onClick()
  assert.match(JSON.stringify(draw()), /All projects.*Alpha/)
  button(draw(), 'All projects')[0].props.onClick()
  assert.equal(picker(draw()).value, 'alpha')
  listed.shift() // a project that is gone does not break the board
  assert.equal(picker(draw()).value, 'beta')
})

test('the board tab shows the tasks in their columns, and the search narrows them', () => {
  const tasks = [
    task(1), task(2, { status: 'in_progress', title: 'Write /opt/data/x/plan.md' }), task(3, { status: 'waiting' }),
    task(4, { status: 'done', updated_at: Date.now() - DAY }), task(5, { status: 'done' }),
    task(6, { status: 'done', updated_at: Date.now() - 15 * DAY }), task(7, { status: 'in_review', with_ceo: true, sent_back: 2 })
  ]
  const { projects } = load()
  const draw = (shown = tasks) => projects({ projects: [project()], files: [], tasks: shown })
  rowsOf(draw())[0].props.onClick()
  choose(draw(), 'board')
  assert.equal(all(draw(), node => node.type === 'Select').length, 0)
  assert.deepEqual(columns(draw()), {
    'To do': ['Task 1'], 'In progress': ['Write plan.md'], 'In review': ['Task 7'], 'Waiting for you': ['Task 3'], Done: ['Task 5', 'Task 4']
  })
  assert.deepEqual(all(draw(), node => node.type === 'h2').map(node => node.props.children[1].props.children), [1, 1, 1, 1, 3])
  assert.match(JSON.stringify(cards(draw())[2]), /Task 7.*Waiting for CEO.*Sent back 2×/)
  assert.doesNotMatch(JSON.stringify(cards(draw())[0]), /Sent back|CEO/)
  assert.match(JSON.stringify(cards(draw())[0]), /Task 1.*pm-alpha · 5m ago/)
  search(draw(), 'WRITE')
  assert.deepEqual(Object.values(columns(draw())).flat(), ['Write plan.md'])
  search(draw(), 'nothing')
  assert.match(JSON.stringify(draw()), /No task matches your search/)
  search(draw(), '')
  assert.match(JSON.stringify(draw([])), /No tasks yet\..*Tasks appear once the plan is approved\./)
  button(draw(), 'Show older (1)')[0].props.onClick()
  assert.equal(button(draw(), 'Hide older').length > 0, true)
  assert.deepEqual(columns(draw()).Done, ['Task 5', 'Task 4', 'Task 6'])
})

test('a card opens its details, its chat and its request in the inbox', async () => {
  const waits = task(3, {
    status: 'waiting', request: 2, request_status: 'needs_you', request_project: 'alpha', sent_back: 1,
    reviews: [{ by: 'pm-alpha', decision: 'send_back', comment: 'Add the price.', at: 0 }],
    notes: [{ status: 'waiting', note: 'Need the price from /opt/x/price.md', at: 0 }]
  })
  const requests = [row(1), row(2), row(3, { project: 'beta' })]
  const { called, inbox, projects } = load({ requests })
  const draw = shown => projects({ projects: [project()], files: [], tasks: [shown] })
  rowsOf(draw(waits))[0].props.onClick()
  choose(draw(waits), 'board')
  cards(draw(waits))[0].props.onClick()
  const [detail] = all(draw(waits), node => node.type === 'Dialog')
  assert.match(JSON.stringify(detail), /Task 3.*Waiting for you.*About 3.*Need the price from price\.md.*Sent back by pm-alpha.*Add the price\./)
  assert.doesNotMatch(JSON.stringify(detail), /\/opt/)
  button(detail, 'Open the chat')[0].props.onClick()
  await settled()
  assert.deepEqual(called.at(-1), ['openSession', 's5', { profile: 'pm-alpha' }])
  assert.equal(button(draw(task(3)), 'Open the request').length, 0)

  button(detail, 'Open the request')[0].props.onClick()
  assert.deepEqual(called.at(-1), ['navigate', '/ceo-inbox'])
  const lines = all(inbox(), node => node.type === 'li')
  assert.deepEqual(lines.map(line => [/Subject \d/.exec(JSON.stringify(line))[0], line.props['aria-current']]),
    [['Subject 2', true], ['Subject 1', undefined]])
  globalThis.effect() // the page is mounted: the next visit starts as usual
  globalThis.states = {}
  assert.equal(all(inbox(), node => node.type === 'li').length, 3)
})

test('an agent that has to act on a review is started once, and again after a failure', async () => {
  const wakes = [{ id: 1, agent: 'ceo', session_id: 's1', message: 'News', submission_id: 'pm-hub-news-1' }]
  let broken = true
  const { called, listeners } = load({
    rest: async () => ({ requests: [], projects: [], wakes }),
    call: (_, method) => (method === 'prompt.submit' && broken ? Promise.reject(new Error('offline')) : {})
  })
  await settled()
  broken = false
  await listeners['plugin.pm-hub.requests.changed']({})
  await settled()
  await listeners['plugin.pm-hub.requests.changed']({})
  await settled()
  const sent = called.filter(([, method]) => method === 'prompt.submit')
  assert.equal(sent.length, 2)
  assert.deepEqual(sent[1][2], { session_id: 's1', profile: 'ceo', text: 'News', submission_id: 'pm-hub-news-1' })
})

test('an employee without a chat gets its first one, and only the faster window starts it', async () => {
  const wakes = [{ agent: 'emp-a', session_id: null, first: { title: 'Ann', cwd: '/alpha' }, message: 'News', submission_id: 'n1' }]
  for (const taken of [false, true]) {
    const { called } = load({
      rest: async (path, options) => {
        if (options) called.push([path, options.body])
        if (path === '/agents/emp-a/chat' && taken) throw new Error('409')
        return { requests: [], projects: [], wakes }
      },
      call: (_, method) => (method === 'session.create' ? { stored_session_id: 's7' } : {})
    })
    await settled()
    const sent = called.filter(([name, method]) => name === 'request' && method === 'prompt.submit')
    assert.deepEqual(sent.map(([, , body]) => body), taken ? [] : [{ session_id: 's7', profile: 'emp-a', text: 'News', submission_id: 'n1' }])
    assert.deepEqual(called.filter(([name]) => name === '/agents/emp-a/chat').map(([, body]) => body.started), taken ? [false] : [false, true])
    wakes[0].submission_id = 'n2'
  }
})

test('an employee with a new mode gets the text and the tools of it, once', async () => {
  const agent = holder({ agent: 'emp-a', role: 'Worker', up_to_date: false })
  const { called, listeners } = load({
    rest: async (path, options) => {
      if (options) called.push([path, options.body])
      if (path === '/roles') return { agents: called.some(([name]) => name === '/agents/emp-a/role') ? [{ ...agent, up_to_date: true }] : [agent] }
      return { requests: [], projects: [], new_modes: ['emp-a:v2'] }
    },
    call: (_, method) => (method === 'cli.exec' ? { code: 0, output: '' } : { gateway_reloaded: true })
  })
  for (let i = 0; i < 3; i++) {
    await settled()
    await listeners['plugin.pm-hub.requests.changed']({})
  }
  await settled()
  const applied = called.filter(([name]) => name === '/agents/emp-a/role')
  assert.deepEqual(applied, [['/agents/emp-a/role', { version: 'v2' }]])
  assert.ok(called.some(([, method, body]) => method === 'cli.exec' && body.argv.includes('agent.disabled_toolsets')))
})

const ann = { agent: 'emp-a', name: 'Ann', job: 'Finds prices.', mode: 'extended', mode_name: 'Extended', approved_by: 'owner',
  open_tasks: 2, hired_at: 1, extra: 'Read the folder of the project beta' }

test('the list, the project page and the Role Hub show the employees with their mode', () => {
  const { projects, shown } = load()
  const rows = [project({ employees: [ann, { ...ann, agent: 'emp-b', name: 'Bob', mode_name: 'Worker', extra: '', hired_at: null }], max_employees: 5, max_working: 3 })]
  const draw = () => projects({ projects: rows, files: [], staff_log: [
    { id: 2, name: 'Cy', event: 'released', mode_name: '', extra: '', decided_by: 'CEO', at: 0 },
    { id: 1, name: 'Ann', event: 'hired', mode_name: 'Extended', extra: ann.extra, decided_by: 'owner', at: 0 }] })
  assert.match(JSON.stringify(rowsOf(draw())[0]), /Ann \(Extended\), Bob \(Worker\)/)
  rowsOf(draw())[0].props.onClick()
  const page = JSON.stringify(draw())
  for (const words of [/Ann.*Extended.*2 open tasks · approved by you.*Finds prices.*Extra: Read the folder of the project beta/,
    /Bob.*Worker.*Is being created/, /Cy released, decided by the CEO/, /Ann hired as Extended \(Read the folder.*decided by you/]) {
    assert.match(page, words)
  }
  globalThis.slot = 0
  globalThis.answer = { data: { agents: [], roles: [{ role: 'extended', name: 'Extended', access: 'A', employees: [{ name: 'Ann', project: 'Alpha' }] }] } }
  assert.match(JSON.stringify(all(shown.get('roles').render(), node => node.type === 'li')), /Employees: Ann \(Alpha\)/)
})

test('the owner sets the limits of a project, and only numbers that make sense are saved', async () => {
  const { called, projects } = load()
  const draw = () => projects({ projects: [project({ employees: [], max_employees: 5, max_working: 3 })], files: [] })
  rowsOf(draw())[0].props.onClick()
  const inputs = () => all(draw(), node => node.type === 'Input')
  assert.deepEqual(inputs().map(node => node.props.value), ['5', '3'])
  assert.equal(button(draw(), 'Save').length, 0)
  inputs()[1].props.onChange({ target: { value: '0' } })
  assert.equal(button(draw(), 'Save')[0].props.disabled, true)
  inputs()[1].props.onChange({ target: { value: '2' } })
  await button(draw(), 'Save')[0].props.onClick()
  assert.deepEqual(called.find(([name]) => name === '/projects/alpha/limits')?.[1].body, { employees: 5, working: 2 })
})

test('the board adds no entry to the sidebar', () => {
  const { shown } = load()
  assert.equal([...shown.keys()].some(id => /board|kanban|task/.test(id)), false)
})

test('colours come from the theme', () => {
  assert.doesNotMatch(source, /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i)
})

const showArchived = page =>
  all(page, node => node.type === 'SegmentedControl' && node.props.options.some(option => option.id === 'archived'))[0].props.onChange('archived')

// What the server says about the archived project Alpha before it is deleted.
const toDelete = changes => ({
  project: 'alpha', name: 'Alpha', deletion: null,
  folder: { path: '/p/alpha', there: true, files: 12, size: 2048, links: 1 },
  record: { requests: 3, tasks: 4, grants: 1, reports: 2 },
  agents: [
    { agent: 'pm-alpha', action: 'delete', why: null, chats: 1, jobs: 2, channels: ['telegram'], working: false },
    { agent: 'helper', action: 'keep', why: 'It also works for another project.', chats: 4, jobs: 0, channels: [], working: false }
  ],
  stays: { ceo: 'ceo', projects: 1, agents: 3 },
  ...changes
})

/** The page with the window for deleting Alpha open. ``replies`` are the server's answers to the deletion, in order. */
function deleting({ preview = toDelete(), replies = [], ...more } = {}) {
  const sent = []
  const page = load({
    rest: async (path, options) => {
      if (path.includes('/deletion') || path.includes('/download')) sent.push([path, options?.body])
      if (options?.method === 'POST' && path.endsWith('/deletion')) {
        const reply = replies.shift()
        if (reply instanceof Error) throw reply
        return reply
      }
      return more.answer?.(path) ?? {}
    },
    call: more.call
  })
  let old = [project({ archived_at: 1, deletion: preview.deletion })]
  const answer = () => ({ refetch: async () => sent.push(['again']), data: { requests: [], ceo: null, setup: null, ...preview, projects: old } })
  const draw = () => {
    globalThis.answer = answer()
    globalThis.slot = 0
    return page.shown.get('projects').render()
  }
  showArchived(draw())
  button(draw(), preview.deletion ? 'Try again' : 'Delete project')[0].props.onClick()
  const type = value => all(draw(), node => node.type === 'Input')[0].props.onChange({ target: { value } })
  const last = () => all(draw(), node => node.type === 'DialogContent').flatMap(node => all(node, inner => inner.type === 'Button')).at(-1)
  return { ...page, draw, last, sent, type, gone: () => (old = []) }
}

test('only an archived project can be deleted, in the list and on its page', () => {
  const { projects } = load()
  const rows = { ...toDelete(), projects: [project(), project({ project: 'old', name: 'Old', archived_at: 1 })], files: [] }
  const draw = () => projects(rows)
  assert.equal(button(draw(), 'Delete project').length, 0)
  rowsOf(draw())[0].props.onClick()
  assert.equal(button(draw(), 'Delete project').length, 0)
  rows.projects[0].archived_at = 1
  assert.equal(button(draw(), 'Delete project')[0].props.variant, 'destructive')
  button(draw(), 'Delete project')[0].props.onClick()
  assert.equal(all(draw(), node => node.type === 'DialogTitle')[0].props.children, 'Delete Alpha')
})

test('the window says what goes and what stays before anything is deleted', () => {
  const { draw, sent } = deleting()
  const [goes, stays] = all(draw(), node => node.type === 'ul').slice(-2).map(list => JSON.stringify(list))
  assert.match(goes, /3 requests, 4 tasks, 1 grant, 2 reports/)
  assert.match(goes, /\/p\/alpha, with 12 files \(2 KB\) and 1 link\. What a link points to stays/)
  assert.match(goes, /Agent pm-alpha, with 1 chat and 2 scheduled jobs.*cut off: telegram.*not working right now/)
  assert.doesNotMatch(goes, /helper/)
  assert.match(stays, /The CEO \(ceo\).*1 other project.*3 other agents.*Agent helper: It also works for another project/)
  assert.match(JSON.stringify(draw()), /no trash and no undo/)
  assert.deepEqual(sent, [])
})

test('the button needs the exact name, and Enter never deletes', () => {
  const { draw, last, sent, type } = deleting()
  assert.equal(last().props.children, 'Delete project and 1 agent')
  for (const wrong of ['', 'alpha', 'Alpha ', 'Alph']) {
    type(wrong)
    assert.equal(last().props.disabled, true, wrong)
  }
  type('Alpha')
  assert.equal(last().props.disabled, false)
  let stopped = false
  last().props.onKeyDown({ key: 'Enter', preventDefault: () => (stopped = true) })
  assert.ok(stopped)
  // No form and no confirm dialog that Enter could send, and nothing that takes the focus to the button.
  assert.equal(all(draw(), node => ['form', 'ConfirmDialog'].includes(node.type)).length, 0)
  assert.equal(last().props.autoFocus, undefined)
  assert.deepEqual(sent, [])
})

test('the page does what only a page can do, one step after the other, and then says what was deleted', async () => {
  const stop = { goals: [{ agent: 'pm-alpha', session_id: 's5', goal: 'pause' }], jobs: [{ agent: 'pm-alpha', id: 'j1' }] }
  const { called, draw, gone, last, sent, type } = deleting({
    replies: [{ todo: { stop } }, { todo: { agent: 'pm-alpha' } }, { finished: { name: 'Alpha', files: 12, agents: 1 } }]
  })
  type('Alpha')
  last().props.onClick()
  assert.equal(last().props.children, 'Deleting…')
  assert.equal(last().props.disabled, true)
  all(draw(), node => node.type === 'Dialog')[0].props.onOpenChange(false) // it stays open meanwhile
  assert.equal(all(draw(), node => node.type === 'Dialog').length, 1)
  await settled()
  const body = { name: 'Alpha', agents: ['pm-alpha'] }
  assert.deepEqual(sent.map(([, given]) => given), [body, { ...body, did: 'stop' }, { ...body, did: 'agent:pm-alpha' }])
  const made = called.filter(([name, what]) => name === 'deleteProfile' || ['command.dispatch', 'cron.manage'].includes(what))
  assert.deepEqual(made, [
    ['request', 'command.dispatch', { session_id: 's5', profile: 'pm-alpha', name: 'goal', arg: 'pause' }],
    ['request', 'cron.manage', { action: 'pause', name: 'j1', profile: 'pm-alpha' }],
    ['deleteProfile', 'pm-alpha']
  ])
  gone()
  assert.match(JSON.stringify(draw()), /Alpha is deleted, with 12 files and 1 agent\./)
  assert.equal(last().props.children, 'Close')
  last().props.onClick()
  assert.equal(all(draw(), node => node.type === 'Dialog').length, 0)
})

test('what Hermes refuses goes to the server, and nothing claims success', async () => {
  const failed = { step: 'agents', error: 'busy', done: ['check'], removed: [] }
  const { draw, last, sent, type } = deleting({
    replies: [{ todo: { agent: 'pm-alpha' } }, { failed }],
    call: name => (name === 'deleteProfile' ? Promise.reject(new Error('busy')) : undefined)
  })
  type('Alpha')
  last().props.onClick()
  await settled()
  assert.deepEqual(sent.at(-2)[1], { name: 'Alpha', agents: ['pm-alpha'], did: 'agent:pm-alpha', error: 'busy' })
  assert.deepEqual(sent.at(-1), ['again'])
  assert.doesNotMatch(JSON.stringify(draw()), /Alpha is deleted/)
})

test('an incomplete deletion shows where it stopped and can be tried again', async () => {
  const deletion = { step: 'folder', error: 'disk error', done: ['check', 'agents'], removed: ['pm-alpha'] }
  const { draw, last, sent, type } = deleting({ preview: toDelete({ deletion, agents: [] }), replies: [new Error('offline')] })
  const shown = JSON.stringify(draw())
  assert.match(shown, /Deletion incomplete.*This step failed: Delete the project folder\. disk error.*Agents deleted.*Agent pm-alpha deleted/)
  assert.equal(last().props.children, 'Try again: Delete project and 0 agents')
  type('Alpha')
  last().props.onClick()
  await settled()
  assert.equal(sent.length, 2)
  assert.match(JSON.stringify(draw()), /offline/)
  // On the page of the project: marked, and it cannot be opened again.
  const { projects } = load()
  const page = () => projects({ projects: [project({ archived_at: 1, deletion })], files: [] })
  showArchived(page())
  assert.match(JSON.stringify(rowsOf(page())[0]), /Deletion incomplete/)
  rowsOf(page())[0].props.onClick()
  assert.equal(button(page(), 'Reopen').length, 0)
  assert.equal(button(page(), 'Try again').length, 1)
})

test('all files come in parts and are saved as one', async () => {
  const link = { click: () => undefined }
  const { createObjectURL, revokeObjectURL } = URL
  let saved
  globalThis.document = { createElement: () => link }
  URL.createObjectURL = blob => ((saved = blob), 'blob:1')
  URL.revokeObjectURL = () => undefined
  try {
    const { draw, sent } = deleting({
      answer: path => (path.endsWith('/download') ? { id: 'x', name: 'alpha.zip', parts: 2 } : { base64: btoa(path.at(-1)) })
    })
    button(draw(), 'Download all files')[0].props.onClick()
    assert.equal(button(draw(), 'Packing the files…')[0].props.disabled, true)
    await settled()
    assert.deepEqual(sent.map(([path]) => path), ['', '/x?part=0', '/x?part=1'].map(end => `/projects/alpha/download${end}`))
    assert.equal(await saved.text(), '01')
    assert.equal(link.download, 'alpha.zip')
  } finally {
    Object.assign(URL, { createObjectURL, revokeObjectURL })
    delete globalThis.document
  }
})
