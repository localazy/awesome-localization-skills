export function Leak({ cond, value, list }: { cond: boolean; value: string; list: string[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const root = createRoot(document.getElementById('root') as HTMLElement);
  return (
    <div ref={ref}>
      {cond ? <Icon /> : null} {value}
      {list.map((i) => <li key={i}>{i}</li>)}
    </div>
  );
}
