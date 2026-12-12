<template>
  <div :title="dynamicTitle" class="x">
    <span>{{ count }}</span>
    <p>{{ $t('a') }}</p>
    <router-link to="/a">{{ $t('nav') }}</router-link>
    <code>npm run build</code>
    <img src="a.png" alt="" />
  </div>
</template>
<style>
.btn { width: 12px; }
</style>
