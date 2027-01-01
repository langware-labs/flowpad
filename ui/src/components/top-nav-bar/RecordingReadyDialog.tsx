import { useState } from 'react';
import { FolderInput, RotateCcw, Share2, Trash2, Video } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { ActionInfo, dataManager, TypeId, VFSPath } from '@sdk';
import { CompactIconAction } from '@src/components/entity-actions/CompactIconAction';
import { Button, buttonVariants } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { ShareToConversationDialog } from '@src/components/share-to-conversation/ShareToConversationDialog';
import { useStartWorker } from '@src/components/workers/context-worker';
import { QuickWorkerButton } from '@src/components/workers/ContextWorkerToolbar';
import type { WorkerType } from '@src/components/workers/worker-types';
import { useFileShareSource } from '@src/hooks/use-file-share-source';
import { useContext } from '@src/hooks/useContext';
import { notify } from '@src/notifications/notify';
import { dockPointerForFile } from '@src/navigation/local-file-pointer';
import { formatBytes } from '@src/utils/format-bytes';
import type { UploadDir } from '@src/utils/upload-to-input-dir';
import { dismissRecording, formatElapsed, setRecordingPlace, startRecording, type Recording, type RecordingPlace } from './use-screen-recorder';

/** The toast's Open: the saved recording in its viewer (URL-first, like every toast link). */
function recordingHref(place: RecordingPlace): string {
  return dockPointerForFile(VFSPath.fromMachinePath(place.absPath, new TypeId(place.computeNodeId)).rawPath).toUrl();
}

/** The first prompt of a session about a recording — the recording's twin of `buildMessageStartPrompt`. */
function buildRecordingStartPrompt(recording: Recording): string {
  return (
    'Start from the screen recording the user just made — it is what this session is about.\n\n' +
    `File ${recording.file.name} is available here: ${recording.absPath}\n\n` +
    `It is a WebM video, ${formatElapsed(recording.durationMs)} long (mm:ss), with no sound. Watch it first: ` +
    'take still frames across its whole length (`ffmpeg`, for example) into a temporary folder and look at them in order. ' +
    'Then say in a few lines what it shows and what you need to act on it.'
  );
}

/**
 * "Recording ready": a preview, the file's name and size, and the three ways on — Forward to
 * worker (a new session that starts from the file where it sits now), Share (the standard
 * share-to-conversation dialog, with that same file; closing it ends the flow) or Save to
 * project (the backend moves it under `<project>/recordings/`, then the other two are left).
 * Close keeps the file in the temp folder.
 */
export function RecordingReadyDialog({ recording }: { recording: Recording }) {
  const { t } = useLingui();
  const { project } = useContext();
  const { start } = useStartWorker();
  const [sharing, setSharing] = useState(false);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const fileName = recording.file.name;
  // Lazy: the share source mints a shared-file artifact, so ask only once Share is clicked.
  const source = useFileShareSource(new TypeId(recording.computeNodeId), sharing ? recording.absPath : null);

  const saveToProject = async () => {
    if (!project?.id) return;
    setBusy(true);
    try {
      const action = new ActionInfo('recording-save-to-project', null, null, 'POST');
      action.bodyParameters = { name: fileName, project_id: project.id };
      const moved = await dataManager.callAction<{ name: string; project_id: string }, UploadDir>(action);
      const place: RecordingPlace = { absPath: moved.abs_path, computeNodeId: moved.compute_node_id };
      setRecordingPlace(place);
      setSaved(true);
      notify.success({
        title: t`Saved to project`,
        message: `${project.name}/recordings/${fileName}`,
        actions: [{ label: t`Open`, href: recordingHref(place) }],
      });
    } catch (error) {
      notify.error({ title: t`Could not save to the project`, message: error instanceof Error ? error.message : String(error), transient: true });
    } finally {
      setBusy(false);
    }
  };

  // Discard deletes the temp file; Record again does that, then starts a new recording.
  const discard = async (again: boolean) => {
    setBusy(true);
    try {
      const action = new ActionInfo('recording-discard', null, null, 'POST');
      action.bodyParameters = { name: fileName };
      await dataManager.callAction(action);
    } catch (error) {
      notify.error({ title: t`Could not delete the recording`, message: error instanceof Error ? error.message : String(error), transient: true });
      setBusy(false);
      return;
    }
    dismissRecording();
    if (again) void startRecording();
  };

  const forwardToWorker = async (worker: WorkerType) => {
    setBusy(true);
    // Once saved it is its project's; until then it is nowhere, and the person says where to work on it.
    // The failure card sits under this dialog and retries with the same recording, so make way for it too.
    // After any other failure the dialog stays: the recording is still here to save or share.
    const started = await start(
      saved && project ? project.typeId : null,
      { worker, fresh: true, prompt: () => buildRecordingStartPrompt(recording) },
      dismissRecording,
    );
    if (started) dismissRecording();
    else setBusy(false);
  };

  if (sharing) {
    return source && <ShareToConversationDialog open onClose={dismissRecording} source={source} projectId={project?.id ?? null} />;
  }

  return (
    <Dialog open onOpenChange={(open) => !open && dismissRecording()}>
      <DialogContent className="sm:max-w-lg" data-testid="recording-ready-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Video className="h-5 w-5 text-primary" />
            {t`Recording ready`}
          </DialogTitle>
          <DialogDescription className="sr-only">{t`Forward the recording to a worker, share it or save it to the project.`}</DialogDescription>
        </DialogHeader>
        <div className="flex min-w-0 flex-col gap-4 text-sm">
          <video
            src={recording.objectUrl}
            controls
            muted
            playsInline
            className="aspect-video w-full rounded-md border bg-muted"
            data-testid="recording-preview"
          />
          <div className="flex flex-col gap-1">
            <div className="flex min-w-0 items-center gap-1">
              <p className="truncate font-mono text-xs text-foreground" data-testid="recording-file-name">
                {fileName}
              </p>
              <CopyButton value={recording.absPath} title={t`Copy path`} testId="recording-copy-path" />
            </div>
            <p className="text-xs text-muted-foreground">
              {formatElapsed(recording.durationMs)} · {formatBytes(recording.file.size)} ·{' '}
              {saved ? t`in the project under recordings/` : t`kept in Flowpad's temp folder until you save it`}
            </p>
          </div>
        </div>
        <DialogFooter className="flex-row flex-wrap items-center gap-2 sm:justify-between sm:space-x-0">
          {!saved && (
            <div className="flex gap-1">
              <CompactIconAction icon={Trash2} label={t`Discard`} onClick={() => void discard(false)} disabled={busy} testId="recording-discard" />
              <CompactIconAction icon={RotateCcw} label={t`Record again`} onClick={() => void discard(true)} disabled={busy} testId="recording-record-again" />
            </div>
          )}
          <div className="ml-auto flex gap-2">
            <QuickWorkerButton
              onLaunch={(worker) => void forwardToWorker(worker)}
              variant="forward"
              about="recording"
              disabled={busy}
              className={buttonVariants({ variant: 'outline' })}
              testId="recording-forward-to-worker"
            />
            {!saved && (
              <Button variant="outline" onClick={() => void saveToProject()} disabled={busy || !project?.id} data-testid="recording-save-to-project">
                <FolderInput className="h-4 w-4" />
                {t`Save`}
              </Button>
            )}
            <Button onClick={() => setSharing(true)} disabled={busy} data-testid="recording-share">
              <Share2 className="h-4 w-4" />
              {t`Share`}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
