export function Count({ count, items }: Props) {
  const label = count === 1 ? 'item' : 'items';
  const msg = `${items.length} file${items.length !== 1 ? 's' : ''}`;
  const x = unreadCount > 1 ? "messages" : "message";
  const s = "3 file(s) deleted";
  return <p>{label}{msg}{x}{s}</p>;
}
