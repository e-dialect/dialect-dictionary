import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import vm from 'node:vm'

const root = new URL('../../', import.meta.url)
const read = path => readFile(new URL(path, root), 'utf8')
const importSource = async path => import(`data:text/javascript;base64,${Buffer.from(await read(path)).toString('base64')}`)
const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const tick = () => new Promise(resolve => setImmediate(resolve))

class FakeAudio {
  static instances = []
  constructor(src) {
    this.src = src
    this.events = {}
    this.pauses = 0
    this.destroyed = 0
    this.pending = deferred()
    FakeAudio.instances.push(this)
  }
  addEventListener(event, callback) { this.events[event] = callback }
  onPlay(callback) { this.events.playing = callback }
  onEnded(callback) { this.events.ended = callback }
  onError(callback) { this.events.error = callback }
  onStop(callback) { this.events.stop = callback }
  play() { return this.pending.promise }
  pause() { this.pauses += 1 }
  stop() { this.pauses += 1; this.events.stop?.() }
  destroy() { this.destroyed += 1 }
  removeAttribute() { this.src = '' }
  load() {}
  emit(event) { this.events[event]?.() }
}
globalThis.Audio = FakeAudio
const toasts = []
globalThis.uni = { createInnerAudioContext: () => new FakeAudio(), showToast: options => toasts.push(options.title) }
const web = await importSource('apps/web/src/utils/audio.js')
const mobile = await importSource('apps/mobile/src/utils/audio.js')

for (const [platform, api] of [['web', web], ['mobile', mobile]]) {
  const play = (src, options) => platform === 'web' ? api.playAudio(src, options) : api.playAudio(src, true, options)
  test(`${platform}: repeat during loading stops and releases the player`, () => {
    api.stopAudio()
    const states = []
    const owner = {}
    const options = { owner, onState: state => states.push(state.status) }
    play('a.wav', options)
    const player = FakeAudio.instances.at(-1)
    play('a.wav', options)
    assert.equal(player.pauses, 1)
    assert.deepEqual(states, ['loading', 'idle'])
    if (platform === 'mobile') assert.equal(player.destroyed, 1)
  })
  test(`${platform}: replacement, stale events, and owner cleanup preserve the current player`, async () => {
    const first = {}, second = {}
    const states = []
    play('a.wav', { owner: first })
    const old = FakeAudio.instances.at(-1)
    play('b.wav', { owner: second, onState: state => states.push(state.status) })
    const current = FakeAudio.instances.at(-1)
    old.emit('ended'); old.emit('error')
    if (platform === 'web') old.pending.reject(new Error('old request aborted'))
    await tick()
    api.stopAudio(first)
    assert.equal(current.pauses, 0)
    current.emit('playing')
    current.emit('ended')
    assert.deepEqual(states, ['loading', 'playing', 'idle'])
    assert.equal(current.pauses, 1)
    api.stopAudio(second)
    assert.equal(current.pauses, 1)
  })
  test(`${platform}: playback error is visible and retry creates a working player`, async () => {
    const states = []
    let errors = 0
    const owner = {}
    const options = { owner, onState: state => states.push(state.status), onError: () => { errors++ } }
    play('missing.wav', options)
    const failed = FakeAudio.instances.at(-1)
    if (platform === 'web') failed.pending.reject(new Error('network error'))
    else failed.emit('error')
    await tick()
    assert.deepEqual(states, ['loading', 'error'])
    if (platform === 'web') assert.equal(errors, 1)
    else assert.match(toasts.at(-1), /失败.*重试/)
    play('missing.wav', options)
    const retried = FakeAudio.instances.at(-1)
    assert.notEqual(retried, failed)
    retried.emit('playing')
    assert.equal(states.at(-1), 'playing')
    api.stopAudio(owner)
  })
}

