<template>
  <span class="word-audio">
    <a-button
      v-if="!variants.length"
      class="preview-button"
      :disabled="!recordingSource && !lookupFailed"
      :icon="isActive(recordingSource) ? 'stop' : 'sound'"
      size="small"
      type="link"
      :aria-pressed="isActive(recordingSource)"
      @click="playSound(recordingSource)"
    >{{ buttonText(recordingSource, recordingLabel) }}</a-button>
    <a-button
      v-for="variant in variants"
      :key="variant.key"
      class="preview-button"
      :icon="pending === variant.key || isActive(sources[variant.key]) ? 'stop' : 'sound'"
      size="small"
      type="link"
      :aria-pressed="isActive(sources[variant.key])"
      @click="synthesize(variant)"
    >{{ variantText(variant) }}</a-button>
  </span>
</template>

<script>
import axios from 'axios'
import { featureEnabled } from '@/config/site'
import { audioGeneration, playAudio, stopAudio } from '@/utils/audio'

const validSource = value => typeof value === 'string' && value.trim() !== 'null' ? value.trim() : ''

export default {
  name: 'PlayWordSoundButton',
  props: {
    sourceWord: { type: String, default: '' },
    url: { type: String, default: '' },
    pinyin: { type: String, default: '' },
    ipa: { type: String, default: '' },
    words: { type: String, default: '' },
    wordId: { type: [String, Number], default: null }
  },
  data () {
    return {
      sources: {},
      pending: '',
      failed: '',
      recording: null,
      synthesisAvailable: true,
      lookupPending: false,
      lookupFailed: false,
      requestVersion: 0,
      audioState: { status: 'idle', src: '' }
    }
  },
  computed: {
    recordingLabel () {
      return this.sourceWord && validSource(this.url) ? `同音参考录音「${this.sourceWord}」` : '试听录音'
    },
    recordingSource () {
      return validSource(this.url) || validSource(this.recording?.source)
    },
    variants () {
      if (this.lookupPending || this.lookupFailed || this.recordingSource ||
          !this.synthesisAvailable || !featureEnabled('pinyin')) return []
      if (this.words) return [{ key: 'words', value: this.words, label: '整句合成参考' }]
      const variants = []
      if (this.ipa) variants.push({ key: 'ipas', value: this.ipa, label: this.pinyin ? '连读合成参考' : '合成参考' })
      if (this.pinyin) variants.push({ key: 'pinyins', value: this.pinyin, label: this.ipa ? '单字合成参考' : '合成参考' })
      return variants
    }
  },
  created () {
    this.loadPronunciations()
  },
  beforeDestroy () {
    this.requestVersion += 1
    stopAudio(this)
  },
  watch: {
    pinyin: 'loadPronunciations',
    ipa: 'loadPronunciations',
    words: 'loadPronunciations',
    wordId: 'loadPronunciations',
    url: 'loadPronunciations'
  },
  methods: {
    isActive (src) {
      return Boolean(src) && this.audioState.src === src && ['loading', 'playing'].includes(this.audioState.status)
    },
    buttonText (src, label) {
      if (this.isActive(src)) return label + (this.audioState.status === 'loading' ? '加载中 · 停止' : ' · 停止播放')
      if (src && this.audioState.src === src && this.audioState.status === 'error') return label + ' · 重试播放'
      if (src) return label
      if (this.lookupPending) return '正在查找录音…'
      if (this.lookupFailed) return '重试查找录音'
      return '暂无录音'
    },
    variantText ({ key, label }) {
      if (this.pending === key) return label + '生成中 · 取消'
      if (this.failed === key) return label + ' · 重试'
      return this.sources[key] ? this.buttonText(this.sources[key], label) : label
    },
    async loadPronunciations () {
      const version = ++this.requestVersion
      stopAudio(this)
      this.audioState = { status: 'idle', src: '' }
      this.recording = null
      this.sources = {}
      this.pending = ''
      this.failed = ''
      this.lookupFailed = false
      this.synthesisAvailable = true
      this.lookupPending = false
      if (this.recordingSource || !this.wordId) return
      this.lookupPending = true
      try {
        const { data } = await axios.get('/pronunciation', { params: { word: this.wordId, visibility: 'true', preview: 1 } })
        if (version !== this.requestVersion) return
        this.synthesisAvailable = data.synthesisAvailable !== false
        const record = data.pronunciation.find(item =>
          item.pronunciation?.visibility !== false && validSource(item.pronunciation?.source))
        this.recording = record?.pronunciation || null
      } catch {
        if (version === this.requestVersion) this.lookupFailed = true
      } finally {
        if (version === this.requestVersion) this.lookupPending = false
      }
    },
    async synthesize ({ key, value }) {
      const version = ++this.requestVersion
      const cancel = this.pending === key
      this.pending = ''
      this.failed = ''
      if (cancel) return
      if (this.sources[key]) return this.playSound(this.sources[key])
      stopAudio()
      const generation = audioGeneration()
      this.pending = key
      try {
        const { data } = await axios.get('/pronunciation/combine', { params: { [key]: value } })
        if (version !== this.requestVersion || generation !== audioGeneration()) return
        const url = validSource(data.url)
        if (!url) throw new Error('Missing audio')
        this.sources = { ...this.sources, [key]: url }
        this.playSound(url)
      } catch {
        if (version === this.requestVersion && generation === audioGeneration()) {
          this.failed = key
          this.$message.error('暂时无法合成这段语音，请稍后重试')
        }
      } finally {
        if (version === this.requestVersion) this.pending = ''
      }
    },
    playSound (url) {
      if (!url) {
        if (this.lookupFailed) this.loadPronunciations()
        return
      }
      if (!this.isActive(url) && featureEnabled('geography') && this.recording) {
        const position = [this.recording.county, this.recording.town].filter(Boolean).join(' ')
        if (position) this.$message.info(`当前播放口音来自：${position}`)
      }
      playAudio(url, {
        owner: this,
        onState: state => { this.audioState = state },
        onError: () => this.$message.error('播放失败，请点击重试播放')
      })
    }
  }
}
</script>

<style scoped>
.word-audio {
  display: inline-flex;
  flex-wrap: wrap;
  vertical-align: middle;
}
.preview-button {
  min-height: 36px;
  height: auto;
  white-space: normal;
}
</style>
