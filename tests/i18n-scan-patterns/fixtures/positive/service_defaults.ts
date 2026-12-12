export function displayName(user?: { name?: string }) {
  if (!user) {
    return 'Unknown user';
  }
  return user.name ?? 'Unknown';
}

export const removedAccount = { id: '0', handle: '', name: '[Account removed]', url: '' };

export function tripTitle(name: string) {
  if (!name) {
    return 'Untitled';
  }
  return name;
}
