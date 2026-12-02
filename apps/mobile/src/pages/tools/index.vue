<template>
  <view>
    <cu-custom
      :title="$site.shortName + '·工具'"
      :is-back="false"
    />
    <scroll-view
      scroll-y
      style="height: 100%"
    >
      <view
        class="cu-card"
        style="margin-bottom: 120upx;"
      >
        <view
          v-for="(item, index) in list.filter(tool => pageEnabled(tool.url))"
          :key="index"
          :data-url="item.url"
          class="cu-item bg-white tool-card"
          @tap="getTools"
        >
          <view class="tool-title">
            {{ item.label }}
          </view>
          <view class="tool-description">
            {{ item.description }}
          </view>
        </view>
      </view>
      <!-- #ifdef H5 -->
      <button
        v-if="$site.webUrl"
        class="cu-btn margin"
        @tap="openDesktop"
      >
        打开电脑版
      </button>
      <!-- #endif -->
      <view class="stand-view" />
    </scroll-view>
  </view>
</template>

<script>
import { pageEnabled } from '@/config/features';
import { defaultMessage } from '@/services/shareMessages';

export default {
  data() {
    return {
      list: [
        {
          label: '拼音方案',
          description: '查看本站采用的拼音和声调规则',
          url: '/tools/pinyin',
        },
        {
          label: '音序查词',
          description: '按读音查找词条',
          url: '/tools/dictionary',
        },
        {
          label: '词单学习',
          description: '浏览词单，逐词查看释义和读音',
          url: '/lists/index',
        },

        {
          label: '方言测试',
          description: '通过答题练习方言知识',
          url: '/quizzes/index',
        },
        {
          label: '条件查字',
          description: '选择声母、韵母和声调查找单字',
          url: '/tools/condition',
        },
        {
          label: '日常用语',
          description: '查阅常用表达与对照释义',
          url: '/tools/daily-expression/index',
        },
        {
          label: '贡献排行',
          description: '查看本周、本月及累计录音贡献',
          url: '/words/pronunciations/ranking',
        },
        {
          label: '亲属计算',
          description: '根据关系查询亲属称谓',
          url: '/tools/relative',
        },
      ],
    };
  },
  options: {
    addGlobalClass: true,
  },
  onShareAppMessage() {
    return {
      title: `${this.$site.shortName}·工具`,
      path: '/pages/tools/index',
      ...defaultMessage(),
    };
  },
  methods: {
    pageEnabled,
    // #ifdef H5
    openDesktop() {
      const url = new URL(this.$site.webUrl);
      url.searchParams.set('desktop', '1');
      window.location.assign(url.href);
    },
    // #endif
    getTools(e) {
      uni.navigateTo({
        url: `/pages${e.currentTarget.dataset.url}`,
      });
    },
  },
};
</script>
<style scoped>
.tool-card {
  padding: 24rpx 32rpx;
  overflow-wrap: anywhere;
}
.tool-title {
  color: #164c68;
  font-weight: 700;
  font-size: 36rpx;
  line-height: 1.45;
}
.tool-description {
  color: #41525d;
  margin-top: 8rpx;
  line-height: 1.5;
}
</style>
