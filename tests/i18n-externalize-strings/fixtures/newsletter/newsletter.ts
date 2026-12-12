export function render(root: HTMLElement, unread: number, firstName: string) {
  root.innerHTML = `
    <section aria-label="Newsletter signup">
      <h2>Stay in the loop</h2>
      <p>Hello, ${firstName}! You have ${unread} unread ${unread === 1 ? 'message' : 'messages'}.</p>
      <button id="sub">Subscribe</button>
    </section>`;
}
