// Uni H5 resolves root-relative image sources against its /mobile/ app base.
export default {
  data() {
    return { logoFailed: false, failedAvatar: null };
  },
  computed: {
    logoUrl() {
      const { logo } = this.$site;
      if (this.logoFailed || !logo) return '';
      // #ifdef H5
      if (logo.startsWith('/')) return new URL(logo, window.location.origin).href;
      // #endif
      return logo;
    },
  },
  methods: {
    avatarUrl(avatar) {
      return avatar && avatar !== this.$site.logo && avatar !== this.failedAvatar
        ? avatar : this.logoUrl;
    },
    onAvatarError(avatar) {
      if (this.avatarUrl(avatar) === this.logoUrl) this.logoFailed = true;
      else this.failedAvatar = avatar;
    },
  },
};
