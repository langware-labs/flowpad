import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { dataContext, nanoAppAt, TypeId } from '@sdk';

/** The row of the `.html` file at `path` when it is a nano-app (docs/glossary.md, "nano-app"); null for any other file.
 *  Asking also puts the icon its page says in the live list of own icons (`useOwnIcon`). */
export function useNanoApp(path: string | null | undefined): TypeId | null {
  const page = path && /\.html?$/i.test(path) ? path : null;
  const { data } = useQuery({
    queryKey: ['nano-app', page],
    queryFn: () => nanoAppAt(page!),
    enabled: !!page && dataContext.caps.localFiles,
  });
  const typeid = page && data?.typeid;
  return useMemo(() => (typeid ? new TypeId(typeid) : null), [typeid]);
}
