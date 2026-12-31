import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { dataContext, TypeId, WebApp } from '@sdk';

/** The `.html` file at `path` when it is a nano-app (docs/webapp-pages.md): its row, and what it calls itself;
 *  null for any other file.
 *  Asking also puts the icon its page says in the live list of own icons (`useOwnIcon`). */
export function useNanoApp(path: string | null | undefined): { typeId: TypeId; title: string } | null {
  const page = path && /\.html?$/i.test(path) ? path : null;
  const { data } = useQuery({
    queryKey: ['nano-app', page],
    queryFn: () => WebApp.nanoAt(page!),
    enabled: !!page && dataContext.caps.localFiles,
  });
  const { typeid, title = '' } = (page && data) || {};
  return useMemo(() => (typeid ? { typeId: new TypeId(typeid), title } : null), [typeid, title]);
}
