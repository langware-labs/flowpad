import React, { useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Search } from 'lucide-react';
import {
  Breadcrumb,
  BreadcrumbChevron,
  BreadcrumbEllipsis,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@src/components/ui/breadcrumb';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { OpenProjectComponent } from '@src/components/open-project-component/open-project-component';
import { PageIcon } from '@src/components/icons/EntityIconPicker';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { ADDRESS_PILL_CLASS } from './address-pill';
import { CrumbDetailsPopover } from './CrumbDetailsPopover';
import { ProjectCrumbHoverCard } from './ProjectCrumbHoverCard';
import { EntityCrumbHoverCard } from './EntityCrumbHoverCard';
import { selectVisibleCrumbs } from './crumb-overflow';
import type { Crumb } from './use-entity-breadcrumbs';
import { useUiActionRequest } from '@src/navigation/ui-actions';
import { ProjectLocationButton } from '@src/components/terminal/project-list-menu';

/**
 * The address bar: `Project / …ancestors… / current`.
 *
 * Navigation stays URL-first. A crumb click calls `openDock` and NOTHING else —
 * no context writes, no optimistic state. The crumb list is re-derived from the
 * new URL on the next render, which is also why nothing here tracks an "active"
 * crumb of its own.
 *
 * Crumbs navigate to what they name, the project included (its own page). The
 * projects list (the same `OpenProjectComponent` the footer's "Switch Project"
 * uses) opens only for a project crumb that has no page to go to.
 */
export function AddressField({
  crumbs,
  projectId = null,
  projectPath = null,
  projectInCloud = false,
  onSearch,
  onAsk,
}: {
  crumbs: Crumb[];
  /** The active project behind the project crumb's location button. Values, not the project: it changes in place. */
  projectId?: string | null;
  projectPath?: string | null;
  projectInCloud?: boolean;
  onSearch: () => void;
  /** A click on the pill's dead space — not on a crumb or a control — asks the assistant. */
  onAsk?: () => void;
}) {
  const navigation = useNavigationActions();
  const { t } = useLingui();
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  // "switch project" (smart navigation): the same picker the project crumb opens.
  useUiActionRequest(['project-list'], () => setProjectModalOpen(true));

  const fieldRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLOListElement>(null);
  // What the crumbs and the field measure. Not state: the numbers move on nearly every navigation, and only
  // another CHOICE of crumbs is worth drawing.
  const sizes = useRef<{ widths: number[]; available: number }>({ widths: [], available: 0 });
  const [resized, drawResized] = useReducer((n: number) => n + 1, 0);
  const [, drawMeasured] = useReducer((n: number) => n + 1, 0);
  const choose = () => selectVisibleCrumbs(crumbs, sizes.current.widths, sizes.current.available);
  const { visible, hidden } = choose();
  const choiceMoved = () => {
    const next = choose().visible;
    return next.length !== visible.length || next.some((crumb, i) => crumb !== visible[i]);
  };

  // Measure the crumbs as laid out. jsdom reports 0 for everything, which
  // `selectVisibleCrumbs` detects and answers with its count rule.
  const measure = () => {
    const items = listRef.current?.querySelectorAll('[data-crumb]');
    if (!items) return;
    sizes.current.widths = Array.from(items, (el) => (el as HTMLElement).offsetWidth);
    if (choiceMoved()) drawMeasured();
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- once per trail and per redraw for a new width, not per render
  useLayoutEffect(measure, [crumbs, resized]);

  // One observer on the field, not a window listener: the bar's width changes
  // with the window AND with anything that resizes its neighbours.
  const onWidth = (available: number) => {
    if (sizes.current.available === available) return;
    sizes.current.available = available;
    // Another choice is drawn first and measured as drawn; the same one is measured where it stands.
    if (choiceMoved()) drawResized();
    else measure();
  };
  const latestOnWidth = useRef(onWidth);
  useLayoutEffect(() => {
    latestOnWidth.current = onWidth;
  });
  useEffect(() => {
    const el = fieldRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => latestOnWidth.current(el.clientWidth));
    ro.observe(el);
    latestOnWidth.current(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const go = (crumb: Crumb) => {
    // The project crumb opens the project's own page, like every other crumb; switching project is the
    // project chevron's and the footer's job. A project crumb with no page of its own still opens the picker.
    if (crumb.pointer) {
      navigation.openDock(crumb.pointer);
      return;
    }
    if (crumb.kind === 'project') setProjectModalOpen(true);
  };

  const renderCrumb = (crumb: Crumb, isLast: boolean) => {
    const Icon = crumb.Icon;
    const icon = <Icon className="h-4 w-4 shrink-0 opacity-70" />;
    // The icon of the thing on screen is a button of its own, beside what the name does.
    const ownIcon = crumb.iconFor && (
      <PageIcon typeId={crumb.iconFor} testId="top-nav-crumb-icon" className="-m-0.5 rounded-sm p-0.5 hover:bg-muted">
        {icon}
      </PageIcon>
    );
    const body = (
      <>
        {!ownIcon && icon}
        <span className="truncate">{crumb.label}</span>
      </>
    );
    // The current page is not a link, and neither is an ancestor of a type no
    // dock can address — a dead link is worse than plain text.
    const navigable = crumb.kind === 'project' || !!crumb.pointer;
    // The current crumb of a FILE-backed dock opens its details instead: the
    // real filename, the path, and the two ways to go find it. That is where the
    // asset editor's header row went.
    const page = <BreadcrumbPage className="flex min-w-0 items-center gap-1 font-normal">{body}</BreadcrumbPage>;
    // A crumb that names one entity opens that entity's card on hover.
    const typeId = crumb.typeId;
    const withCard = (node: React.ReactNode) =>
      typeId ? (
        <EntityCrumbHoverCard typeId={typeId} label={crumb.label}>
          {node}
        </EntityCrumbHoverCard>
      ) : (
        node
      );
    return (
      <BreadcrumbItem key={crumb.key} data-crumb className={isLast ? 'min-w-0 shrink' : 'shrink-0'}>
        {ownIcon}
        {crumb.kind === 'project' ? (
          <span className="flex items-center gap-0.5">
            {/* Cloud project → open it in the hub; local one → reveal its folder. */}
            {projectId && (
              <ProjectLocationButton projectId={projectId} projectPath={projectPath} cloudLinked={projectInCloud} />
            )}
            <ProjectCrumbHoverCard>
              <BreadcrumbLink
                className="flex cursor-pointer items-center gap-1 hover:text-foreground"
                onClick={() => go(crumb)}
              >
                {body}
              </BreadcrumbLink>
            </ProjectCrumbHoverCard>
          </span>
        ) : isLast && crumb.path ? (
          <CrumbDetailsPopover
            label={crumb.label}
            filename={crumb.filename}
            path={crumb.path}
            directory={!!crumb.directory}
            typeId={crumb.typeId}
          >
            <button
              type="button"
              data-testid="top-nav-crumb-details-trigger"
              title={crumb.filename || crumb.label}
              className="flex min-w-0 cursor-pointer items-center gap-1 rounded-sm hover:text-foreground"
            >
              {body}
            </button>
          </CrumbDetailsPopover>
        ) : isLast || !navigable ? (
          withCard(page)
        ) : (
          withCard(
            <BreadcrumbLink
              className="flex cursor-pointer items-center gap-1 hover:text-foreground"
              onClick={() => go(crumb)}
              title={typeId ? undefined : crumb.label}
            >
              {body}
            </BreadcrumbLink>,
          )
        )}
      </BreadcrumbItem>
    );
  };

  return (
    <>
      <div
        ref={fieldRef}
        data-testid="top-nav-address"
        className={cn(ADDRESS_PILL_CLASS, onAsk && 'cursor-text')}
        onClick={(e) => {
          // Dead space only: crumbs, the overflow ellipsis and the search button
          // keep their own clicks. Separators count as dead space — they are
          // between things, not things.
          if (!onAsk) return;
          if ((e.target as HTMLElement).closest('[data-crumb], button, a')) return;
          onAsk();
        }}
      >
        <Breadcrumb className="min-w-0">
          <BreadcrumbList ref={listRef} className="flex-nowrap gap-1.5 text-sm sm:gap-1.5">
            {visible.map((crumb, i) => {
              const isLast = i === visible.length - 1;
              const showEllipsis = i === 0 && hidden.length > 0;
              return (
                <React.Fragment key={crumb.key}>
                  {renderCrumb(crumb, isLast)}
                  {!isLast && (
                    <BreadcrumbSeparator className="shrink-0">
                      <BreadcrumbChevron className="h-3.5 w-3.5" />
                    </BreadcrumbSeparator>
                  )}
                  {showEllipsis && (
                    <>
                      <BreadcrumbItem className="shrink-0">
                        <Popover>
                          {/* BreadcrumbEllipsis is aria-hidden presentation, so
                              it needs a real button around it to be reachable. */}
                          <PopoverTrigger asChild>
                            <button
                              type="button"
                              data-testid="top-nav-crumb-overflow"
                              aria-label={t`Show hidden path segments`}
                              className="flex cursor-pointer items-center rounded-sm hover:text-foreground"
                            >
                              <BreadcrumbEllipsis className="h-5 w-5" />
                            </button>
                          </PopoverTrigger>
                          <PopoverContent align="start" className="w-64 p-1">
                            {hidden.map((h) => {
                              const HIcon = h.Icon;
                              return (
                                <button
                                  key={h.key}
                                  type="button"
                                  disabled={!h.pointer}
                                  onClick={() => go(h)}
                                  className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-start text-sm hover:bg-accent disabled:cursor-default disabled:opacity-60"
                                >
                                  <HIcon className="h-4 w-4 shrink-0 opacity-70" />
                                  <span className="truncate">{h.label}</span>
                                </button>
                              );
                            })}
                          </PopoverContent>
                        </Popover>
                      </BreadcrumbItem>
                      <BreadcrumbSeparator className="shrink-0">
                        <BreadcrumbChevron className="h-3.5 w-3.5" />
                      </BreadcrumbSeparator>
                    </>
                  )}
                </React.Fragment>
              );
            })}
          </BreadcrumbList>
        </Breadcrumb>
        {/* The ask mode's own prompt, shown in the dead space that opens it — so
            the empty stretch says what a click there does. `w-0 flex-1` takes
            only the space the crumbs leave over and never squeezes them; it
            truncates away on a long trail. Text-end follows the reading
            direction, the same as the magnifier beside it. */}
        {onAsk && (
          <span
            data-testid="top-nav-ask-hint"
            className="w-0 flex-1 select-none truncate ps-3 text-end text-sm text-muted-foreground/60"
          >
            {t`What do you want to do?`}
          </span>
        )}
        {/* Search lives INSIDE the field, pinned to its trailing edge — the pill
            is the thing that becomes the query box, so the control that turns
            it into one belongs in it. `ms-auto` (margin-INLINE-start) keeps it
            on that edge however short the crumb trail is, and follows the
            reading direction: the right edge in English, the left edge in
            Hebrew. The physical `ms-auto` it replaced parked the magnifier in
            the middle of an RTL bar. */}
        <button
          type="button"
          onClick={onSearch}
          aria-label={t`Search`}
          title={t`Search`}
          data-testid="top-nav-search-open"
          className="ms-auto flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-muted-foreground hover:bg-accent hover:text-accent-foreground"
        >
          <Search className="h-4 w-4" />
        </button>
      </div>
      {/* Mounted only while open. The dialog renders its body regardless of
          `open`, and that body subscribes to the all-tabs store and warms
          project entities — work this bar would otherwise do on every route,
          for a dialog nobody has asked for yet. */}
      {projectModalOpen && <OpenProjectComponent open onOpenChange={setProjectModalOpen} />}
    </>
  );
}
