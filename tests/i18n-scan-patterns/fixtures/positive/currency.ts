export const refund = {
  amount: (order.refundCents / 100).toFixed(2),
  currency: order.currency,
};
export const label = `$${price}`;
export const ratio = (done * 100 / total).toFixed(1);
