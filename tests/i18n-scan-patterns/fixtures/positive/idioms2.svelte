<script>
  import { _ } from 'svelte-i18n';
</script>
<p>{$_('a')} {name} {$_('b')}</p>
<p class="price">€{price.toFixed(2)}</p>