async function component(path, imports, props = {}) {
  const source = (await read(path)).match(/<script>([\s\S]*?)<\/script>/)[1]
    .replace(/^import .*$/gm, '').replace('export default', 'globalThis.options =')
  const context = { ...imports, uni: globalThis.uni }
  vm.runInNewContext(source, context)
  const options = context.options
  const instance = { ...options.data(), $emit() {}, ...props, $message: { info() {}, error() {} } }
  for (const [key, method] of Object.entries(options.methods)) instance[key] = method.bind(instance)
  for (const [key, getter] of Object.entries(options.computed)) Object.defineProperty(instance, key, { get: getter.bind(instance) })
  return { instance, options }
}
const mobileImports = () => ({
  featureEnabled: () => true, ...mobile,
  getPronunciationsWithTotal: async () => ({ pronunciation: [] }),
  combinePronunciationByIpa: async () => '',
  combinePronunciationByPinyin: async () => '',
})
const mobilePath = 'apps/mobile/src/components/WordPronunciationButton.vue'
const mobileProps = { source: '', wordId: 1, pinyin: 'a', ipa: 'a' }

test('mobile: public recordings take priority and lookup failures stay retryable', async () => {
  let calls = 0
  const { instance } = await component(mobilePath, {
    ...mobileImports(),
    getPronunciationsWithTotal: async filter => {
      calls++
      if (calls === 1) throw Error('offline')
      assert.equal(filter.visibility, 'true')
      assert.equal(filter.preview, 1)
      assert.equal(filter.pageSize, undefined)
      return { synthesisAvailable: true, pronunciation: [
        { pronunciation: { source: '  ' } },
        { pronunciation: { source: 'null' } },
        { pronunciation: { source: 'private.wav', visibility: false } },
        { pronunciation: { source: 'public.wav', visibility: true } },
      ] }
    },
  }, mobileProps)
  await instance.loadPronunciation()
  assert.equal(instance.buttonText, '重试查找录音')
  await instance.play()
  assert.equal(instance.buttonText, '试听录音')
  await instance.play()
  const player = FakeAudio.instances.at(-1)
  assert.equal(player.src, 'public.wav')
  player.emit('playing')
  assert.match(instance.buttonText, /录音.*停止/)
  player.emit('error')
  assert.match(instance.buttonText, /录音.*重试/)
  assert.equal(calls, 2)
})

test('mobile: search uses the batch recording without extra requests and directs misses to details', async () => {
  let calls = 0
  const { instance } = await component(mobilePath, {
    ...mobileImports(), getPronunciationsWithTotal: async () => { calls++ },
  }, { source: 'list.wav' })
  await instance.loadPronunciation()
  assert.equal(instance.buttonText, '试听录音')
  assert.equal(calls, 0)
  const list = await read('apps/mobile/src/components/WordFullList.vue')
  assert.match(list, /查看发音详情/)
  assert.doesNotMatch(list, /:word-id=/)
})

test('mobile: synthesis requires both site and backend permission and keeps a source label', async () => {
  for (const [enabled, available] of [[false, true], [true, false], [true, true], [true, undefined]]) {
    const modals = []
    globalThis.uni.showModal = options => modals.push(options)
    let calls = 0
    const { instance } = await component(mobilePath, {
      ...mobileImports(), featureEnabled: () => enabled,
      getPronunciationsWithTotal: async () => ({ pronunciation: [], synthesisAvailable: available }),
      combinePronunciationByIpa: async () => { calls++; return 'combined.wav' },
    }, mobileProps)
    await instance.loadPronunciation()
    await instance.play()
    if (!enabled || available === false) {
      assert.equal(instance.buttonText, '暂无录音')
      assert.equal(instance.isDisabled, true)
      assert.equal(modals.length, 0)
      assert.equal(calls, 0)
      continue
    }
    assert.equal(instance.buttonText, '合成参考')
    assert.equal(calls, 0)
    await modals[0].success({ confirm: true }); modals[0].complete()
    const player = FakeAudio.instances.at(-1)
    assert.equal(player.src, 'combined.wav')
    assert.match(instance.buttonText, /合成参考.*加载/)
    player.emit('playing')
    assert.match(instance.buttonText, /合成参考.*停止/)
    player.emit('error')
    assert.match(instance.buttonText, /合成参考.*重试/)
  }
})

