// What the Jarvis screen says about its language model. The server decides everything; this only words it.
import type { JarvisReply, JarvisStatus } from './types';

export interface AssistantNote {
  text: string;
  tone: 'good' | 'muted' | 'warning';
}

const PROBLEMS: Record<string, string> = {
  model_missing: 'model not installed',
};

/** One short line under the title. null when the server did not say. */
export function assistantStatus(status: JarvisStatus | null | undefined): AssistantNote | null {
  const llm = status?.llm;
  if (!llm) return null;
  if (!llm.enabled) return { text: 'Built-in rules only', tone: 'muted' };
  const cloud = llm.location === 'cloud';
  const name = cloud ? 'Cloud AI' : 'Local AI';
  const where = cloud ? 'runs online' : 'runs on this laptop';
  switch (llm.state) {
    case 'ready':
      return { text: `${name} ready · ${where}`, tone: 'good' };
    case 'starting':
      return { text: `${name} is starting · built-in rules meanwhile`, tone: 'warning' };
    case 'unavailable': {
      const problem = (llm.problem && PROBLEMS[llm.problem]) || 'unavailable';
      return { text: `${name} ${problem} · using built-in rules`, tone: 'warning' };
    }
    default:
      return { text: `${name} on · ${where}`, tone: 'muted' };
  }
}

/** Under an answer whose tool the language model chose. The words and numbers still come from the house. */
export function understoodNote(reply: JarvisReply): string | null {
  if (reply.understood_by !== 'local_model') return null;
  return reply.ok ? 'Understood by the local AI · facts from the house sensors' : 'Understood by the local AI';
}
