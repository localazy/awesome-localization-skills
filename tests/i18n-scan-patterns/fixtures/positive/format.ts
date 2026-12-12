const price = "$" + amount.toFixed(2);
const pct = `${ratio.toFixed(1)}%`;
const date = (d.getMonth() + 1) + "/" + d.getDate();
const s = d.toLocaleDateString("en-US");
const nf = new Intl.NumberFormat("de-DE");
const grouped = n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