test('mobile: cancelling synthesis keeps its button available and can reopen the confirmation', async () => {
  const modals = []
  globalThis.uni.showModal = options => modals.push(options)
  const { instance } = await component(mobilePath, mobileImports(), mobileProps)
  await instance.loadPronunciation()
  await instance.play()
  await modals[0].success({ confirm: false }); modals[0].complete()
  assert.equal(instance.buttonText, '合成参考')
  assert.equal(instance.isDisabled, false)
  await instance.play()
  assert.equal(modals.length, 2)
})

test('mobile: changed word ignores old recording lookup and unmount stops only its own player', async () => {
  const old = deferred()
  const { instance, options } = await component(mobilePath, { ...mobileImports(), getPronunciationsWithTotal: () => old.promise }, mobileProps)
  const loading = instance.loadPronunciation()
  instance.wordId = 2; instance.source = 'current.wav'
  await instance.loadPronunciation()
  old.resolve({ pronunciation: [{ pronunciation: { source: 'old.wav' } }] }); await loading
  assert.equal(instance.recordingSource, 'current.wav')
  assert.equal(instance.firstPronunciation, null)
  await instance.play()
  const player = FakeAudio.instances.at(-1)
  assert.equal(instance.isDisabled, false, 'loading playback remains stoppable')
  options.beforeUnmount.call(instance)
  assert.equal(player.destroyed, 1)
})

test('mobile: synthesis cannot start playback after word change, page hiding, or unmount', async () => {
  for (const transition of ['word', 'hide', 'unmount']) {
    const pending = deferred()
    const { instance, options } = await component(mobilePath, { ...mobileImports(), combinePronunciationByIpa: () => pending.promise }, mobileProps)
    const count = FakeAudio.instances.length
    const loading = instance.playUrl()
    if (transition === 'word') { instance.source = 'new.wav'; await instance.loadPronunciation() }
    if (transition === 'hide') mobile.stopAudio()
    if (transition === 'unmount') options.beforeUnmount.call(instance)
    pending.resolve('stale.wav'); await loading
    assert.equal(FakeAudio.instances.length, count, transition)
  }
})

test('web: changed word ignores stale fallback; failed lookup can be retried', async () => {
  const first = deferred()
  let calls = 0
  const { instance, options } = await component('apps/web/src/components/Tools/PlayWordSoundButton.vue', {
    ...web, featureEnabled: () => false,
    axios: { get: () => { calls++; return first.promise } },
  }, { wordId: 1, url: '', ipa: '', pinyin: '' })
  const loading = instance.loadPronunciations()
  await tick()
  instance.wordId = 2; instance.url = 'current.wav'
  await instance.loadPronunciations()
  first.resolve({ data: { pronunciation: [{ pronunciation: { source: 'old.wav' } }] } })
  await loading
  assert.equal(instance.recordingSource, 'current.wav')
  assert.equal(instance.recording, null)
  instance.playSound('current.wav', 'IPA')
  const player = FakeAudio.instances.at(-1)
  assert.equal(instance.buttonText('current.wav', '试听录音'), '试听录音加载中 · 停止')
  options.beforeDestroy.call(instance)
  assert.equal(player.pauses, 1)
  assert.equal(calls, 1)

  let attempts = 0
  const retry = await component('apps/web/src/components/Tools/PlayWordSoundButton.vue', {
    ...web, featureEnabled: () => false,
    axios: { get: async () => { attempts++; if (attempts === 1) throw new Error('offline'); return { data: { pronunciation: [{ pronunciation: { source: 'ok.wav' } }] } } } },
  }, { wordId: 1, url: 'null', ipa: '', pinyin: '' })
  await retry.instance.loadPronunciations()
  assert.equal(retry.instance.buttonText('', '试听'), '重试查找录音')
  await retry.instance.loadPronunciations()
  assert.equal(retry.instance.recordingSource, 'ok.wav')
})

