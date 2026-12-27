import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'

const web = new URL('../../apps/web/', import.meta.url)
const Vue = createRequire(new URL('package.json', web))('vue')
const source = await readFile(new URL('src/views/Words/WordDetails.vue', web), 'utf8')
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1]
  .replace(/^import .*$/gm, '').replace('export default', 'globalThis.options =')
const flush = () => new Promise(resolve => setImmediate(resolve))
const response = (id, total = 23, source = 'sample.wav') => ({
  data: { total, pronunciation: [{ pronunciation: { id, source } }] }
})

async function mount () {
  const requests = []
  const context = {
    WordTag: {}, MarkdownViewer: {}, PlayWordSoundButton: {}, DefinitionShow: {}, Recording: {}, ArticleList: {},
    getWordDetails: async id => ({ word: { id } }),
    axios: {
      get: (url, { params }) => new Promise((resolve, reject) => {
        requests.push({ url, params: { ...params }, resolve, reject })
      })
    }
  }
  vm.runInNewContext(script, context)
  const view = new Vue({ ...context.options, propsData: { id: '1' } })
  await flush()
  return { view, requests }
}

test('gallery: server paging, failed-page retry and empty media', async () => {
  const { view, requests } = await mount()
  assert.equal(requests[0].url, '/pronunciation')
  assert.deepEqual(requests[0].params, { word: '1', page: 1, pageSize: 10 })
  requests[0].resolve(response(1))
  await flush()
  assert.equal(view.recordingsTotal, 23)
  view.loadRecordings(2)
  assert.deepEqual(requests[1].params, { word: '1', page: 2, pageSize: 10 })
  requests[1].reject(Error('offline'))
  await flush()
  assert.equal(view.recordingsFailed, true)
  assert.equal(view.recordingsLoading, false)
  view.loadRecordings()
  assert.deepEqual(requests[2].params, requests[1].params)
  requests[2].resolve(response(11, 24, ' null '))
  await flush()
  assert.equal(view.recordingsFailed, false)
  assert.equal(view.recordingsTotal, 24)
  assert.equal(view.pronunciation[0].key, 11)
  assert.equal(view.pronunciation[0].audioSource, '')
  for (const value of [undefined, null, '   ', 'null']) assert.equal(view.audioSource(value), '')
  assert.equal(view.audioSource(' test.wav '), 'test.wav')
  assert.match(source, /<audio v-if="record.audioSource"[^>]*preload="none"/)
  assert.match(source, /v-else>暂无录音/)
  view.$destroy()
})

test('gallery: stale page and previous word do not replace the active request', async () => {
  const { view, requests } = await mount()
  requests[0].resolve(response(1))
  await flush()
  view.loadRecordings(2)
  view.loadRecordings(3)
  requests[2].resolve(response(21))
  await flush()
  requests[1].resolve(response(11, 50))
  await flush()
  assert.equal(view.recordingsPage, 3)
  assert.equal(view.recordingsTotal, 23)
  assert.equal(view.pronunciation[0].key, 21)
  view.loadRecordings(2)
  view.id = '2'
  await flush()
  assert.deepEqual(requests[4].params, { word: '2', page: 1, pageSize: 10 })
  assert.equal(view.recordingsTotal, 0)
  assert.equal(view.pronunciation.length, 0)
  requests[3].reject(Error('late error'))
  await flush()
  assert.equal(view.recordingsLoading, true)
  assert.equal(view.recordingsFailed, false)
  requests[4].resolve(response(42, 1))
  await flush()
  assert.equal(view.pronunciation[0].key, 42)
  view.$destroy()
})
