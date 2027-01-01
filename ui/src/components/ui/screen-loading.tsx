import { PrimaryContentFallback } from '@sdk/react/primary-content';
import { Loader2 } from 'lucide-react';

/**
 * The `<Suspense>` fallback of a screen or panel whose code is still downloading: a centred spinner.
 * It fades in after 200 ms, so a screen that is already loaded opens without a flash. Inside the
 * primary content it also holds back the background queries until the screen is there.
 */
export function ScreenLoading() {
  return (
    <div
      data-testid="screen-loading"
      aria-busy="true"
      className="flex h-full min-h-24 w-full items-center justify-center text-muted-foreground delay-200 duration-150 animate-in fade-in fill-mode-backwards"
    >
      <PrimaryContentFallback />
      <Loader2 className="h-5 w-5 animate-spin" aria-hidden />
    </div>
  );
}
