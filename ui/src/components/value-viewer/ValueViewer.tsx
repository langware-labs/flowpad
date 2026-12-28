import { FSRef, readValue, VFSPath } from '@sdk';
import { useFileWatch } from '@sdk/react/hooks';
import { Trans } from '@lingui/react/macro';
import { AlertCircle, Loader2 } from 'lucide-react';
import { lazy, Suspense, useContext, useMemo, type ComponentType } from 'react';
import { ContentEpochContext } from '@src/contexts/content-epoch-context';
import { useFSRefContent } from '@src/hooks/use-fs-ref-content';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { KindValue } from './KindValue';

export { readValue };

/** What a screen for a kind is given: the value, and the way to change it in its file. */
export interface ValueScreenProps {
  value: unknown;
  change: (edit: (value: unknown) => unknown) => Promise<void>;
}

/** The kinds with a screen of the app's own, for a value a person works on. A viewer only shows one. */
export const VALUE_SCREENS: Record<string, ComponentType<ValueScreenProps>> = {
  'tags.map': lazy(() => import('@src/components/tags/map/TagMapScreen')),
};

type Shown = { kind: string; value: unknown } | { error: string };

function parsed(content: string): Shown {
  try {
    return readValue(content);
  } catch (err) {
    return { error: err instanceof Error ? err.message : String(err) };
  }
}

function Loading() {
  return (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="h-4 w-4 animate-spin" />
      <Trans>Loading…</Trans>
    </div>
  );
}

/**
 * A `.value.json` — one value of a kind (a diagnosis a helper was sent, an eval run), shown by
 * that kind's screen, or its viewer (its value viewer, via `createViewerContext`), the generic one else.
 * The file is read on mount — the view's work, never the loader's — and again when it changes: what is
 * shown stays until then, so nothing typed in a screen is lost.
 *
 * `path` is the file's compute-node vpath or its plain machine path (local).
 */
export function ValueViewer({ path }: { path: string }) {
  return <ValueFile key={path} path={path} />;
}

function ValueFile({ path }: { path: string }) {
  const fsRef = useMemo(() => {
    const vpath = VFSPath.parse(path);
    return new FSRef(vpath.typeId ? vpath.machinePath : path, vpath.typeId ?? LOCAL_COMPUTE_NODE);
  }, [path]);
  const epoch = useContext(ContentEpochContext);
  const file = useFSRefContent(fsRef, { autoSave: false, reloadKey: epoch });
  const { content, isLoading, loadError, isMissing } = file;
  useFileWatch(fsRef.watchId, fsRef.path, file.reload);

  const read = useMemo(() => parsed(content), [content]);
  const shown = loadError || isMissing || (isLoading && !content) ? null : read;
  const known = shown && 'kind' in shown ? shown : null;
  const error = loadError?.message ?? (isMissing ? `${path} is missing` : shown && 'error' in shown ? shown.error : null);

  const Screen = known && VALUE_SCREENS[known.kind];
  if (Screen) {
    return (
      <Suspense fallback={<Loading />}>
        <Screen
          value={known.value}
          change={(edit) =>
            file.change((text) => {
              const now = readValue(text);
              return `${JSON.stringify({ spec_kind: now.kind, ...(edit(now.value) as object) }, null, 2)}\n`;
            })
          }
        />
      </Suspense>
    );
  }
  return (
    <div className="h-full overflow-auto p-4" data-testid="value-viewer">
      {!shown && isLoading && <Loading />}
      {error && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <AlertCircle className="h-4 w-4" />
          <Trans>Cannot show this file: {error}</Trans>
        </div>
      )}
      {known && <KindValue key={epoch} kind={known.kind} value={known.value} />}
    </div>
  );
}
