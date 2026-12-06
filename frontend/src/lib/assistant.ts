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

/** Under an answer whose tool a language model chose. The words and numbers still come from the house. */
export function understoodNote(reply: JarvisReply): string | null {
  const by = reply.understood_by === 'local_model' ? 'local' : reply.understood_by === 'cloud_model' ? 'cloud' : null;
  if (!by) return null;
  return reply.ok ? `Understood by the ${by} AI · facts from the house sensors` : `Understood by the ${by} AI`;
}
