const total = amount.toLocaleString();
const day = date.toLocaleDateString(undefined, { day: 'numeric' });
const ok = date.toLocaleDateString(userLocale, { day: 'numeric' });
const plain = new Intl.NumberFormat().format(1);
const units = ['B', 'KiB', 'MiB', 'GiB'];
const relative = new TimeAgo('pt-BR');