test('mobile: the latest synthesis request wins regardless of response order', async () => {
  for (const firstResponse of ['a', 'b']) {
    const a = deferred(), b = deferred()
    const aComponent = await component(mobilePath, { ...mobileImports(), combinePronunciationByIpa: () => a.promise }, mobileProps)
    const bComponent = await component(mobilePath, { ...mobileImports(), combinePronunciationByIpa: () => b.promise }, { ...mobileProps, wordId: 2 })
    const count = FakeAudio.instances.length
    const aPending = aComponent.instance.playUrl()
    const bPending = bComponent.instance.playUrl()
    if (firstResponse === 'a') {
      a.resolve('a.wav'); await aPending
      b.resolve('b.wav'); await bPending
    } else {
      b.resolve('b.wav'); await bPending
      a.resolve('a.wav'); await aPending
    }
    assert.equal(FakeAudio.instances.length, count + 1)
    assert.equal(FakeAudio.instances.at(-1).src, 'b.wav')
    mobile.stopAudio()
  }
})

test('mobile: pending synthesis can be cancelled without silencing another preview', async () => {
  const pending = deferred()
  const { instance } = await component(mobilePath, { ...mobileImports(), combinePronunciationByIpa: () => pending.promise }, mobileProps)
  const loading = instance.playUrl()
  assert.equal(instance.isDisabled, false)
  assert.equal(instance.buttonText, '合成中 · 取消')
  mobile.playAudio('another.wav')
  const other = FakeAudio.instances.at(-1)
  const count = FakeAudio.instances.length
  await instance.play()
  assert.equal(instance.synthesizing, false)
  pending.resolve('cancelled.wav'); await loading
  assert.equal(FakeAudio.instances.length, count)
  assert.equal(other.pauses, 0)
  mobile.stopAudio()
})

test('mobile: registered page hide and unload hooks release helper-only previews', async () => {
  const mixins = []
  const app = { config: { globalProperties: {} }, mixin: value => mixins.push(value) }
  const source = (await read('apps/mobile/src/main.js'))
    .replace(/^import .*$/gm, '').replace('export function createApp', 'function createApp')
  vm.runInNewContext(`${source}\ncreateApp()`, {
    createSSRApp: () => app, siteConfig: {}, featureEnabled() {},
    installFeatureGuards() {}, stopAudio: mobile.stopAudio, Mixin: {}, share: {}, App: {},
  })
  for (const event of ['onHide', 'onUnload']) {
    mobile.playAudio(`${event}.wav`)
    const player = FakeAudio.instances.at(-1)
    const hook = mixins.find(mixin => typeof mixin[event] === 'function')
    assert.ok(hook, `${event} is registered`)
    hook[event]()
    assert.equal(player.destroyed, 1)
  }
})

const webButton = 'apps/web/src/components/Tools/PlayWordSoundButton.vue'
const webProps = { wordId: 1, url: ' null ', ipa: '', pinyin: 'ma1' }

test('web: a direct or public recording wins without any synthesis request', async () => {
  for (const direct of [true, false]) {
    let calls = 0
    const { instance } = await component(webButton, {
      ...web, featureEnabled: () => true,
      axios: { async get(path, { params }) {
        calls++
        assert.equal(path, '/pronunciation')
        assert.equal(params.visibility, 'true')
        assert.equal(params.preview, 1)
        return { data: { pronunciation: [
          { pronunciation: { source: 'hidden.wav', visibility: false } },
          { pronunciation: { source: ' public.wav ', visibility: true } }
        ] } }
      } }
    }, { ...webProps, url: direct ? 'direct.wav' : ' null ', ipa: 'ma' })
    await instance.loadPronunciations()
    assert.equal(calls, direct ? 0 : 1)
    assert.equal(instance.recordingSource, direct ? 'direct.wav' : 'public.wav')
    assert.equal(instance.variants.length, 0)
  }
})

