import type { Agent } from '@sdk';

export type AgentDocumentPatch = Partial<
  Pick<
    Agent,
    | 'name'
    | 'title'
    | 'description'
    | 'avatar'
    | 'color'
    | 'worker_type'
    | 'model'
    | 'permission_mode'
    | 'effort'
    | 'machine_size'
    | 'max_turns'
    | 'tools'
    | 'disallowed_tools'
    | 'mcp_servers'
    | 'subagents'
    | 'additional_dirs'
    | 'load_flowpad_assistant'
    | 'assistant_skills'
    | 'chief_of_staff'
    | 'reply_mode'
    | 'poll_interval_seconds'
    | 'cli_options'
    | 'enabled'
    | 'intro'
    | 'intro_translations'
    | 'auto_launch'
    | 'auto_launch_prompt'
    | 'vibe_only'
    | 'auto_open'
    | 'phone'
    | 'system_prompt'
  >
>;
