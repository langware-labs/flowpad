import { Trans } from '@lingui/react/macro';
import { KeepVersion } from '@sdk';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@src/components/ui/alert-dialog';
import { useVersionChoiceStore } from './version-choice';

/** Whose version of the same lines to publish. Mounted once in `main.tsx`: every way of publishing asks it here. */
export function VersionChoiceHost() {
  const asked = useVersionChoiceStore((s) => s.asked.at(0));
  if (!asked) return null;
  return (
    <AlertDialog open onOpenChange={(open) => !open && asked.answer(null)}>
      <AlertDialogContent data-testid="version-choice">
        <AlertDialogHeader>
          <AlertDialogTitle>
            <Trans>Someone else changed the same lines</Trans>
          </AlertDialogTitle>
          <AlertDialogDescription>
            <Trans>They already published theirs. Choose which to keep. Everything else you both changed stays.</Trans>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="max-h-40 overflow-auto rounded-md border bg-muted/40 p-3 text-xs" dir="ltr">
          {asked.files.map((file) => (
            <li key={file} className="break-all">
              {file}
            </li>
          ))}
        </ul>
        {asked.publishes && (
          <p className="text-sm text-muted-foreground" data-testid="version-choice-publishes">
            {asked.publishes.commits ? (
              <Trans>Your changes are then committed, pushed and published to everyone in the project.</Trans>
            ) : (
              <Trans>Your changes are then published to everyone in the project.</Trans>
            )}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel>
            <Trans>Cancel</Trans>
          </AlertDialogCancel>
          <AlertDialogAction
            className="border bg-background text-foreground hover:bg-accent"
            data-testid="version-choice-theirs"
            onClick={() => asked.answer(KeepVersion.Theirs)}
          >
            <Trans>Keep theirs</Trans>
          </AlertDialogAction>
          <AlertDialogAction data-testid="version-choice-mine" onClick={() => asked.answer(KeepVersion.Mine)}>
            <Trans>Keep mine</Trans>
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
