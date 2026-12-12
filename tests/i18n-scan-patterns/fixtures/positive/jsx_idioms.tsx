export function Cart({ items, user, loading, count, total }: any) {
  const { t } = useTranslation();
  return (
    <div>
      <p>{t('cart.total')}: ${total.toFixed(2)}</p>
      <button title={`Remove ${items.length} items`}>Clear</button>
      <p>{t('cart.shipping')} <b>{user.country}</b> {t('cart.shippingEnd')}</p>
      <p>{`${t('cart.hello')} ${user.name}`}</p>
      <p>{count} file(s) selected</p>
      <p>{items.length} {items.length === 1 ? 'item' : 'items'} in cart</p>
      <p>{loading ? 'Loading...' : 'Done'}</p>
      <a>terms</a>
      <input placeholder={'Search products'} />
      <p>{unread} new message{unread !== 1 ? 's' : ''}</p>
      <p>{'Total: ' + total}</p>
    </div>
  );
}
