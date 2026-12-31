import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { ReactNode, useEffect, useRef } from 'react';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useNestedHost } from './nested-host';
import { APIEntity, FSRef } from '@sdk';
import { useEntityByPath } from '@src/hooks/use-entity-by-path';
import { MissingAssetCard } from './MissingAssetCard';
import { Loader2, AlertCircle } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { Trans, useLingui } from '@lingui/react/macro';

interface EntityResolutionGateProps<T extends APIEntity<T>> {
  /** Type HINT, e.g. `Workflow.type` — the editor this gate wraps expects it.
   *  The backend names the actual type from the path; a disagreement is only
   *  reported, never used to pick the entity. */
  type?: string;
  /** Path to resolve. */
  fsRef: FSRef;
  /** Display label for status messages, e.g. "workflow", "agent". */
  typeLabel: string;
  /** Render the editor when the entity resolves. */
  render: (entity: T) => ReactNode;
  /** Entity already resolved by a TypeId route; skips path discovery. */
  resolvedEntity?: T;
  /** Exact document renderer, only for explicit backend projection errors. */
  renderDocument?: (ref: FSRef) => ReactNode;
}

/**
 * Unified resolution surface for editors that key off an FSRef.
 *
 * Drives `useEntityByPath` and renders the right state:
 *   - `querying` / `discovering` → spinner with phase-specific label
 *   - `resolved` → delegates to `render(entity)`
 *   - `missing_asset` → `<MissingAssetCard>` (terminal; explicit retry).
 *     When the hook surfaces a stale orphan via ``entity``, it's forwarded
 *     to the card so the user sees id / orphan_since.
 *   - `error` → inline error card with Retry button
 *
 * Use from editor wrappers to remove ad-hoc "isLoading ? spinner : null"
 * scaffolding and ensure every editor handles bulk-miss recovery uniformly.
 */
export function EntityResolutionGate<T extends APIEntity<T>>({
  type,
  fsRef,
  typeLabel,
  render,
  resolvedEntity,
  renderDocument,
}: EntityResolutionGateProps<T>) {
  const { t } = useLingui();
  const {
    entity: pathEntity,
    state,
    error,
    documentOnly,
    retry,
  } = useEntityByPath<T>(
    resolvedEntity ? null : type ?? null,
    resolvedEntity ? null : fsRef,
  );
  const entity = resolvedEntity ?? pathEntity;

  // Shown, then deleted (the sidebar, another window): leave the way the editor's
  // own delete does — back to the host editor when nested, else to the type's list.
  const { navigation } = useDockNavigation();
  const nested = useNestedHost();
  const showing = !!entity && (!!resolvedEntity || state === 'resolved');
  const wasShown = useRef(false);
  useEffect(() => {
    if (showing) wasShown.current = true;
    else if (state === 'missing_asset' && wasShown.current && type) {
      wasShown.current = false;
      if (nested) nested.close();
      else {
        const cause = { actor: 'system' as const, trigger: 'sync', source: 'deleted while open' };
        navigation.openDock(DockPointer.forAssetList(type), undefined, { cause });
      }
    }
  }, [showing, state, type, nested, navigation]);
  usePrimaryContentPending(!resolvedEntity && (state === 'querying' || state === 'discovering'));

  if (showing) return <>{render(entity!)}</>;

  if (state === 'querying' || state === 'discovering') {
    const label = state === 'discovering' ? t`Discovering ${typeLabel}…` : t`Loading ${typeLabel}…`;
    return (
      <div
        className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground"
        data-testid="entity-resolution-loading"
      >
        <Loader2 className="h-4 w-4 animate-spin" />
        {label}
      </div>
    );
  }

  if (documentOnly && renderDocument) {
    const document = FSRef.fromJson({ ...fsRef.toJSON(), path: documentOnly.body, ref_type: 'file' });
    return (
      <div className="flex h-full min-h-0 flex-col">
        <div role="alert" className="border-b p-3 text-sm text-destructive">{documentOnly.error}</div>
        <div className="min-h-0 flex-1">{renderDocument(document)}</div>
      </div>
    );
  }

  if (state === 'missing_asset') {
    // ``entity`` is populated when there's a stale orphan row; null when
    // the path resolves to nothing at all. Forward either way — the card
    // renders the orphan-detail line only when ``entity`` is truthy.
    return <MissingAssetCard typeLabel={typeLabel} fsRef={fsRef} onRetry={retry} entity={entity} />;
  }

  // error
  return (
    <div className="flex h-full items-center justify-center" data-testid="entity-resolution-error">
      <div className="flex max-w-md flex-col items-center gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-6 text-sm">
        <AlertCircle className="h-6 w-6 text-destructive" />
        <div className="text-center">
          <div className="font-medium"><Trans>Failed to load {typeLabel}</Trans></div>
          <div className="mt-1 text-xs text-muted-foreground">{error?.message ?? t`Unknown error`}</div>
        </div>
        <Button size="sm" variant="outline" onClick={retry} data-testid="entity-resolution-retry">
          <Trans>Retry</Trans>
        </Button>
      </div>
    </div>
  );
}
