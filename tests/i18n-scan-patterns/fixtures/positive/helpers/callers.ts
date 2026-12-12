import { formatAmount, formatDay } from './format-number';

export const a = formatAmount(1);
export const b = formatAmount(2) + formatAmount(3);
export const c = formatDay(new Date());
