export const Panel = () => (
  <div>
    <h1>Account settings</h1>
    <input placeholder="Search for people" />
    <button aria-label="Close panel">x</button>
    <p>{t('ok')}</p>
    <a href="/x">Learn more</a>
  </div>
);
