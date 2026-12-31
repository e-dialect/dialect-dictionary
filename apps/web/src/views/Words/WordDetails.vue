<template>
  <div>
    <a-spin v-if="loading" tip="正在加载词条…" />
    <div v-else-if="loadFailed" role="alert">
      词条加载失败，请检查网络后重试。
      <a-button @click="getWordDetails">重新加载</a-button>
    </div>
    <a-card v-else-if="word" style="padding:32px">

      <template v-slot:title>
        <h1 style="padding-left:32px; color: rgb(26,26,73); font-size:250%">
          <strong>
            {{ word.word }}
          </strong>
        </h1>
        <word-tag :tags="word.tags" style="margin-left: 30px;margin-bottom: 10px"/>
        <span style="font-size: 100%;padding-left: 30px">
          {{ word.standard_pinyin }}
        </span>
        <span v-if="word.standard_ipa" style="font-size: 100%;color: rgb(155,155,155);padding-left: 18px">
          / {{ word.standard_ipa }}/
        </span>
        <PlayWordSoundButton :url="word.source" :source-word="word.sourceWord" :pinyin="word.standard_pinyin" :ipa="word.standard_ipa" :word-id="word.id"/>
      </template>

      <template v-slot:extra>
        <a-row>
          <router-link :to="{name:'WordEdit',params:{id:word.id}}">
            <a-button icon="edit" size="small"> 编辑词条</a-button>
          </router-link>
        </a-row>
        <a-row v-if="entryUser" style="padding-top: 16px">
          {{ word.provenance ? '导入者' : '创建者' }}：
          <router-link :to="{name:'UserDetails',params:{id:String(entryUser.id)}}">
            {{ entryUser.nickname }}
          </router-link>
        </a-row>

      </template>

      <!--释义-->
      <div>
        <a-tag color="rgb(179, 7, 30,0.7)"> 释义</a-tag>
      </div>
      <a-row justify="center" type="flex">
        <a-col :span="22">
          <Definition :definition="word.definition"/>
        </a-col>
      </a-row>

      <div v-if="word.mandarin.length" style="padding-top:32px">
        <a-tag color="rgb(179, 7, 30,0.7)"> 普通话词汇</a-tag>
        <template v-for="(tag,index) in word.mandarin">
          <a-tag :key="index" color="blue">
            <a :href="`https://www.baidu.com/s?wd=${tag}`" target="_blank">{{ tag }}</a>
          </a-tag>
        </template>
      </div>

      <div v-if="word.related_words.length" style="padding-top:32px">
        <a-tag color="rgb(179, 7, 30,0.7)">相关词汇</a-tag>
        <router-link
          v-for="(tag,index) in word.related_words"
          :key="index"
          :to="{name:'WordDetails',params:{id:tag.id}}"
        >
          <a-tag color="blue">{{ tag.word }}</a-tag>
        </router-link>
      </div>

      <section v-if="word.provenance" style="padding-top:32px">
        <h2>资料出处</h2>
        <p>资料包：{{ word.provenance.package_id }} · {{ word.provenance.external_id }}</p>
        <p v-if="word.provenance.source">资料来源：{{ word.provenance.source }}</p>
        <p v-if="word.provenance.license">使用许可：{{ word.provenance.license }}</p>
      </section>
      <div v-if="showAnnotation" style="padding-top:32px">
        <a-tag color="rgb(179, 7, 30,0.7)"> 附注</a-tag>
        <a-row justify="center" type="flex">
          <a-col :span="22">
            <MarkdownViewer :text="word.annotation"/>
          </a-col>
        </a-row>
      </div>

      <!--发音列表-->
      <div style="padding-top:32px">
        <a-tag color="rgb(179, 7, 30,0.7)"> 发音</a-tag>
        <a-button
          size="small"
          type="dashed"
          @click="openRecordingModal"
        >
          我要贡献
        </a-button>
        <recording
          :form="form"
          :onCancel="()=>{this.visible=false}"
          :visible="visible"
        />
      </div>
      <a-row justify="center" type="flex">
        <a-col :span="22">
          <div v-if="recordingsFailed" role="alert">
            录音列表加载失败。
            <a-button @click="loadRecordings()">重新加载录音</a-button>
          </div>
          <a-table v-else :loading="recordingsLoading"
            :columns="columns.filter(column => $featureEnabled('geography') || !['county', 'town'].includes(column.key))"
            :data-source="pronunciation"
            :pagination="{ simple: true, current: recordingsPage, pageSize: recordingsPageSize, total: recordingsTotal }"
            @change="loadRecordings($event.current)"
          >
            <span slot="contributor" slot-scope="text, record">
              <router-link :to="{name:'UserDetails',params:{id:record.contributor.id.toString()}}">
                <a-avatar :src="record.contributor.avatar"/>
                {{ record.contributor.nickname }}
              </router-link>
            </span>
            <span slot="customTitle"> Name</span>
            <span slot="action" slot-scope="text, record">
              <audio v-if="record.audioSource" :src="record.audioSource" controls preload="none"/>
              <span v-else>暂无录音</span>
            </span>
          </a-table>
        </a-col>
      </a-row>

      <!--相关文章-->
      <div v-if="word.related_articles.length" style="padding-top:32px">
        <a-tag color="rgb(179, 7, 30,0.7)"> 相关文章</a-tag>
        <a-row justify="center" type="flex">
          <a-col :span="22">
            <ArticleList
              :list-data="word.related_articles.map(item=>{return item.id})"
              :page-size="3"
            />
          </a-col>
        </a-row>
      </div>
      <p style="margin-top: 40px">
        <a-icon type="eye"></a-icon>
        访问量:{{ word.views }}
      </p>
    </a-card>
  </div>
