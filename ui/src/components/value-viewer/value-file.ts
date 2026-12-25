import { FSRef, readValue } from '@sdk';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';

type Read = ReturnType<typeof readValue>;

// A value file is written once: each path is read once.
const values = new Map<string, Promise<Read | null>>();

/** The value a file on this computer holds, and its kind; null when it cannot be read. */
export function valueAt(path: string): Promise<Read | null> {
  let value = values.get(path);
  if (!value) {
    value = new FSRef(path, LOCAL_COMPUTE_NODE)
      .read()
      .then((text) => readValue(text))
      .catch(() => null);
    values.set(path, value);
  }
  return value;
}
