<template>
  <form class="login-form" @submit.prevent="submit">
    <h1>Sign in to your account</h1>
    <p>Hello, {{ user.firstName }}! Welcome back.</p>
    <input type="email" placeholder="Email address" />
    <input type="password" :placeholder="$t('login.passwordPlaceholder')" />
    <button type="submit">Sign in</button>
    <button type="button" v-t="'common.cancel'"></button>
    <span>{{ $t('login.hint') }}</span>
    <span>{{ count }}</span>
    <img src="/logo.png" alt="Company logo" />
  </form>
</template>

<script>
export default {
  methods: {
    submit() {
      this.$emit('done');
      window.alert('Welcome back to the app');
    }
  },
  data: () => ({ mode: 'primary' })
};
</script>

<style scoped>
.login-form::before { content: "Not a user string"; }
</style>
