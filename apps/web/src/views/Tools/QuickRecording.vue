<template>
  <a-card
  >
    <template slot="title">
      <h2>快速录音</h2>
      <h5>
        为批量录音加速再加速（此功能需要先行登录）
        <template v-if="$featureEnabled('geography')">
          <br>
          已经从用户资料中获取默认的县区和乡镇信息，实际情况请修改在文本框中~
        <br>
        发音人乡镇
        <AreaCascader
          :county.sync="form.county"
          :town.sync="form.town"
          style="width: 200px;margin:5px"
        />
        </template>
      </h5>
        <a-row>
          <router-link :to="{name:'RankList'}">
            <a-button icon="trophy" size="small">录音排行榜</a-button>
          </router-link>
        </a-row>
    </template>
    <recording
      :form="form"
      :onCancel="()=>{this.toRecord=-1}"
      :visible="toRecord!==-1">
    </recording>
    <a-row justify="center" type="flex">
      <a-col :span="22">
        <div v-if="loadFailed" role="alert">
          词条列表加载失败。
          <a-button @click="getCurrentPage(current)">重新加载</a-button>
        </div>
        <a-table v-else
          :locale="{ emptyText: '暂无可录制的词条' }"
          :columns="columns"
          :data-source="recordList"
          :loading="{spinning: tableLoading, delay: 500}"
          :pagination="pagination"
        >
          <span slot="index" slot-scope="record">
            <router-link :to="{name:'WordDetails',params:{id:record.word}}">
              {{ record.word }}
            </router-link>
          </span>
          <span slot="customTitle"> Name</span>
          <span slot="action" slot-scope="record">
         <a-button
           icon="audio"
           shape="circle"
           @click="toRecord=record.key"
         />
    </span>
        </a-table>
      </a-col>
    </a-row>
  </a-card>
</template>

<script>

import axios from 'axios'
import Recording from '../../components/Pronunciation/Recording.vue'
import AreaCascader from '../../components/User/AreaCascader'

export default {
  name: 'QuickRecording',
  components: {
    AreaCascader,
    Recording
  },
  data () {
    return {
      recordList: [],
      toRecord: -1,
      total: 0,
      current: 1,
      loadFailed: false,
      requestVersion: 0,
      tableLoading: true,
      form: {
        word: 0,
        item: '',
        pinyin: '',
        ipa: '',
        county: '',
        town: '',
        source: ''
      },
      columns: [
        {
          title: '词条序号',
          scopedSlots: { customRender: 'index' },
          key: 'word',
          align: 'center'
        },
        {
          title: '词条',
          dataIndex: 'item',
          key: 'item',
          align: 'center'
        },
        {
          title: '拼音',
          dataIndex: 'pinyin',
          key: 'pinyin',
          align: 'center'
        },
        {
          title: '国际音标',
          dataIndex: 'ipa',
          key: 'ipa',
          align: 'center'
        },
        {
          title: '释义',
          dataIndex: 'definition',
          key: 'definition',
          align: 'center'
        },
        {
          title: '已有录音数',
          dataIndex: 'count',
          key: 'count',
          align: 'center'
        },

        {
          title: '快速录制',
          key: 'action',
          scopedSlots: { customRender: 'action' },
          align: 'center'
        }
      ]
    }
  },
  computed: {
    pagination () {
      return {
        onChange: this.getCurrentPage,
        pageSize: 20,
        simple: true,
        total: this.total,
        current: this.current
      }
    }
  },
  async created () {
    if (this.$store.getters.loginStatus) {
      await this.$store.dispatch('userUpdate')
      this.form.county = this.$store.getters.user.county
      this.form.town = this.$store.getters.user.town
    } else {
      this.$message.warning('没有登录将无法录音！')
    }
    await this.getCurrentPage(1)
  },
  methods: {
    async getCurrentPage (page) {
      const version = ++this.requestVersion
      this.current = page
      this.tableLoading = true
      this.loadFailed = false
      try {
        const res = await axios.get('/record', {
          params: { pageSize: this.pagination.pageSize, page },
          cache: true
        })
        if (version !== this.requestVersion) return
        this.recordList = res.data.records.map((record, key) => ({ ...record, key }))
        this.total = res.data.total.item
      } catch {
        if (version === this.requestVersion) this.loadFailed = true
      } finally {
        if (version === this.requestVersion) this.tableLoading = false
      }
    }
  },
  watch: {
    toRecord (newValue, oldValue) {
      if (newValue !== -1 && this.$store.getters.loginStatus === false) {
        this.toRecord = oldValue
        this.$message.error('请在登录后继续')
        return
      }
      if (newValue === -1) {
        if (this.recorderReady && this.mediaRecorder.state !== 'inactive') {
          this.mediaRecorder.stop()
        }
      } else {
        const record = this.recordList[newValue]
        this.form.word = record.word
        this.form.definition = record.definition
        this.form.item = record.item
        this.form.pinyin = record.pinyin
        this.form.ipa = record.ipa
      }
    }
  }
}
</script>

<style scoped>

</style>
