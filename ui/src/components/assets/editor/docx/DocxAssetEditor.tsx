import { Trans, useLingui } from '@lingui/react/macro';
import {
  OfficeAssetEditor,
  OfficeNotice,
  type OfficeAssetEditorProps,
} from '../office/OfficeAssetEditor';
import type { DocxReview } from './docx-comments';
import { DocxFileEditor } from './DocxFileEditor';

function TrackedChangesNotice({ review }: { review: DocxReview }) {
  const { t } = useLingui();
  if (!review.hasTrackedChanges) return null;
  return (
    <OfficeNotice
      title={t`Deleted text is kept in the file but not shown here. Open it in Word to accept or reject the changes.`}
      testId="docx-tracked-changes"
    >
      <Trans>Has tracked changes</Trans>
    </OfficeNotice>
  );
}

/** The Word editor with its header. */
export function DocxAssetEditor(props: OfficeAssetEditorProps) {
  return <OfficeAssetEditor {...props} kind="docx" FileEditor={DocxFileEditor} Notice={TrackedChangesNotice} />;
}
