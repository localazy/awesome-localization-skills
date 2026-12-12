export function formatAmount(value: number, options?: Intl.NumberFormatOptions) {
  return new Intl.NumberFormat('de-CH', options).format(value);
}

export const formatDay = (date: Date) => {
  const formatter = new Intl.DateTimeFormat('de-CH', { dateStyle: 'medium' });
  return formatter.format(date);
};

export function formatPrice(
  value: number,
  locale: string = 'en-US',
  currency: string = 'USD',
) {
  return new Intl.NumberFormat(locale, { style: 'currency', currency }).format(value);
}
