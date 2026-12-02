/**
 * Taking something from an exhibit to the agent: a reference or a quote goes into the chat's message
 * box, after what the user has already typed. With no message box on screen (the Exhibits page),
 * it starts a new chat with the text in it.
 */

/** Window event the chat's message box listens for: append detail.text and set detail.handled. */
export const CHAT_INPUT_APPEND_EVENT = 'chat-input-append';

export interface ChatInputAppendDetail {
  text: string;
  handled: boolean;
}

/** Put text in the chat's message box; returns 'appended' or 'new-chat'. */
export function sendToChat(text: string): 'appended' | 'new-chat' {
  const detail: ChatInputAppendDetail = { text, handled: false };
  window.dispatchEvent(new CustomEvent(CHAT_INPUT_APPEND_EVENT, { detail }));
  if (detail.handled) return 'appended';
  window.dispatchEvent(new CustomEvent('jiuwen:new-conversation', { detail: { prefixText: text } }));
  return 'new-chat';
}
