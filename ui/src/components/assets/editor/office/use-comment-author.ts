import { useLingui } from '@lingui/react/macro';
import { useAuth } from '@src/hooks/useAuth';

/** The name a comment written here carries in the file. */
export function useCommentAuthor(): string {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  return currentUser?.name || currentUser?.email || t`Me`;
}
