import { useLingui } from '@lingui/react/macro';
import { Crosshair } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { DockPointer } from '@src/navigation/DockPointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';

export function TagBrowserButton({ name, navigation }: { name: string; navigation: NavigationActions }) {
  const { t } = useLingui();
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="ms-auto size-6 shrink-0 text-muted-foreground"
      title={t`Open in Tag Browser`}
      aria-label={t`Open ${name} in Tag Browser`}
      onClick={() => navigation.openDock(DockPointer.forTagBrowser(name))}
    >
      <Crosshair />
    </Button>
  );
}
