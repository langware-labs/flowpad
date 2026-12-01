/**
 * **Setup** — the one action that finishes a source in setup, whatever its driver.
 */
import type { DataSource } from '@sdk';
import { Wrench } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { openSourceSetup } from '@src/components/setup-wizard/source-setup-store';

/** Setup — opens the source's own setup (what its driver needs, its stages, Verify), questions in place. */
export function SourceSetupButton({ source }: { source: DataSource }) {
  const { t } = useLingui();
  return (
    <Button
      size="sm"
      className="h-7 gap-1.5"
      data-testid={`source-setup-${source.id}`}
      onClick={(e) => {
        e.stopPropagation();
        openSourceSetup(source);
      }}
    >
      <Wrench className="size-3.5" />
      {t`Set up`}
    </Button>
  );
}
