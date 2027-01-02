import { useCallback, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { type AutomationSummary, type DataSource, dataContext } from '@sdk';
import { useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { type AppError, errorAt, type Place, placeOf, type Shown } from './app-error';
import { errorsOf, type SignIn } from './errors-of';
import { useErrors } from './ErrorsProvider';

/** The thing at a place itself: enough to say what is wrong with it, without what waits for it. */
interface Alone {
  sources?: DataSource[];
  automations?: AutomationSummary[];
  connections?: SignIn[];
}

/**
 * What is wrong at a place, null when nothing is. The window's own errors answer (`useErrors`); a page of the hub,
 * where no window works them out, says it from the thing itself, and there it cannot be dismissed. So does a source the
 * window has not reached yet: only an automation or a sign-in can turn out fine once the rest is known.
 */
export function useErrorAt(): (place: Place, alone?: Alone) => Shown | null {
  const { errors } = useErrors();
  const { specFor } = useSourceSpecs();
  const { i18n } = useLingui();
  return useCallback(
    (place, { sources = [], automations = [], connections = [] } = {}) => {
      const known = errorAt(errors, place);
      if (known || (!sources.length && dataContext.caps.localFiles)) return known;
      const alone = { sources, automations, connections, alerts: [], warnings: [], marks: null, userId: '' };
      return errorAt(errorsOf({ ...alone, specFor, now: new Date() }), place);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the locale changes the words
    [errors, specFor, i18n.locale],
  );
}

/** What is wrong with one source, as its own row says it. */
export const useSourceError = (source: DataSource): Shown | null =>
  useErrorAt()(placeOf.source(source.id), { sources: [source] });

/** What is wrong with these sources, each cause once. */
export function useSourceErrors(sources: DataSource[]): AppError[] {
  const at = useErrorAt();
  return useMemo(() => {
    const found = sources.map((source) => at(placeOf.source(source.id), { sources: [source] })?.error);
    return found.filter((error, i): error is AppError => !!error && found.findIndex((e) => e?.key === error.key) === i);
  }, [at, sources]);
}
