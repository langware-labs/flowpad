import { ScreenLoading } from '@src/components/ui/screen-loading';
import { GitWorkdir, type GitFileDiff } from '@sdk';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Trans, useLingui } from '@lingui/react/macro';
import React, { lazy, Suspense, useEffect, useState } from 'react';

const DiffContent = lazy(() =>
  import('@src/components/code-editor/DiffContent').then((m) => ({ default: m.DiffContent })),
);

interface GitFileDiffModalProps {
  computeNodeId: string;
  workdir: string;
  filepath: string;
  status?: string;
  revision?: string;
  open: boolean;
  onClose: () => void;
}

export const GitFileDiffModal: React.FC<GitFileDiffModalProps> = ({
  computeNodeId,
  workdir,
  filepath,
  status = 'M',
  revision,
  open,
  onClose,
}) => {
  const { t } = useLingui();
  const [diffData, setDiffData] = useState<GitFileDiff | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !computeNodeId || !workdir || !filepath) return;
    let active = true;
    setLoading(true);
    setDiffData(null);
    setError(null);
    new GitWorkdir(workdir, computeNodeId)
      .fileDiff(filepath, status, revision)
      .then((result) => {
        if (active) setDiffData(result ?? null);
      })
      .catch(() => {
        if (active) setError(t`Failed to fetch diff`);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, computeNodeId, workdir, filepath, status, revision, t]);

  const filename = filepath.split('/').pop() ?? filepath;

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) onClose();
      }}
    >
      <DialogContent className="flex flex-col" style={{ width: '95vw', maxWidth: '95vw', height: '90vh' }}>
        <DialogHeader className="shrink-0">
          <DialogTitle className="text-sm font-medium">
            {filename}
            {revision && <span className="ms-2 font-mono text-xs text-muted-foreground">{revision.slice(0, 7)}</span>}
            <span className="ms-2 text-xs font-normal text-muted-foreground">{filepath}</span>
          </DialogTitle>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-auto">
          {loading ? (
            <div className="flex h-full items-center justify-center text-muted-foreground">
              <div className="flex flex-col items-center gap-2">
                <div className="h-6 w-6 animate-spin rounded-full border-4 border-muted-foreground border-t-transparent" />
                <span className="text-sm">
                  <Trans>Loading diff…</Trans>
                </span>
              </div>
            </div>
          ) : error ? (
            <div className="flex h-full items-center justify-center p-4 text-sm text-destructive">{error}</div>
          ) : diffData?.diff === '' ? (
            <div className="flex h-full items-center justify-center p-4 text-sm text-muted-foreground">
              <Trans>No changes to show.</Trans>
            </div>
          ) : diffData?.diff ? (
            <Suspense fallback={<ScreenLoading />}>
              <DiffContent diffString={diffData.diff} />
            </Suspense>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
};
