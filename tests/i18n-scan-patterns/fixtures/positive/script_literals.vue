<template>
  <empty-state :title="title" />
</template>
<script setup lang="ts">
const selectValue = computed(() => {
  if (props.active === true) {
    return { value: 'true', label: 'Enabled' };
  }
  return { value: 'false', label: 'Disabled' };
});
const props = withDefaults(defineProps<{ title?: string }>(), {
  title: 'Plan your trip!',
  buttonLabel: 'Add new item',
});
analytics.trackEvent('Saved Trip', {
  category: 'Trips',
  label: 'Saved Trip',
});
const naming = [{ label: '{folder}/{locale}/{name}.json', value: 'x' }];
</script>
