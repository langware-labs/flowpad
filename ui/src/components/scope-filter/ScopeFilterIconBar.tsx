import { t } from '@lingui/core/macro';
import React, { useMemo } from 'react';
import { Filter, FolderTree, Layers, User } from 'lucide-react';
import { scopeProjectIds, type ScopeFilter } from '@sdk/utils/scope-filter';
import { ProjectPickerModal } from '@src/components/assets/ProjectPickerModal';
import { ScopeBar, type ScopeBarOption } from '@src/components/ui/scope-bar';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { useScopeFilterChips, type ScopeMode } from './useScopeFilterChips';

/**
 * Icon-only scope filter — same hook/model/data/context as ScopeFilterBar
 * (all behavior lives in `useScopeFilterChips`), compact square-icon
 * presentation for the Assets sidebar. Single-select icons:
 * All (Layers) · Mine · Project (type-registry icon) · [Dependencies] · Selected (funnel → picker).
 */
interface ScopeFilterIconBarProps {
  scope: ScopeFilter;
  currentProjectId: string | null;
  /** Current project display name — shown in the Project icon's tooltip. */
  currentProjectName?: string | null;
  onScopeChange: (next: ScopeFilter) => void;
  /** Offer "Dependencies" (project + its dependency closure). Only for surfaces
   *  whose lists carry dependency assets; others keep the four modes. */
  showDependencies?: boolean;
}

export function ScopeFilterIconBar({
  scope,
  currentProjectId,
  currentProjectName,
  onScopeChange,
  showDependencies = false,
}: ScopeFilterIconBarProps): React.ReactElement {
  const { activeMode, selectedCount, projectDisabled, handleSelect, pickerOpen, setPickerOpen, onPickerConfirm } =
    useScopeFilterChips({ scope, currentProjectId, onScopeChange });

  // Per the type-icon rule, the Project scope icon comes from the type registry.
  const ProjectIcon = useMemo(() => iconForType('project'), []);

  const options: ScopeBarOption<ScopeMode>[] = useMemo(
    () => [
      { value: 'all', label: t`All`, icon: Layers, title: t`All assets (user + every project)` },
      { value: 'user', label: t`Mine`, icon: User, title: t`My assets only` },
      {
        value: 'project',
        label: t`Project`,
        icon: ProjectIcon,
        disabled: projectDisabled,
        title: projectDisabled
          ? 'No current project'
          : `Current project${currentProjectName ? `: ${currentProjectName}` : ''}`,
      },
      ...(showDependencies
        ? [
            {
              value: 'dependencies' as const,
              label: t`Dependencies`,
              icon: FolderTree,
              disabled: projectDisabled,
              title: projectDisabled
                ? t`No current project`
                : currentProjectName
                  ? t`${currentProjectName} and its dependencies`
                  : t`Current project and its dependencies`,
            },
          ]
        : []),
      {
        value: 'selected',
        label: t`Selected`,
        icon: Filter,
        count: activeMode === 'selected' ? selectedCount : undefined,
        title: t`Pick specific projects…`,
      },
    ],
    [ProjectIcon, projectDisabled, currentProjectName, activeMode, selectedCount, showDependencies],
  );

  return (
    <>
      <ScopeBar variant="icon" value={activeMode} options={options} onChange={handleSelect} />
      <ProjectPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        selectedIds={scopeProjectIds(scope)}
        onConfirm={onPickerConfirm}
      />
    </>
  );
}
