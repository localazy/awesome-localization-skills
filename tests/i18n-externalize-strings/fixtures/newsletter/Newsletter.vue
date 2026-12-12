<script setup lang="ts">
import { ref } from 'vue';
const props = defineProps<{ unread: number; user: { firstName: string } }>();
const email = ref('');
const error = ref('');
function submit() {
  if (!email.value.includes('@')) {
    error.value = 'Please enter a valid email address';
    return;
  }
}
</script>

<template>
  <section aria-label="Newsletter signup">
    <h2>Stay in the loop</h2>
    <p>Hello, {{ props.user.firstName }}! You have {{ props.unread }} unread {{ props.unread === 1 ? 'message' : 'messages' }}.</p>
    <p>By subscribing you agree to our <a href="/terms">Terms of Service</a> and <a href="/privacy">Privacy Policy</a>.</p>
    <button @click="submit">Subscribe</button>
    <p>{{ 'Showing ' + props.unread + ' of 50 destinations' }}</p>
    <small>Beta</small>
  </section>
</template>
