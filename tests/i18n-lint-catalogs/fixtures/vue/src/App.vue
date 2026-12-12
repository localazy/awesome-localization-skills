<template>
  <p>{{ $t('alerts.approved', 1) }}</p>
</template>
<script setup>
const errorPath = options.path ?? 'billing.limit';
const a = t('alerts.' + kind);
</script>
