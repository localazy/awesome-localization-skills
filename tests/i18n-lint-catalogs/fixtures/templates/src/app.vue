<template>
  <!-- plain template literals are strings, not dynamic key calls -->
  <div :class="`item-${index}`" :key="`${item.id}-${index}`" :title="`${a} and ${b}`">
    <i18n-t keypath="home.title" />
    <i18n-t :keypath="`kp.${name}`" />
    <i18n-t :keypath="dynamicPath" />
  </div>
</template>
<script setup>
const url = `${import.meta.env.BASE_URL}/x`
const label = `${count} items`
const k = `status.${state}`            // key built outside a call, namespace is real: weak evidence only
const a = t('home.title')
const b = t(`ns.${which}`)             // dynamic prefix INSIDE t(): a real dynamic site
const c = t(someKey)                   // the whole key is a variable: a real dynamic site
const d = $t(otherKey, { n: 1 })
const e = `${x}${y}`
</script>
