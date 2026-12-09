// What the Jarvis screen says about its language model. The server decides everything; this only words it.
import type { JarvisReply, JarvisStatus } from './types';

export interface AssistantNote {
  text: string;
  tone: 'good' | 'muted' | 'warning';
}

const PROBLEMS: Record<string, string> = {
  model_missing: 'model not installed',
};

// Where a cloud provider sends the question. Unknown providers are not named.
const CLOUD_NAMES: Record<string, string> = { groq: 'Groq' };

// Why the cloud is not used, in plain words. Anything else is "unavailable".
const CLOUD_PROBLEMS: Record<string, string> = {
  rate_limited: 'Cloud usage limit reached',
  no_key: 'Cloud AI key missing',
  not_authorized: 'Cloud AI key not accepted',
};

/** One short line under the title. null when the server did not say. */
export function assistantStatus(status: JarvisStatus | null | undefined): AssistantNote | null {
  const llm = status?.llm;
  if (!llm) return null;
  if (!llm.enabled) return { text: 'Built-in rules only', tone: 'muted' };
  if (llm.location === 'cloud') return cloudStatus(llm.provider, llm.state, llm.problem);
  switch (llm.state) {
    case 'ready':
      return { text: 'Local AI ready · runs on this laptop', tone: 'good' };
    case 'starting':
      return { text: 'Local AI is starting · built-in rules meanwhile', tone: 'warning' };
    case 'unavailable': {
      const problem = (llm.problem && PROBLEMS[llm.problem]) || 'unavailable';
      return { text: `Local AI ${problem} · using built-in rules`, tone: 'warning' };
    }
    default:
      return { text: 'Local AI on · runs on this laptop', tone: 'muted' };
  }
}

function cloudStatus(provider: string, state: string, problem: string | null): AssistantNote {
  const where = `questions may be sent to ${CLOUD_NAMES[provider] ?? 'the cloud'}`;
  switch (state) {
    case 'ready': // it answered the last question
      return { text: `Cloud AI available · ${where}`, tone: 'good' };
    case 'disabled':
      return { text: 'Cloud processing disabled · using built-in rules', tone: 'muted' };
    case 'unavailable':
      return { text: `${(problem && CLOUD_PROBLEMS[problem]) || 'Cloud AI unavailable'} · using built-in rules`, tone: 'warning' };
    default: // not asked yet: a key alone does not show that it works
      return { text: `Cloud AI on · ${where}`, tone: 'muted' };
  }
}

/** The intelligence mode, above the model's state. null for servers without modes (or with the models off). */
export function modeLine(status: JarvisStatus | null | undefined): AssistantNote | null {
  const mode = status?.mode;
  if (!mode) return null;
  switch (mode.selected) {
    case 'local':
      return { text: 'Mode: Local AI', tone: 'muted' };
    case 'cloud':
      return { text: 'Mode: Cloud AI', tone: 'muted' };
    case 'auto':
      return mode.auto_cloud_fallback
        ? { text: 'Mode: Automatic · local first, cloud fallback permitted', tone: 'muted' }
        : { text: 'Mode: Automatic · local only, cloud fallback disabled', tone: 'muted' };
    default:
      return { text: 'Mode: Built-in rules only', tone: 'muted' };
  }
}

/** The model's state, unless the mode line already says everything (rules only). */
export function modelLine(status: JarvisStatus | null | undefined): AssistantNote | null {
  if (status?.mode?.selected === 'rules') return null;
  return assistantStatus(status);
}

// Why automatic mode used the cloud. Short: the answer itself is the same either way.
const FALLBACK_WHY: Record<string, string> = { starting: 'was still starting', timeout: 'was too slow' };

/** Under an answer whose tool a language model chose. The words and numbers still come from the house. The label is the
 * model that really chose this answer, as the server said, never the mode chosen now. */
