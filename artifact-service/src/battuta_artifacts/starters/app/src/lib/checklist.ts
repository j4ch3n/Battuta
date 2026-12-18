export type Item = { id: string; text: string; done: boolean };

/** Appends a trimmed item; blank text leaves the list unchanged. */
export function addItem(items: Item[], text: string, id: string): Item[] {
  const trimmed = text.trim();
  if (!trimmed) return items;
  return [...items, { id, text: trimmed, done: false }];
}

export function toggleItem(items: Item[], id: string): Item[] {
  return items.map((item) => (item.id === id ? { ...item, done: !item.done } : item));
}

export function removeItem(items: Item[], id: string): Item[] {
  return items.filter((item) => item.id !== id);
}

/** Prefixes the key with the app's base path so apps sharing one origin do not collide. */
export function storageKey(base: string, name: string): string {
  return `${base}${name}`;
}
