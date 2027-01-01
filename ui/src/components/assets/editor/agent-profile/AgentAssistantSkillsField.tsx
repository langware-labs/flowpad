import type { Agent, AssistantSkillChoice } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { useEffect, useState } from 'react';

import { AgentPickList } from './AgentProfileFields';

/**
 * Which of the Flowpad Assistant's skills the agent loads. "All skills" leaves `assistant_skills`
 * unset (every skill, including ones a later release adds); unticking it starts from every skill
 * picked, so the user removes what the agent should not have.
 */
export function AgentAssistantSkillsField({
  agent,
  value,
  onCommit,
}: {
  agent: Agent;
  value: string[] | null | undefined;
  onCommit: (value: string[] | undefined) => void;
}) {
  const { t } = useLingui();
  const [catalog, setCatalog] = useState<AssistantSkillChoice[]>([]);

  useEffect(() => {
    let live = true;
    agent
      .assistantSkillCatalog()
      .then((skills) => live && setCatalog(skills))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [agent]);

  const all = value == null;
  const count = value?.length ?? 0;
  return (
    <AgentPickList
      label={t`The assistant's skills`}
      shown={all ? t`All skills` : count === 1 ? t`1 skill` : t`${count} skills`}
      options={catalog}
      picked={value ?? []}
      all={{
        label: t`All skills`,
        on: all,
        onChange: (on) => onCommit(on ? undefined : catalog.map((s) => s.name)),
      }}
      onPick={(names) => onCommit([...names].sort())}
      className="w-36"
      testId="agent-assistant-skills"
    />
  );
}
