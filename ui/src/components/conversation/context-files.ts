import { useEffect, useState } from 'react';
import { t } from '@lingui/core/macro';
import { type LucideIcon, Monitor, ScrollText, Terminal } from 'lucide-react';
import { DIAGNOSIS_FILE, FlowpadDiagnosis, FSRef, readValue } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { valueKindMeta } from '@src/components/value-viewer/useValueKind';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';

export interface ContextFile {
  label: string;
  description: string;
  Icon: LucideIcon;
}

const SESSION_FILE = 'session.value.json';

/** What a help request carries about what went wrong, in the order it is listed. By name, not by kind: the
 *  screen and the session are both a `flow.context`. */
const CONTEXT_FILES: [name: string, file: () => ContextFile][] = [
  [
    DIAGNOSIS_FILE,
    () => ({
      label: t`Diagnosis`,
      description: t`What the check found on this computer: status, findings, versions.`,
      Icon: iconForType(FlowpadDiagnosis.type),
    }),
  ],
  [
    SESSION_FILE,
    () => ({
      label: t`Session`,
      description: t`The session on screen and its last messages, secrets masked.`,
      Icon: Terminal,
    }),
  ],
  [
    'screen.value.json',
    () => ({ label: t`Screen`, description: t`The screen you were on when you asked.`, Icon: Monitor }),
  ],
  [
    'logs.value.json',
    () => ({
      label: t`Logs`,
      description: t`The last lines of this computer's logs, secrets masked.`,
      Icon: ScrollText,
    }),
  ],
];

type FileName = string | null | undefined;

/** One of those files in the person's words; null for any other file. */
export const contextFile = (name: FileName): ContextFile | null =>
  CONTEXT_FILES.find(([file]) => file === name)?.[1]() ?? null;

/** How a chip names a file: a context file by name, a value by its kind; null for a plain file. */
export const fileLook = (name: FileName, kind: string | null | undefined): Pick<ContextFile, 'label' | 'Icon'> | null =>
  contextFile(name) ?? (kind ? valueKindMeta(kind) : null);

const rank = (name: FileName) => {
  const at = CONTEXT_FILES.findIndex(([file]) => file === name);
  return at < 0 ? CONTEXT_FILES.length : at;
};
/** Sorts a request's files: the context files in their order, then what the person added. */
export const byContextOrder = (a: FileName, b: FileName): number => rank(a) - rank(b);

// A session file never changes under the same path: read each once, keep only the title.
const titles = new Map<string, Promise<string>>();

function sessionTitle(path: string): Promise<string> {
  let title = titles.get(path);
  if (!title) {
    title = new FSRef(path, LOCAL_COMPUTE_NODE)
      .read()
      .then((text) => (readValue(text).value as { session?: { title?: string } | null }).session?.title ?? '')
      .catch(() => {
        titles.delete(path); // it may be readable later
        return '';
      });
    titles.set(path, title);
  }
  return title;
}

/** `fileLook`, a session named by its title once its file is on this machine. */
export function useFileLook(name: FileName, kind: string | null | undefined, localPath?: string | null) {
  const [title, setTitle] = useState('');
  useEffect(() => {
    setTitle('');
    if (name !== SESSION_FILE || !localPath) return;
    let current = true;
    void sessionTitle(localPath).then((found) => current && setTitle(found));
    return () => {
      current = false;
    };
  }, [name, localPath]);
  const look = fileLook(name, kind);
  return look && title ? { ...look, label: t`Session: ${title}` } : look;
}
