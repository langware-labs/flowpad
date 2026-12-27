/** GETs under way, by address: whoever asks the same meanwhile waits for the one answer. */
const underWay = new Map<string, Promise<unknown>>();

export function shareRead<T>(key: string, read: () => Promise<T>): Promise<T> {
  const running = underWay.get(key);
  if (running) return running as Promise<T>;
  const mine = read().finally(() => {
    if (underWay.get(key) === mine) underWay.delete(key);
  });
  underWay.set(key, mine);
  return mine;
}

/** Something changed: an answer asked for before it may be from before it, so whoever asks from now on asks anew. */
export function readAnew(): void {
  underWay.clear();
}
