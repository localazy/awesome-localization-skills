export const Panel = () => (
  <div className="panel">
    <h1>{t('settings.title')}</h1>
    <button aria-label={t('close')}>{t('close')}</button>
    <code>npm install</code>
    <p>
      {t('line')}
    </p>
  </div>
);
