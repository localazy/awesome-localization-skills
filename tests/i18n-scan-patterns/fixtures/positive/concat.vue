<template>
  <div>
    <p>{{ $t('hello') + ' ' + name }}</p>
    <button>Save changes</button>
    <span title="Close dialog">x</span>
    <p>
      Welcome back
    </p>
  </div>
</template>

<script>
export default {
  methods: {
    notify() { toast.success("Saved " + this.file) }
  }
}
</script>
