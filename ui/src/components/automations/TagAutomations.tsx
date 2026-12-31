/**
 * The automations a tag already has, beside the form of a new or an open one: what each does, on what condition and
 * channels, and when it last ran. A click opens it in the form, so one is changed instead of a second one made.
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { parseTarget } from '@sdk';
import { Plus, Zap } from 'lucide-react';
import { usePrefetchAutomation } from '@src/hooks/automations/useAutomations';
import { formatTimeAgo } from '@src/components/project-activity-strip/project-activity-utils';
import { useTagAutomations, useTagColors } from '@src/components/tags/MessageTags';
import { TagPill } from '@src/components/tags/quick/TagPill';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { stepText, useAutomationWords } from './automation-words';
import type { AutomationsRoute } from './automations-pointer';
import { isEdited, newFormKey, useRuleForms } from './message-rule-drafts';

const PILL = 'shrink-0 rounded-full border border-border px-1.5 text-[10px]';

export function TagAutomations({ route, ownTags, channelName }: {
  route: AutomationsRoute;
  /** The tags of the form beside it. */
  ownTags: string[];
  channelName: (id: string) => string;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const words = useAutomationWords();
  const prefetch = usePrefetchAutomation();
  const colors = useTagColors();
  const rulesOf = useTagAutomations();
  // While a new automation is being made (`creating` stays in the address of one opened from it) the list is about its tags.
  const { forms, form: started } = useRuleForms(newFormKey(route));
  const tags = started?.draft.message_tags ?? (route.tag ? [route.tag] : ownTags);
  const rows = [...new Map(tags.flatMap(rulesOf).map((found) => [found.rule.id, found])).values()].sort(
    (a, b) => Number(b.rule.enabled) - Number(a.rule.enabled),
  );
  if (!rows.some(({ rule }) => route.creating || rule.id !== route.trigger)) return null;

  const open = (to: Partial<AutomationsRoute>) => navigation.openDock(DockPointer.forAutomations({ ...route, ...to }));
  return (
    <section className="flex flex-col gap-2 rounded-lg border border-border bg-muted/20 p-4" data-testid="message-rule-tag-automations">
      <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
        <Trans>Already on</Trans>
        {tags.map((tag) => <TagPill key={tag} name={tag} color={colors.get(tag)} />)}
        <span className="text-muted-foreground">{rows.length}</span>
        {route.trigger && (
          <button
            type="button"
            onClick={() => open({ trigger: null, ...(!route.creating && { creating: 'message', tag: tags[0] }) })}
            className="ms-auto inline-flex w-fit items-center gap-1 rounded px-1 text-xs font-normal text-muted-foreground hover:text-foreground"
            data-testid="tag-automation-new"
          >
            <Plus className="size-3.5" aria-hidden />
            <Trans>New automation</Trans>
          </button>
        )}
      </div>
      <ul>
        {rows.map(({ rule, from, inherited }) => {
          const does = rule.then.map((part) => stepText(words, part)).join(', ') || rule.name;
          const { condition, channels = [] } = rule.when.event ?? {};
          const only = [
            condition && t`Only if ${condition}`,
            channels.map((channel) => channelName(parseTarget(channel)[1] ?? channel)).join(', '),
            (inherited || tags.length > 1) && from.split('.').at(-1),
          ].filter(Boolean).join(' · ');
          const isOpen = rule.id === route.trigger;
          return (
            <li key={rule.id}>
              <button
                type="button"
                aria-current={isOpen || undefined}
                onPointerEnter={() => prefetch(rule.id)}
                onFocus={() => prefetch(rule.id)}
                onClick={() => open({ trigger: rule.id })}
                className={cn('flex w-full items-center gap-2 rounded px-2 py-1.5 text-start text-sm', isOpen ? 'bg-accent' : 'hover:bg-muted')}
                data-testid={`tag-automation-${rule.id}`}
              >
                <Zap className={cn('size-3 shrink-0', rule.enabled ? 'text-primary' : 'text-muted-foreground')} aria-hidden />
                <span className="min-w-0 flex-1" title={[does, only].filter(Boolean).join('\n')}>
                  <span className="block truncate first-letter:uppercase">{does}</span>
                  {only && <span className="block truncate text-xs text-muted-foreground">{only}</span>}
                </span>
                {isEdited(forms[rule.id]) ? (
                  <span className={PILL}><Trans>Not saved</Trans></span>
                ) : !rule.enabled ? (
                  <span className={cn(PILL, 'text-muted-foreground')}><Trans>Off</Trans></span>
                ) : (
                  <span className="shrink-0 text-xs text-muted-foreground">{formatTimeAgo(rule.last_runs[0]?.ts)}</span>
                )}
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
