<template>
  <div>
    <p>
      {{ $t('settings.delete_trip_warning') }}
      {{ $t('settings.cannot_undo') }}
    </p>
    <div>{{ $t('share.trip_code') }} ({{ $t('share.copy_hint') }}):</div>
    <div>{{ $t('a.label') }}: {{ $t('a.value') }}</div>
    <div>{{ cond ? $t('a.on') : $t('a.off') }}</div>
    <span>{{ $t('a.one') }}</span>
    <span>{{ $t('a.two') }}</span>
  </div>
</template>
