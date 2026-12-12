<script>
  import { _ } from 'svelte-i18n';
</script>
<p>{$_('a')}: {$_('b')}</p>
<p>{$_('greeting', { values: { name } })}</p>
