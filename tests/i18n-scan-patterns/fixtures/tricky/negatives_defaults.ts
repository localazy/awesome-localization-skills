const NAME_SEED = 'We love maps!';
const plan = { id: 'pro', name: 'Pro Plan' };
export function kindOf(x: string) {
  if (x === 'Not found') {
    throw new Error('Cannot find the file for this key');
  }
  console.warn('Something went wrong here', x);
  return 'my-package-name';
}