</template>

<script>
import axios from 'axios'
import ArticleList from '../../components/Articles/ArticleList'
import Recording from '../../components/Pronunciation/Recording'
import DefinitionShow from '../../components/Word/DefinitionShow'
import PlayWordSoundButton from '../../components/Tools/PlayWordSoundButton'
import MarkdownViewer from '../../components/Articles/MarkdownViewer'
import { getWordDetails } from '@/services/words'
import WordTag from '@/components/Word/WordTag.vue'

export default {
  name: 'WordDetails',
  props: ['id'],
  components: {
    WordTag,
    MarkdownViewer,
    PlayWordSoundButton,
    Definition: DefinitionShow,
    Recording,
    ArticleList
  },
  data () {
    return {
      loading: true,
      loadFailed: false,
      recordingsPage: 1,
      recordingsPageSize: 10,
      recordingsTotal: 0,
      recordingsVersion: 0,
      recordingsLoading: false,
      recordingsFailed: false,
      requestVersion: 0,
      visible: false,
      form: {
        item: '',
        definition: '',
        pinyin: '',
        ipa: '',
        county: '',
        town: ''
      },
      word: null,
      columns: [
        {
          title: '贡献者',
          key: 'contributor',
          scopedSlots: { customRender: 'contributor' },
          align: 'center'
        },
        {
          title: '拼音',
          dataIndex: 'pronunciation.pinyin',
          key: 'pinyin',
          align: 'center'
        },
        {
          title: '国际音标',
          dataIndex: 'pronunciation.ipa',
          key: 'ipa',
          align: 'center'
        },
        {
          title: '县区',
          dataIndex: 'pronunciation.county',
          key: 'county',
          align: 'center'
        },
        {
          title: '乡镇',
          dataIndex: 'pronunciation.town',
          key: 'town',
          align: 'center'
        },
        {
          title: '录音',
          key: 'action',
          scopedSlots: { customRender: 'action' },
          align: 'center'
        }
      ],
      pronunciation: []
    }
  },
  computed: {
    entryUser () {
      return this.word.provenance?.importer || this.word.contributor
    },
    showAnnotation () {
      const { annotation, provenance } = this.word
      if (!annotation || !provenance) return Boolean(annotation)
      const legacy = [
        'Resource package: ' + provenance.package_id + '; external ID: ' + provenance.external_id,
        'Source: ' + provenance.source,
        'License: ' + provenance.license
      ].join('\n')
      return annotation !== legacy
    }
  },
  watch: {
    id: { immediate: true, handler: 'getWordDetails' }
  },
  beforeDestroy () {
    this.requestVersion++
    this.recordingsVersion++
  },
  methods: {
    async getWordDetails () {
      const version = ++this.requestVersion
      this.loading = true
      this.loadFailed = false
      this.visible = false
      this.word = null
      this.recordingsVersion++
      this.recordingsPage = 1
      this.recordingsTotal = 0
      this.recordingsLoading = false
      this.recordingsFailed = false
      this.pronunciation = []
      try {
        const { word } = await getWordDetails(this.id)
        if (version !== this.requestVersion) return
        this.word = word
        this.form = {
          word: word.id,
          item: word.word,
          definition: word.definition,
          pinyin: word.standard_pinyin,
          ipa: word.standard_ipa
        }
        this.loadRecordings()
      } catch (error) {
        if (version !== this.requestVersion) return
        if ([403, 404].includes(error.status)) this.$router.replace({ name: 'NotFound' })
        else this.loadFailed = true
      } finally {
        if (version === this.requestVersion) this.loading = false
      }
    },
    audioSource (value) {
      const source = typeof value === 'string' ? value.trim() : ''
      return source === 'null' ? '' : source
    },
    async loadRecordings (page = this.recordingsPage) {
      const version = ++this.recordingsVersion
      this.recordingsPage = page
      this.pronunciation = []
      this.recordingsFailed = false
      this.recordingsLoading = true
      try {
        const res = await axios.get('/pronunciation', {
          params: { word: this.id, page, pageSize: this.recordingsPageSize }
        })
        if (version !== this.recordingsVersion) return
        this.recordingsTotal = res.data.total
        this.pronunciation = res.data.pronunciation.map(item => ({
          ...item,
          key: item.pronunciation.id,
          audioSource: this.audioSource(item.pronunciation.source)
        }))
      } catch {
        if (version === this.recordingsVersion) this.recordingsFailed = true
      } finally {
        if (version === this.recordingsVersion) this.recordingsLoading = false
      }
    },
    /**
     * 打开录音弹框
     */
    openRecordingModal () {
      if (!this.$store.getters.loginStatus) {
        this.$message.error('请先登录后再贡献录音哦~')
        return
      }
      if (this.$featureEnabled('geography')) {
        const { county, town } = this.$store.getters.user
        if (county && town) Object.assign(this.form, { county, town })
        else this.$message.info('您还未设置账号的城乡地址，请尽快设置哦~')
      }
      this.visible = true
    }
  }
}
</script>

<style scoped>

</style>
