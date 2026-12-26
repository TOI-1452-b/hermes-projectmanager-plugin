// The page half, loaded the way Hermes loads it: its imports are swapped for stand-ins.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const source = await readFile(new URL('../pm-hub/desktop/plugin.js', import.meta.url), 'utf8')

const sdk = `
export const EmptyState = 'EmptyState', Loader = 'Loader'
export const fmtDateTime = { format: date => date.toISOString() }
export const queryClient = { invalidateQueries: query => globalThis.invalidated.push(query) }
export const ROUTES_AREA = 'routes', SIDEBAR_NAV_AREA = 'sidebar.nav'
export const useQuery = options => { globalThis.query = options; return globalThis.answer }
`
const runtime = `
const node = (type, props, key) => typeof type === 'function' ? type(props) : { type, props, key }
export const jsx = node, jsxs = node
`
const url = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
const { default: plugin } = await import(
  url(source.replace("'@hermes/plugin-sdk'", `'${url(sdk)}'`).replace("'react/jsx-runtime'", `'${url(runtime)}'`))
)

function load() {
  const listeners = {}
  const areas = {}
  globalThis.invalidated = []
  plugin.register({
    rest: async path => path,
    onEvent: (type, listener) => (listeners[type] = listener),
    registerMany: items => items.forEach(item => (areas[item.area] = item))
  })
  return { areas, listeners, text: () => JSON.stringify(areas.routes.render()) }
}

test('the sidebar entry opens the page', () => {
  const { areas } = load()
  assert.equal(areas['sidebar.nav'].data.path, areas.routes.data.path)
})

test('the page lists the rows of the REST route', async () => {
  const { text } = load()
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

test('colours come from the theme', () => {
  assert.doesNotMatch(source, /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i)
})
