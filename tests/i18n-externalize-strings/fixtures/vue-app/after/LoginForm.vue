<template>
  <form class="login-form" @submit.prevent="submit">
    <h1>{{ $t('login_form.title.sign_in') }}</h1>
    <p>{{ $t('login_form.text.hello', { firstName: user.firstName }) }}</p>
    <input type="email" :placeholder="$t('login_form.placeholder.email_address')" />
    <input type="password" :placeholder="$t('login.passwordPlaceholder')" />
    <button type="submit">{{ $t('login_form.button.sign_in') }}</button>
    <button type="button" v-t="'common.cancel'"></button>
    <span>{{ $t('login.hint') }}</span>
    <span>{{ count }}</span>
    <img src="/logo.png" :alt="$t('login_form.alt.company_logo')" />
  </form>
</template>

<script>
export default {
  methods: {
    submit() {
      this.$emit('done');
      window.alert(this.$t('login_form.message.welcome_back'));
    }
  },
  data: () => ({ mode: 'primary' })
};
</script>

<style scoped>
.login-form::before { content: "Not a user string"; }
</style>
