<template>
  <view
    @touchstart="start"
    @touchend="end"
  >
    <!--导航栏-->
    <cu-custom :back-home="true" />

    <view v-if="!word" class="padding">
      <text>{{ loadMessage }}</text>
      <button v-if="loadFailed" class="cu-btn margin-left-sm" @tap="toSearchPage">返回查词</button>
    </view>

    <template v-else>
    <!--标题栏：词语-->
    <view class="flex padding solid-bottom">
      <view class="flex-sub">
        <view
          class="text-bold text-sl"
          @longpress="setClipboard(word.word)"
        >
          {{ word.word }}
        </view>
      </view>
      <view class="flex-sub">
        <view class="text-grey text-df">
          访问：{{ word.views }}
        </view>
        <view class="text-grey text-df margin-top-xs">
          {{ word.provenance ? '导入者' : '贡献者' }}：
          <text
            :data-id="entryUser.id"
            class="text-blue"
            @tap="toUserPage(entryUser.id)"
          >
            {{ entryUser.nickname }}
          </text>
        </view>
      </view>
    </view>

    <!--标题栏：发音-->
    <view class="padding solid-bottom flex align-center">
      <view class="flex-twice">
        <view v-if="word.standard_pinyin">
          <text
            class="text-bold text-xl"
            space="ensp"
            @longpress="setClipboard(word.standard_pinyin)"
          >
            {{ word.standard_pinyin }}
          </text>
        </view>
        <view v-if="word.standard_ipa">
          <text
            class="text-grey text-xl"
            space="ensp"
            @longpress="setClipboard(word.standard_ipa)"
          >
            /{{ word.standard_ipa }}/
          </text>
        </view>
        <WordPronunciationButton
          :source="word.source"
          :source-word="word.sourceWord"
          @recording-count="setPublicCount"
          :ipa="word.standard_ipa"
          :pinyin="word.standard_pinyin"
          :word-id="id"
        />
      </view>
      <view class="flex-sub">
        <button
          class="cu-btn round bg-gradual-blue shadow"
          @tap="toUploadPronunciationPage(id)"
        >
          我来发音
        </button>
        <button
          v-if="recordingCount > 0"
          class="cu-btn round bg-gradual-blue shadow margin-top-xs"
          @tap="toWordPronunciations(word.id)"
        >
          查看语音
        </button>
      </view>
    </view>

    <!--词语内容-->
    <scroll-view
      :scroll-y="true"
      style="min-height: 95vh; width: auto"
      class="margin"
    >
      <!--释义-->
      <view>
        <view class="text-bold text-xl">
          释义
        </view>
        <view
          v-for="(item, index) in word.definitions"
          :key="index"
          class="margin-top-sm margin-left-sm"
          style="overflow-wrap: anywhere"
        >
          <text
            class="text-xl"
            @longpress="setClipboard(item.content)"
          >
            {{ item.content }}
          </text>
          <view
            v-for="(jtem, index1) in item.example"
            :key="index1"
            class="padding-sm"
            @longpress="copyExample(jtem)"
          >
            <uni-tag
              style="width: 8vw"
              :text="jtem.type"
              :type="jtem.type==='例'?'error':'warning'"
              :inverted="true"
              size="small"
              @click="copyExample(jtem)"
            />
            <text class="margin-left-sm">
              {{ jtem.content }}
            </text>
            <text class="text-grey">
              {{ jtem.explain }}
            </text>
          </view>
        </view>

        <!--相关词汇-->
        <view
          v-if="word.related_words.length !== 0"
          class="margin-top-xl"
        >
          <view class="text-bold text-xl">
            相关词汇
          </view>
          <view class="margin-top-sm margin-lr-sm">
            <text
              v-for="(item, index) in word.related_words"
              :key="index"
              class="text-blue"
              @tap="toWordPage(item.id)"
            >
              {{ item.word + " " }}
            </text>
          </view>
        </view>
      </view>

      <!--普通话词汇-->
      <view
        v-if="word.mandarin.length !== 0"
        class="margin-top-xl"
      >
        <view class="text-bold text-xl">
          普通话词汇
        </view>
        <view class="margin-top-sm margin-left-sm ">
          <text
            v-for="(item, index) in word.mandarin"
            :key="index"
          >
            {{ item + " " }}
          </text>
        </view>
      </view>

      <view v-if="word.provenance" class="margin-top-xl">
        <view class="text-bold text-xl">资料出处</view>
        <view class="margin-top-sm">资料包：{{ word.provenance.package_id }} · {{ word.provenance.external_id }}</view>
        <view v-if="word.provenance.source" class="margin-top-xs">资料来源：{{ word.provenance.source }}</view>
        <view v-if="word.provenance.license" class="margin-top-xs">使用许可：{{ word.provenance.license }}</view>
      </view>

      <!--附注-->
      <view
        v-if="showAnnotation"
        class="margin-top-xl"
      >
        <view class="text-bold text-xl">
          附注
        </view>
        <view class="margin-top-sm margin-lr-sm">
          <MarkdownViewer
            style="max-width: 90%"
            :markdown="word.annotation"
          />
        </view>
      </view>

      <!--相关文章-->
      <view
        v-if="word.related_articles.length"
        class="margin-top-xl"
      >
        <view class="text-bold text-xl">
          相关文章
        </view>
        <view class="margin-top-sm margin-left-sm  cu-list">
          <view
            v-for="(item, index) in word.related_articles"
            :key="index"
            class="cu-item text-blue margin"
            @tap="toArticlePage(item.id)"
          >
            {{ item.title }}
          </view>
        </view>
      </view>

      <!--词条贡献入口-->
      <view class="text-gray text-sm margin-top-xl margin-bottom-lg">
        <view class="margin-bottom-sm">内容有误或想补充？提交申请，由管理员审核更新。</view>
        <button class="cu-btn bg-blue margin-right-sm" @tap="toWordEditPage(id)">纠错申请</button>
        <button class="cu-btn line-blue" @tap="toWordEditPage(0)">贡献新词</button>
        <view v-if="hasFeedbackChannel" class="margin-top-sm">
          也可以
          <text class="text-blue cuIcon-link" @tap="toTuxiaochaoPage()">反馈</text>
          给管理员。
        </view>
      </view>
    </scroll-view>
    </template>
  </view>
