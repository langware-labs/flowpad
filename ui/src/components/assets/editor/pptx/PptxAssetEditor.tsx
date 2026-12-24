import { Trans, useLingui } from '@lingui/react/macro';
import {
  OfficeAssetEditor,
  OfficeNotice,
  type OfficeAssetEditorProps,
} from '../office/OfficeAssetEditor';
import type { PptxReview } from './pptx-comments';
import { PptxFileEditor } from './PptxFileEditor';

function ChartsNotice({ review }: { review: PptxReview }) {
  const { t } = useLingui();
  if (!review.hasCharts) return null;
  return (
    <OfficeNotice title={t`Has charts that are not shown here. Open in PowerPoint to see them.`} testId="pptx-charts">
      <Trans>Has charts</Trans>
    </OfficeNotice>
  );
}

/** The PowerPoint editor with its header. */
export function PptxAssetEditor(props: OfficeAssetEditorProps) {
  return <OfficeAssetEditor {...props} kind="pptx" FileEditor={PptxFileEditor} Notice={ChartsNotice} />;
}
