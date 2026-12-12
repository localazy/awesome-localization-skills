export function uploadQueue(items: string[]) { return items.map((i) => uploadFile(i)) }
export function uploadFile(name: string) { return name }
