import { ScreenLoading } from '@src/components/ui/screen-loading';
import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { AssetEditor, downloadFile } from '@sdk';
import { withStateKey } from '@sdk/apps/page-key';
import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { AlertCircle, Check, Copy, Download, Pencil } from 'lucide-react';
import { lazy, Suspense, useState } from 'react';
import { folderOf } from '@src/components/simple-file-manager/folderViewStore';
import { CopyButton } from '@src/components/ui/copy-button';
import { FileNotFound } from '@src/components/ui/file-not-found';
import { useCopyImage } from '@src/components/ui/media-lightbox';
import { useDownloadUrl } from '@src/hooks/use-download-url';
import { useFS } from '@src/hooks/useFS';
import { notify } from '@src/notifications';
import { formatDay, formatTimeAgoShort } from '@src/utils/format-time-ago';
import { MediaPager } from './MediaPager';
import { ZoomableImage } from './ZoomableImage';

const QUIET_BUTTON =
  'inline-flex h-7 items-center gap-1.5 rounded-md border border-border px-2.5 text-xs text-foreground hover:bg-accent';

const SmartImageEditor = lazy(() =>
  import('@src/components/image-editor/SmartImageEditor').then((m) => ({ default: m.SmartImageEditor })),
);

/**
 * Render an image/video/audio file inline via the backend fs `download`
 * action URL (streams raw bytes with the right MIME + inline disposition) —
 * never through FSRef.read(), which is text-only. Accepts both path forms the
 * asset-editor grammar produces: a compute-node vpath
 * (`compute_node-@local/<rel>`) and a plain machine path.
 */
export function MediaViewer({
  path,
  kind,
}: {
  path: string;
  kind: AssetEditor.IMAGE | AssetEditor.VIDEO | AssetEditor.AUDIO;
}) {
  const { url, subPath, revision, typeId } = useDownloadUrl(path);
  const [editing, setEditing] = useState(false);
  const { copied, copyImage } = useCopyImage(url ?? '');
  const fs = useFS(typeId);
  // The version of the file found missing: a tab can outlive its file, and the file can come back.
  const version = `${path}@${revision}`;
  const [missing, setMissing] = useState<string | null>(null);
  // Failing to load is not proof: a damaged file exists, so ask before saying it is gone.
  const checkMissing = () => {
    fs?.fetch(subPath)
      .then((entry) => entry === null && setMissing(version))
      .catch((error) => console.error('[MediaViewer] Failed to check the file:', subPath, error));
  };
  // Which source settled, not a flag reset by an effect: a cached image can fire
  // onLoad before any reset effect would run.
  const sourceKey = `${url}|${revision}`;
  const [settledKey, setSettledKey] = useState<string | null>(null);
  const imageSettled = settledKey === sourceKey;
  usePrimaryContentPending(kind === AssetEditor.IMAGE && !!url && !editing && !imageSettled);

  if (!url) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
        <AlertCircle className="h-4 w-4" />
        <Trans>Cannot resolve media source: {path}</Trans>
      </div>
    );
  }
  if (missing === version) {
    return <FileNotFound path={subPath} testId="media-viewer-not-found" />;
  }
  if (editing && kind === AssetEditor.IMAGE) {
    return (
      <Suspense fallback={<ScreenLoading />}>
        <SmartImageEditor path={path} onExit={() => setEditing(false)} />
      </Suspense>
    );
  }
  const name = (subPath || path).split('/').pop() ?? '';
  const download = async () => {
    try {
      // A script's own read of a served file carries the key this window holds.
      const response = await fetch(withStateKey(url));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      downloadFile({ name, content: await response.blob() });
    } catch {
      notify.error({ title: t`Download failed`, message: t`The image could not be downloaded.` });
    }
  };
  // From the folder listing MediaPager loads (it has none for audio); absent where the OS keeps no creation time.
  const listing = kind !== AssetEditor.AUDIO ? fs?.browse(folderOf(subPath)) : null;
  const seconds = listing?.items.find((item) => item.name === name)?.created;
  const created = seconds ? new Date(seconds * 1000) : null;
  const day = formatDay(created);
  const ago = formatTimeAgoShort(created);
  return (
    <div className="flex h-full w-full flex-col bg-background">
      <div className="flex shrink-0 items-baseline justify-center gap-3 px-4 pt-2">
        <span className="truncate text-sm text-foreground" data-testid="media-viewer-name">
          {name}
        </span>
        <CopyButton
          value={subPath || path}
          testId="media-viewer-copy-path"
          title={t`Copy path: ${subPath || path}`}
          className="shrink-0 self-center rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
        />
        {day && (
          <span className="shrink-0 text-xs text-muted-foreground" data-testid="media-viewer-created">
            <Trans>
              Created {day} · {ago}
            </Trans>
          </span>
        )}
      </div>
      {kind === AssetEditor.IMAGE && (
        <div className="flex shrink-0 justify-center gap-1.5 pt-1.5">
          <button
            type="button"
            data-testid="media-viewer-edit"
            onClick={() => setEditing(true)}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-brand bg-brand px-2.5 text-xs text-brand-foreground hover:opacity-90"
          >
            <Pencil className="h-4 w-4" />
            <Trans>Edit</Trans>
          </button>
          <button
            type="button"
            data-testid="media-viewer-copy"
            onClick={() => void copyImage()}
            className={QUIET_BUTTON}
          >
            {copied ? <Check className="h-4 w-4 text-green-500" /> : <Copy className="h-4 w-4" />}
            {copied ? <Trans>Copied</Trans> : <Trans>Copy image</Trans>}
          </button>
          <button
            type="button"
            data-testid="media-viewer-download"
            onClick={() => void download()}
            className={QUIET_BUTTON}
          >
            <Download className="h-4 w-4" />
            <Trans>Download</Trans>
          </button>
        </div>
      )}
      <div className="group relative flex min-h-0 w-full flex-1 items-center justify-center overflow-auto p-4">
        {kind === AssetEditor.IMAGE && (
          <ZoomableImage
            key={sourceKey}
            src={url}
            alt={subPath}
            onLoad={() => setSettledKey(sourceKey)}
            onError={() => {
              setSettledKey(sourceKey);
              checkMissing();
            }}
            className="max-h-full max-w-full object-contain"
            data-testid="media-viewer-image"
          />
        )}
        {kind === AssetEditor.VIDEO && (
          <video
            key={revision}
            src={url}
            controls
            onError={checkMissing}
            className="max-h-full max-w-full"
            data-testid="media-viewer-video"
          />
        )}
        {kind === AssetEditor.AUDIO && (
          <audio
            key={revision}
            src={url}
            controls
            onError={checkMissing}
            className="w-full max-w-xl"
            data-testid="media-viewer-audio"
          />
        )}
        {kind !== AssetEditor.AUDIO && typeId && <MediaPager path={path} typeId={typeId} filePath={subPath} />}
      </div>
    </div>
  );
}

export default MediaViewer;
