import { useLingui } from '@lingui/react/macro';
import { Project } from '@sdk';
import { projectOriginOf } from '@sdk/models/FSOrigin';
import { Bot, Code, Sparkles, Terminal } from 'lucide-react';
import React from 'react';
import { useParams, useSearchParams } from 'react-router';
import { entityLandingModel, parseEntityLandingParams } from './entity-landing-model';
import { EntityLandingGate, EntityLandingView, EntityNotFound, LandingCard } from './entry-shell';
import { projectAssetOpenTargetPath, projectHubPath, projectOpenTargetPath } from './project-share-landing';
import { OpenInFlowpadActions } from './OpenInFlowpadActions';

/**
 * `/project/<id>` — where a project share's invitation lands (`Project.share`
 * sets it as the `callback_override`). The generic landing, desktop-only:
 * "Open in FlowPad" hands the desktop the link that sets this shared project up
 * on the recipient's machine. The browser card returns only when the project
 * has no git origin to open. `?opens=<typeid>` names the asset of the project that was
 * shared (an agent, `share-agent.ts`): the desktop ends on it.
 */
const ProjectShareLanding: React.FC = () => {
  const { projectId } = useParams<{ projectId: string }>();
  const opens = useSearchParams()[0].get('opens');
  const typeId = parseEntityLandingParams(Project.type, projectId);
  if (!typeId) return <EntityNotFound type={Project.type} id={projectId ?? ''} />;

  return (
    <EntityLandingGate key={typeId.toString()} typeId={typeId}>
      {(project) => {
        const model = { ...entityLandingModel(typeId, project), hubUrl: projectHubPath(typeId.id) };
        // A project opens from its git repo OR its hub-hosted copy — wider than the
        // generic landing's git-only origin.
        const origin = projectOriginOf(project as Project);
        return (
          <EntityLandingView
            typeId={typeId}
            model={model}
            hideBrowserCard
            desktopCard={
              origin ? (
                <OpenInFlowpadCard
                  openTargetPath={
                    opens
                      ? projectAssetOpenTargetPath(typeId.id, opens)
                      : projectOpenTargetPath({ id: typeId.id, name: model.displayName, gitOrigin: origin })
                  }
                />
              ) : undefined
            }
          />
        );
      }}
    </EntityLandingGate>
  );
};

const OpenInFlowpadCard: React.FC<{ openTargetPath: string }> = ({ openTargetPath }) => {
  const { t } = useLingui();
  return (
    <LandingCard
      title={
        <>
          <span>{t`Open with your favorite coding agent`}</span>
          <Bot className="nl-agent-icon" size={20} aria-label={t`Claude Code`} />
          <Terminal className="nl-agent-icon" size={20} aria-label={t`Codex`} />
          <Sparkles className="nl-agent-icon" size={20} aria-label={t`Cursor`} />
          <Code className="nl-agent-icon" size={20} aria-label={t`Copilot`} />
        </>
      }
      text={t`FlowPad is a free, open-source desktop app for working on projects with your coding agents. Open this one and FlowPad sets it up on your machine.`}
    >
      <OpenInFlowpadActions openTargetPath={openTargetPath} />
    </LandingCard>
  );
};

export default ProjectShareLanding;
