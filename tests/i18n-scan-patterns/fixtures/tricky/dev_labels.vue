<template>
  <p>{{ $t('a.label') }}: {{ $t('a.value') }}</p>
  <p>{{ ok ? $t('a.on') : $t('a.off') }}</p>
</template>
<script setup>
tracker.trackEvent('Clicked', {
  category: 'User',
  label: 'Clicked on Partner Action',
});
const keys = { name: 'my-route', title: 'a.b' };
const url = { text: 'https://example.com/docs' };
</script>
