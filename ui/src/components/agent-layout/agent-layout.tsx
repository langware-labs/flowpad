// AgentLayout.tsx
import { AgentContext, useAgentContext } from '@src/contexts/agent-context';
import { ClaudeLoginTerminalHandler } from '@src/components/claude-login-terminal-handler';
import { useAuth, useContext } from '@sdk/react/hooks';
import { isBackendUnreachable } from '@sdk';
import { useMemo, useState } from 'react';
import { Outlet } from 'react-router';
import LoadingScreen from './loading-screen/loading-screen';
import ServiceUnavailableScreen from './service-unavailable-screen/service-unavailable-screen';

const AgentLayout = () => {
  const { isBootstrapping, someone, error: bootstrapError } = useAuth();
  // Read computeNode/project directly from dataContext instead of calling
  // useAgentContext() here: AgentLayout intentionally leaves flow/flowId unset
  // on the Outlet context, so subscribing to the URL's AgenticProcess entity
  // here would force full FlowPage re-renders on every background process op.
  const { computeNode, project } = useContext();
  const outletContext = useMemo<AgentContext>(
    () => ({
      agent: undefined,
      flow: undefined,
      flowId: null,
      computeNode,
      project,
    }),
    [computeNode, project],
  );

  // One predicate, owned by the layer that classifies the error (ts_sdk/client).
  // No status is passed: `isBackendUnreachable` is true only when there was no
  // response, so any code we could show here would be one we invented.
  const isServiceUnavailable = isBackendUnreachable(bootstrapError);

  const [errorDismissed, setErrorDismissed] = useState(false);
  const unavailableOverlay =
    isServiceUnavailable && !errorDismissed ? (
      <ServiceUnavailableScreen onClose={() => setErrorDismissed(true)} />
    ) : null;

  if (!someone || isBootstrapping) {
    return (
      <>
        <LoadingScreen />
        {unavailableOverlay}
      </>
    );
  }

  return (
    <div data-testid="agent-layout" className="flex h-screen w-full flex-col overflow-hidden">
      <ClaudeLoginTerminalHandler />
      <Outlet context={outletContext} />
      {unavailableOverlay}
    </div>
  );
};

// Re-export useAgentContext for backward compatibility
export { useAgentContext };

export default AgentLayout;