export function understoodNote(reply: JarvisReply): string | null {
  const by = reply.understood_by === 'local_model' ? 'local' : reply.understood_by === 'cloud_model' ? 'cloud' : null;
  // Stage 2.3.7: a follow-up ("and yesterday?") is understood by the rules with the last question of this conversation.
  if (reply.followup === true && reply.ok) return 'Continued from your earlier question';
  if (!by) return null;
  const why = by === 'cloud' && reply.fallback ? ` because the local AI ${FALLBACK_WHY[reply.fallback.reason] ?? 'could not answer'}` : '';
  if (isQuestionBack(reply)) {
    if (reply.asks === 'period') return `The ${by} AI asked which period you mean${why}`; // Stage 2.3.6
    if (reply.asks === 'narrow') return `The ${by} AI found more than two questions${why}`;
    return `The ${by} AI found two possible meanings${why}`;
  }
  if (!reply.ok) return `Understood by the ${by} AI${why}`;
  // Stage 2.3.6: an answer about the past is worked out from the saved readings, not read from the sensors now.
  return `Understood by the ${by} AI${why} · facts from ${reply.intent === 'ask_history' ? 'the saved history' : 'the house sensors'}`;
}

// ---------------------------------------------------------------- conversations (Stage 2.3.7)
/** What the app sends to start a conversation. The server makes the real id and sends it back. */
export const NEW_CONVERSATION = 'new';
const CONVERSATION_ID = /^[A-Za-z0-9_-]{22}$/;

/** Only a server that says so keeps conversations. An older one refuses the field, so it is never sent there. */
export function supportsMemory(status: JarvisStatus | null): boolean {
  return typeof status?.memory?.idle_minutes === 'number';
}

/** The id to send with the next question: the one the server sent back (a new one when it had forgotten the old one). */
export function nextConversation(current: string, reply: JarvisReply): string {
  return typeof reply.conversation === 'string' && CONVERSATION_ID.test(reply.conversation) ? reply.conversation : current;
}

/** JARVIS asks what was meant instead of guessing (Stage 2.3.5). Not a failure, so it is not shown as one. */
export function isQuestionBack(reply: JarvisReply): boolean {
  return reply.intent === 'ambiguous';
}

/** Stage 2.3.7: JARVIS could not tell what a follow-up meant and asks for the whole question. Not a failure either. */
export function asksAgain(reply: JarvisReply): boolean {
  return reply.intent === 'context_missing';
}

/** The whole questions JARVIS suggests with a question back. Only text, at most three, and never sent by themselves:
 * choosing one only puts it in the message box. An older server sends none. */
export function suggestionsOf(reply: JarvisReply): string[] {
  if (!isQuestionBack(reply) || !Array.isArray(reply.suggestions)) return [];
  return reply.suggestions
    .filter((s): s is string => typeof s === 'string' && s.trim().length > 0 && s.length <= 200)
    .map((s) => s.trim())
    .slice(0, 3);
}

// ---------------------------------------------------------------- the two AI dots (Stage 2.5)
/** ok: available (checked); down: not available now; off: not used (turned off, not allowed, or not chosen); unknown:
 * not checked yet (the cloud is only known to work after it answered once). */
export type Dot = 'ok' | 'down' | 'off' | 'unknown';

export function aiDots(status: JarvisStatus | null | undefined): { local: Dot; cloud: Dot } {
  const mode = status?.mode;
  if (!mode || !mode.llm_enabled || !mode.providers) return { local: 'off', cloud: 'off' };
  const dot = (state: string | undefined): Dot => (state === 'ready' ? 'ok' : state === 'unavailable' ? 'down' : 'unknown');
  const usesLocal = mode.selected !== 'cloud' && mode.selected !== 'rules';
  const usesCloud =
    mode.selected === 'cloud' || (mode.selected === 'smart' && mode.cloud_allowed) || (mode.selected === 'auto' && mode.auto_cloud_fallback);
  const cloudBlocked = mode.modes.cloud?.reason === 'cloud_not_allowed' || mode.modes.cloud?.reason === 'no_key';
  return {
    local: usesLocal ? dot(mode.providers.local.state) : 'off',
    cloud: usesCloud && !cloudBlocked ? dot(mode.providers.cloud.state) : 'off',
  };
}

export const DOT_WORDS: Record<Dot, string> = { ok: 'available', down: 'unavailable', off: 'off', unknown: 'not checked yet' };