test('web: no synthesis without both site permission and a library; old servers remain supported', async () => {
  for (const [enabled, available] of [[false, true], [true, false], [true, true], [true, undefined]]) {
    const calls = []
    const { instance } = await component(webButton, {
      ...web, featureEnabled: () => enabled,
      axios: { async get(path, { params }) {
        calls.push(path)
        if (path === '/pronunciation') return { data: { pronunciation: [], synthesisAvailable: available } }
        assert.equal(params.pinyins, 'ma1')
        return { data: { url: 'combined.wav' } }
      } }
    }, webProps)
    await instance.loadPronunciations()
    assert.deepEqual(calls, ['/pronunciation'])
    if (enabled && available !== false) {
      assert.equal(instance.variants[0].label, '合成参考')
      await instance.synthesize(instance.variants[0])
      assert.equal(FakeAudio.instances.at(-1).src, 'combined.wav')
      web.stopAudio()
    } else {
      assert.equal(instance.variants.length, 0)
      assert.equal(instance.buttonText('', '试听录音'), '暂无录音')
    }
  }
})

test('web: pending synthesis cannot interrupt a newer recording or resume after cancellation', async () => {
  for (const cancelled of [false, true]) {
    const pending = deferred()
    const { instance } = await component(webButton, {
      ...web, featureEnabled: () => true, axios: { get: () => pending.promise }
    }, { words: '句子' })
    await instance.loadPronunciations()
    const loading = instance.synthesize(instance.variants[0])
    if (cancelled) await instance.synthesize(instance.variants[0])
    else web.playAudio('other.wav')
    const count = FakeAudio.instances.length
    pending.resolve({ data: { url: 'stale.wav' } })
    await loading
    assert.equal(FakeAudio.instances.length, count)
    web.stopAudio()
  }
})

test('H5: root media URLs stay on the API path and rejected play can be retried', async () => {
  globalThis.window = { Audio: FakeAudio }
  const states = []
  const options = { owner: {}, onState: state => states.push(state.status) }
  try {
    mobile.playAudio('/api/media/voice.wav', true, options)
    const player = FakeAudio.instances.at(-1)
    assert.equal(player.src, '/api/media/voice.wav')
    assert.equal(typeof player.events.playing, 'function')
    player.pending.reject(new Error('media unavailable'))
    await tick()
    assert.deepEqual(states, ['loading', 'error'])
    mobile.playAudio('/api/media/voice.wav', true, options)
    FakeAudio.instances.at(-1).emit('playing')
    mobile.stopAudio()
    assert.deepEqual(states, ['loading', 'error', 'loading', 'playing', 'idle'])
  } finally {
    mobile.stopAudio()
    delete globalThis.window
  }
})

test('word previews: cross-word recordings stay attributed during playback', async () => {
  const { instance: phone } = await component(mobilePath, mobileImports(), {
    ...mobileProps, source: 'reference.wav', sourceWord: '合成甲'
  })
  await phone.loadPronunciation()
  assert.match(phone.buttonText, /同音参考.*合成甲/)
  await phone.play()
  FakeAudio.instances.at(-1).emit('playing')
  assert.match(phone.buttonText, /同音参考.*合成甲.*停止/)
  mobile.stopAudio()
  const { instance: desktop } = await component(webButton, {
    ...web, featureEnabled: () => true
  }, { ...webProps, url: 'reference.wav', sourceWord: '合成甲' })
  await desktop.loadPronunciations()
  assert.match(desktop.recordingLabel, /同音参考.*合成甲/)
  desktop.playSound(desktop.recordingSource)
  assert.match(desktop.buttonText(desktop.recordingSource, desktop.recordingLabel), /同音参考.*合成甲.*停止/)
  web.stopAudio()
})

test('mobile: expose public total even when first playable audio comes after a blank page', async () => {
  const totals = []
  const { instance } = await component(mobilePath, {
    ...mobileImports(),
    getPronunciationsWithTotal: async () => ({
      total: 240, pronunciation: [{ pronunciation: { source: 'late.wav' } }]
    }),
  }, { ...mobileProps, $emit: (name, total) => totals.push([name, total]) })
  await instance.loadPronunciation()
  assert.equal(instance.recordingSource, 'late.wav')
  assert.deepEqual(totals, [['recording-count', 240]])
})
