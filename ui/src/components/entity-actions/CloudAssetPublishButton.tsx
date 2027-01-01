import { useMemo, useState } from 'react';
import { Cloud, CloudUpload } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';

import { dataManager } from '@sdk';
import type { TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { compactEntityActionClassName } from './action-button-styles';

interface CloudAssetPublishButtonProps {
  typeId: TypeId;
  variant: 'prominent' | 'compact';
}

/**
 * Publish a TypeInfo-opted-in Git asset through the entity's standard Share
 * action. The backend uploads it into its project's hub-hosted repository and
 * owns every refusal, shown in its own words; when someone else changed the same
 * lines (`asset_conflict`) the person chooses whose stays. This is only capability chrome.
 */
export function CloudAssetPublishButton({ typeId, variant }: CloudAssetPublishButtonProps) {
  const { t } = useLingui();
  const typeInfo = useMemo(() => dataManager.getTypeInfo(typeId.type), [typeId.type]);
  const isGitTransport = typeInfo?.cloud_file_transport === 'git';
  const { data: entity } = useEntity(isGitTransport ? typeId : null);
  const [busy, setBusy] = useState(false);
  // Derived, never mirrored into state: ``share()`` adopts the backend's
  // canonical entity, which is the only thing allowed to declare ``remote``.
  const published = Boolean(entity?.remote);

  if (!isGitTransport) return null;

  const publish = async () => {
    if (!entity || published || busy) return;
    setBusy(true);
    try {
      await withVersionChoice((keep) => entity.share([], keep));
      notify.success({ title: t`Linked to cloud`, message: t`The asset is now available to project members.` });
    } catch (error) {
      notify.error({
        title: t`Could not link asset to cloud`,
        message: errorMessage(error, t`Linking failed.`),
      });
    } finally {
      setBusy(false);
    }
  };

  const title = published ? t`Linked to cloud` : t`Link to cloud`;
  const Icon = published ? Cloud : CloudUpload;
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      data-testid="asset-cloud-publish"
      data-state={published ? 'published' : 'local'}
      disabled={!entity || published || busy}
      onClick={() => void publish()}
      className={
        variant === 'compact'
          ? compactEntityActionClassName
          : 'inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm disabled:opacity-60'
      }
    >
      <Icon className={busy ? 'h-3.5 w-3.5 animate-pulse' : 'h-3.5 w-3.5'} />
      {variant === 'prominent' && (published ? <Trans>Linked to cloud</Trans> : <Trans>Link to cloud</Trans>)}
    </button>
  );
}
