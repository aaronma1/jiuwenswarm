import { useChatStore } from '../stores/chatStore';
import { useSessionStore } from '../stores/sessionStore';
import { openSingleAgentPanel } from './singleAgentPanelState';
import { openArtifactPanel } from './teamPanelState';

/** Open the right-hand artifacts panel on one item, using the panel that belongs to the active session mode. */
export function openArtifactPanelForActiveMode(selectedArtifactId: string): void {
  const sessionId = useChatStore.getState().activeSessionId;
  const mode = useSessionStore.getState().runtimes[sessionId ?? '']?.mode ?? 'agent';
  if (mode === 'team' || mode === 'auto_harness') {
    openArtifactPanel(selectedArtifactId);
    return;
  }
  openSingleAgentPanel('artifacts', selectedArtifactId);
}
