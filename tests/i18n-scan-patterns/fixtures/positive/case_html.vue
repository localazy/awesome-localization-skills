<template>
  <form>
    <field :name="$t('alerts.description').toLowerCase()" />
    <field :name="$t('settings.trip_name')" />
    <div v-html="content" />
    <div v-html="$t('banner.text')" />
  </form>
</template>
