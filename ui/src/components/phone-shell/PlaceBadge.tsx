/**
 * Where you are working, on a phone: the round mark at the start of the bottom bar (or beside a conversation's
 * message box) and the bar's own color. The colors and glyphs are the desktop chip's (`RUNTIME_APPEARANCE`).
 */
import { useLingui } from '@lingui/react/macro';
import { cloudManager, dataContext, PageId, RuntimeKind } from '@sdk';
import { useContext } from '@sdk/react/hooks';
import { RUNTIME_APPEARANCE } from '@src/components/top-nav-bar/runtime-appearance';
import { RuntimeLabel } from '@src/components/top-nav-bar/RuntimeChip';
import { hubMachinesUrl } from '@src/lib/hub-page-url';
import { cn } from '@src/lib/utils';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';

export interface Place {
  kind: RuntimeKind;
  /** The machine's or the agent's name; absent, the kind's own word ("Cloud"). */
  name?: string | null;
  /** A computer this phone may not write to now (locked, off): the mark is hollow and the bar loses its color. */
  closed?: boolean;
}

/** The place serving this page. */
export function useOwnPlace(): Place {
  const { runtimeKind } = useContext();
  return { kind: runtimeKind, name: dataContext.bootstrapInfo?.runtime?.name };
}

/** The classes of a bar that wears `place`, and what `PlaceBadge` inside it reads. */
export function placeBar(place: Place): { className: string; 'data-place': RuntimeKind; 'data-closed'?: true } {
  return {
    className: cn('mobile-place-bar', RUNTIME_APPEARANCE[place.kind].place.bar),
    'data-place': place.kind,
    ...(place.closed ? { 'data-closed': true as const } : {}),
  };
}

/** Tapped, it opens Machines: the list of every place there is. From inside a machine that page is the cloud's. */
export function PlaceBadge({ place }: { place: Place }) {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const { className, place: look } = RUNTIME_APPEARANCE[place.kind];
  const openMachines = () => {
    const cloud = dataContext.caps.localFiles ? hubMachinesUrl(cloudManager.cloudAppUrl) : null;
    if (cloud) window.location.assign(cloud);
    else navigation.openPage(PageId.HUB, ViewType.MACHINES);
  };
  return (
    <button
      type="button"
      className="mobile-place"
      title={t`Where you are working. Opens your machines.`}
      data-testid="place-badge"
      onClick={openMachines}
    >
      <span className={cn('mobile-place-disc', !place.closed && className)}>
        <look.icon size={20} aria-hidden />
      </span>
      <span className="mobile-place-name" dir="auto">
        {place.name || <RuntimeLabel kind={place.kind} />}
      </span>
    </button>
  );
}
