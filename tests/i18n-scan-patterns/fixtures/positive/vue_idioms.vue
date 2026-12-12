<template>
  <p>{{ $t('a') }} {{ user.name }}, {{ $t('b') }} {{ date }}</p>
  <input :aria-label="'Name'" />
  <p>{{ 'Error: ' + error }}</p>
  <span>{{ price.toFixed(2) }} €</span>
  <p>{{ n }} new message{{ n !== 1 ? 's' : '' }}</p>
</template>
<script>
export default {
  methods: { notify() { this.$toast.success('Saved for ' + this.user.name); } },
};
</script>
