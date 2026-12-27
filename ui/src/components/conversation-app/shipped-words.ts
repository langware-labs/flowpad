import { t } from '@lingui/core/macro';

/**
 * The words of the shipped apps in the person's language, by what the app's file says in English (`app.text`). A
 * `{name}` stays in the words: the app fills it. `ui/tests/unit/shipped-conversation-apps.test.tsx` holds this list
 * equal to what the files say.
 */
export function shippedWords(): Record<string, string> {
  // What a macro writes for a value is what the app fills in later.
  const [took, open] = ['{took}', '{took}'];
  return {
    // Automations
    Done: t`Done`,
    Expired: t`Expired`,
    'Needs review': t`Needs review`,
    Missed: t`Missed`,
    Failed: t`Failed`,
    Cancelled: t`Cancelled`,
    Earlier: t`Earlier`,
    'Open the automation': t`Open the automation`,
    'Ask about this': t`Ask about this`,
    'Back to the session': t`Back to the session`,
    'Latest result': t`Latest result`,
    // The actions of a channel
    You: t`You`,
    Decisions: t`Decisions`,
    // Monitoring
    Open: t`Open`,
    Seen: t`Seen`,
    'In progress': t`In progress`,
    Resolved: t`Resolved`,
    Closed: t`Closed`,
    'Resolved by itself after {took}': t`Resolved by itself after ${took}`,
    'Resolved by itself': t`Resolved by itself`,
    'Closed after {took}': t`Closed after ${took}`,
    '{status} for {took}': t`${'{status}'} for ${open}`,
    'Happened {count} times': t`Happened ${'{count}'} times`,
    Warning: t`Warning`,
    Error: t`Error`,
    'Mark in progress': t`Mark in progress`,
    Close: t`Close`,
    Reopen: t`Reopen`,
    Over: t`Over`,
    Issues: t`Issues`,
    // Diagnosis
    Diagnosing: t`Diagnosing`,
    Fixing: t`Fixing`,
    Fixed: t`Fixed`,
    'No problem found': t`No problem found`,
    'Not requested': t`Not requested`,
    'On its way': t`On its way`,
    Ready: t`Ready`,
    'Could not run': t`Could not run`,
    'What happened': t`What happened`,
    'Root cause': t`Root cause`,
    'Whose it is': t`Whose it is`,
    'Suspected bug': t`Suspected bug`,
    'Also noticed': t`Also noticed`,
    Environment: t`Environment`,
    Status: t`Status`,
    Issue: t`Issue`,
    Diagnosis: t`Diagnosis`,
    'What was done': t`What was done`,
    'Suggested fix': t`Suggested fix`,
    Details: t`Details`,
    'Not shared': t`Not shared`,
    'Leave out': t`Leave out`,
    'Opens a support conversation with {desk}': t`Opens a support conversation with ${'{desk}'}`,
    'Open the diagnosis worker': t`Open the diagnosis worker`,
    Fix: t`Fix`,
    'Ask for help': t`Ask for help`,
    Share: t`Share`,
    // IT
    'Woke the paused machine · done': t`Woke the paused machine · done`,
    'IT session · done': t`IT session · done`,
    'IT is disabled on this machine': t`IT is disabled on this machine`,
    'IT session failed': t`IT session failed`,
    'Not run — someone is signed in on this machine': t`Not run — someone is signed in on this machine`,
    Unreachable: t`Unreachable`,
    machine: t`machine`,
    'Open machine': t`Open machine`,
    'Enable and run': t`Enable and run`,
    'Enable and run on {machine}': t`Enable and run on ${'{machine}'}`,
    Operation: t`Operation`,
    'Learn more': t`Learn more`,
    Machines: t`Machines`,
  };
}
