export function Table({ n, a, b, rows, loading, user }: any) {
  const { t } = useTranslation();
  const cls = n === 1 ? 'single' : 'multi';
  const variant = n > 1 ? 'primary' : 'secondary';
  return (
    <div className={n === 1 ? 'one' : 'many'}>
      <ul><li>{t('a')}</li> <li>{user.name}</li> <li>{t('b')}</li></ul>
      <p>{t('label')}: {t('value')}</p>
      <table><tr><td>{t('x')}</td><td>{user.id}</td><td>{t('y')}</td></tr></table>
      <span>{a} / {b}</span>
      <p>{n}px</p>
      <p>{rows.length} {t('rows')}</p>
      <p>{loading ? <Spinner /> : t('done')}</p>
      <Trans i18nKey="terms">Read the <a href="/terms">terms</a></Trans>
      <i18n-t keypath="k"><a>terms</a></i18n-t>
      <p>{`${t('count', { n })}`}</p>
      <p>{t('greeting', { name: user.name })}</p>
    </div>
  );
}
function f(s) { return parse(s) + test(s); }
