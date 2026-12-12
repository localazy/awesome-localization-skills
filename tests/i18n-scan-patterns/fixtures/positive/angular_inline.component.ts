import { Component } from '@angular/core';

@Component({
  selector: 'app-demo',
  template: `
    <h2>Messages with no custom id</h2>
    <p [title]="(entry.key | translate) + ' — Acme'">{{ entry.key | translate }}</p>
  `,
})
export class DemoComponent {}