</template>

<script>
import { getWordDetails } from '@/services/word';
import { playAudio, validSource } from '@/utils/audio';
import { getPronunciationsWithTotal } from '@/services/pronunciation';
import { toUploadPronunciationPage, toWordPage, toWordPronunciations } from '@/routers/word';
import { toUserPage } from '@/routers/user';
import { defaultMessage } from '@/services/shareMessages';
import { toSearchPage, toTuxiaochaoPage, hasFeedbackChannel } from '@/routers';
import { toArticlePage } from '@/routers/article';
import { setClipboard } from '@/utils/clipboard';
import MarkdownViewer from '@/components/MarkdownViewer.vue';
import WordPronunciationButton from '@/components/WordPronunciationButton.vue';

export default {
  components: { MarkdownViewer, WordPronunciationButton },
  data() {
    return {
      id: 0,
      word: null,
      loadMessage: '正在加载词条…',
      loadFailed: false,
      startData: { clientX: 0, clientY: 0 },
      recordingCount: 0,
      usePreviewCount: false,
    };
  },

  computed: {
    hasFeedbackChannel,
    showAnnotation() {
      const { annotation, provenance } = this.word;
      if (!annotation || !provenance) return Boolean(annotation);
      // Older imports also recorded this exact attribution in their annotation.
      const legacy = [
        'Resource package: ' + provenance.package_id + '; external ID: ' + provenance.external_id,
        'Source: ' + provenance.source,
        'License: ' + provenance.license,
      ].join('\n');
      return annotation !== legacy;
    },
    entryUser() {
      return this.word.provenance?.importer || this.word.contributor;
    },
  },

  /**
   * 右上角分享事件
   */
  onShareAppMessage() {
    if (!this.word) return { title: this.$site.name, path: '/pages/index' };
    let title = `${this.word.word}：`;
    this.word.definitions.forEach((item) => {
      title += `${item.content}；`;
    });
    return {
      title,
      path: `/pages/words/details?id=${this.id}`,
      ...defaultMessage(),
    };
  },

  /**
   * 生命周期函数--监听页面加载
   * @param options
   */
  async onLoad(options) {
    uni.pageScrollTo({
      scrollTop: 0,
      duration: 0,
    });
    this.id = options.id;
    try {
      if (!/^[1-9]\d*$/.test(this.id)) {
        this.loadMessage = '词条链接无效';
        this.loadFailed = true;
        return;
      }
      this.word = await getWordDetails(this.id, { background: true });
    } catch (error) {
      this.loadMessage = [403, 404].includes(error?.statusCode)
        ? '词条不存在或暂不可访问' : '词条加载失败，请稍后再试';
      this.loadFailed = true;
      return;
    }
    // Anonymous readers without a direct URL already get the count from the
    // preview. Keep the gallery's own permissions for signed-in users.
    this.usePreviewCount = !validSource(this.word.source) && !uni.getStorageSync('token');
    if (this.usePreviewCount) return;
    try {
      const result = await getPronunciationsWithTotal({ word: this.id, page: 1, pageSize: 1 });
      this.recordingCount = result.total;
    } catch {
      // The recording service displays its own error. Keep the readable word.
    }
  },
  methods: {
    setPublicCount(total) {
      if (this.usePreviewCount) this.recordingCount = total;
    },
    toSearchPage,
    toUploadPronunciationPage,
    playAudio,
    toUserPage,
    toWordPage,
    toWordPronunciations,
    setClipboard,
    toArticlePage,
    toTuxiaochaoPage,
    toWordEditPage(wordId) {
      uni.navigateTo({ url: `/pages/words/edit?id=${wordId}` });
    },
    copyExample(example) {
      let str = `${example.type}：${example.content}`;
      if (example.explain) {
        str += `（${example.explain}）`;
      }
      setClipboard(str);
    },
    start(e) {
      this.startData.clientX = e.changedTouches[0].clientX;
      this.startData.clientY = e.changedTouches[0].clientY;
    },
    end(e) {
      const subX = e.changedTouches[0].clientX - this.startData.clientX;
      const subY = e.changedTouches[0].clientY - this.startData.clientY;
      if (subX > 50 && subX > Math.abs(subY) && getCurrentPages().length > 1) {
        uni.navigateBack();
      }
    },
  },
};
</script>
<style>
page {
  background-color: #ffffff;
}
</style>
