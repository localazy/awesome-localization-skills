import { Component } from '@angular/core';

@Component({
  selector: 'app-newsletter',
  template: `
    <section aria-label="Newsletter signup">
      <h2>Stay in the loop</h2>
      <p>Hello, {{ user.firstName }}! You have {{ unread }} unread {{ unread === 1 ? 'message' : 'messages' }}.</p>
      <button (click)="submit()">Subscribe</button>
      <small>Beta</small>
    </section>
  `,
})
export class NewsletterComponent {
  error = '';
  submit() {
    this.error = 'Please enter a valid email address';
    alert('Thanks for subscribing!');
  }
}
