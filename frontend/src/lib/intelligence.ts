// The words of the "JARVIS intelligence" settings. The server decides which modes are allowed and what each model's
// state is; this only says it in plain words. Nothing here can allow a mode that the server does not.
import type { JarvisMode, JarvisModeInfo, ModelSummary } from './types';

export interface ModeOption {
  mode: JarvisMode;
  title: string;
  /** Which model, in plain words. */
  model: string;
  description: string;
}

// Models with a known plain name. Any other is shown as the server names it.
const MODEL_NAMES: Record<string, string> = { 'qwen3:1.7b': 'Qwen3 1.7B', 'openai/gpt-oss-20b': 'GPT-OSS 20B' };
const CLOUD_NAMES: Record<string, string> = { groq: 'Groq' };

export const modelName = (model: string | undefined, fallback: string) => (model ? (MODEL_NAMES[model] ?? model) : fallback);
const cloudName = (info: JarvisModeInfo | null) => CLOUD_NAMES[info?.providers?.cloud.provider ?? 'groq'] ?? 'the cloud';

export function modeOptions(info: JarvisModeInfo | null): ModeOption[] {
  const local = modelName(info?.providers?.local.model, 'Qwen3 1.7B');
  const cloud = `${modelName(info?.providers?.cloud.model, 'GPT-OSS 20B')} through ${cloudName(info)}`;
  return [
    { mode: 'local', title: 'Local AI', model: local, description: 'Runs on this laptop. Questions stay local. No internet required for inference.' },
    { mode: 'cloud', title: 'Cloud AI', model: cloud, description: `Requires internet. Eligible questions are sent to ${cloudName(info)}.` },
    {
      mode: 'auto',
      title: 'Automatic',
      model: 'Local first',
      description: info?.auto_cloud_fallback
        ? `May use ${cloudName(info)} when the local AI cannot answer, because automatic cloud fallback is permitted on the server.`
        : 'Uses only the local AI here: automatic cloud fallback is not permitted on the server.',
    },
    { mode: 'rules', title: 'Built-in rules only', model: 'No language model', description: 'No language model requests.' },
    {
      mode: 'smart',
      title: 'Smart (recommended)',
      model: 'Jarvis chooses',
      description: info?.cloud_allowed
        ? `The local AI first; ${cloudName(info)} for complex questions, and each one when the other cannot answer.`
        : 'The local AI only: cloud processing is not allowed on the server.',
    },
  ];
}

export const MODE_TITLES: Record<JarvisMode, string> = { local: 'Local AI', cloud: 'Cloud AI', auto: 'Automatic', rules: 'Built-in rules only', smart: 'Smart' };

/** Why a mode cannot be chosen. Only the server's settings can change this, never the app. */
export function whyNot(reason: string | null | undefined): string | null {
  switch (reason) {
    case null:
    case undefined:
      return null;
    case 'llm_disabled':
      return 'The language models are turned off on the server (HOME_LLM_ENABLED).';
    case 'cloud_not_allowed':
      return 'Cloud processing is not allowed on the server (HOME_LLM_CLOUD_ALLOWED).';
    case 'no_key':
      return 'The server has no cloud AI key.';
    default:
      return 'The server does not allow this mode.';
  }
}

/** Choosing this mode can send questions to the cloud, so the person must read what that means first. */
export function needsPrivacyConfirmation(mode: JarvisMode, info: JarvisModeInfo | null): boolean {
  return mode === 'cloud' || (mode === 'auto' && !!info?.auto_cloud_fallback) || (mode === 'smart' && !!info?.cloud_allowed);
}

export function privacyText(mode: JarvisMode, info: JarvisModeInfo | null): string {
  const where = cloudName(info);
  const when =
    mode === 'cloud'
      ? `Questions that the built-in rules do not understand will be sent to ${where} over the internet.`
      : mode === 'smart'
      ? `Complex questions that the built-in rules do not understand, and questions the local AI cannot answer, may be sent to ${where} over the internet.`
      : `When the local AI cannot answer, a question that the built-in rules do not understand may be sent to ${where} over the internet.`;
  return (
    `${when} Only the question's words are sent: never sensor readings, camera images, names, passwords or earlier questions. ` +
    `A question itself can still contain private details, so do not type or say anything you want to keep private. ` +
    `${where} says that it does not keep this data by default, but may keep it for up to 30 days to investigate problems or misuse.`
  );
}

export interface Line {
  text: string;
  tone: 'good' | 'muted' | 'warning';
}

const LOCAL_PROBLEMS: Record<string, string> = {
  unreachable: 'Not running · start Ollama',
  model_missing: 'Model not installed',
  timeout: 'Too slow last time',
  invalid_output: 'Gave an answer that could not be checked last time',
};

const CLOUD_PROBLEMS: Record<string, string> = {
  cloud_not_allowed: 'Not allowed on the server',
  no_key: 'No key on the server',
  not_authorized: 'Key not accepted',
  rate_limited: 'Usage limit reached · try again later',
  unreachable: 'Not reachable · check the internet',
  timeout: 'Too slow last time',
};

/** How the local model is. "Ready" only after it has really loaded or answered. */
export function localLine(m: ModelSummary | undefined, enabled = true): Line {
  if (!enabled || !m) return { text: 'Turned off on the server', tone: 'muted' };
  if (m.busy) return { text: 'Busy with a question', tone: 'muted' };
  switch (m.state) {
    case 'ready':
      return { text: m.problem ? LOCAL_PROBLEMS[m.problem] ?? 'Ready' : 'Ready', tone: m.problem ? 'warning' : 'good' };
    case 'starting':
      return { text: 'Starting', tone: 'warning' };
    case 'unavailable':
      return { text: (m.problem && LOCAL_PROBLEMS[m.problem]) || 'Unavailable', tone: 'warning' };
    default:
      return { text: 'Not used yet', tone: 'muted' };
  }
}

/** How the cloud model is. A key alone does not show that it works, so "Available" only after it has answered. */
export function cloudLine(m: ModelSummary | undefined, enabled = true): Line {
  if (!enabled || !m) return { text: 'Turned off on the server', tone: 'muted' };
  if (m.busy) return { text: 'Busy with a question', tone: 'muted' };
  switch (m.state) {
    case 'ready':
      return { text: 'Available · answered last time', tone: 'good' };
    case 'disabled':
      return { text: (m.problem && CLOUD_PROBLEMS[m.problem]) || 'Not allowed on the server', tone: 'muted' };
    case 'unavailable':
      return { text: (m.problem && CLOUD_PROBLEMS[m.problem]) || 'Unavailable', tone: 'warning' };
    default:
      return { text: 'Set up · not used yet', tone: 'muted' };
  }
}

/** A note under the choices when the server did not use the saved choice. */
export function noticeText(info: JarvisModeInfo | null): string | null {
  if (!info) return null;
  if (info.notice === 'stored_not_allowed' && info.stored) {
    return `${MODE_TITLES[info.stored]} was chosen earlier, but the server does not allow it now, so it uses ${MODE_TITLES[info.selected]}.`;
  }
  if (info.notice === 'stored_invalid') return `The saved choice could not be read, so the server uses ${MODE_TITLES[info.selected]}.`;
  if (info.selected !== info.effective) {
    return `${MODE_TITLES[info.selected]} cannot be used now (${whyNot(info.modes[info.selected]?.reason) ?? 'not allowed'}), so JARVIS uses its built-in rules.`;
  }
  return null;
}

// ---------------------------------------------------------------- choosing a mode

export type Loaded = { kind: 'loading' } | { kind: 'older' } | { kind: 'failed'; text: string } | { kind: 'ready'; info: JarvisModeInfo };

export interface ModeScreen {
  loaded: Loaded;
  /** Being saved: every choice waits until the server has answered. */
  saving: JarvisMode | null;
  /** Waiting for the person to read the privacy text and confirm. */
  asking: JarvisMode | null;
  result: { ok: boolean; text: string } | null;
}

interface ModeApi {
  jarvisMode: () => Promise<JarvisModeInfo>;
  setJarvisMode: (mode: JarvisMode) => Promise<JarvisModeInfo>;
}

/** What the Settings section does, without the drawing, so it can be tested. It shows only what the server answered. */
export class ModeSettings {
  state: ModeScreen = { loaded: { kind: 'loading' }, saving: null, asking: null, result: null };

  private api: ModeApi;
  private show: (state: ModeScreen) => void;
  private problem: (e: unknown) => { status: number; text: string };

  constructor(api: ModeApi, show: (state: ModeScreen) => void, problem: (e: unknown) => { status: number; text: string }) {
    this.api = api;
    this.show = show;
    this.problem = problem;
  }

  private set(next: Partial<ModeScreen>) {
    this.state = { ...this.state, ...next };
    this.show(this.state);
  }

  get info(): JarvisModeInfo | null {
    return this.state.loaded.kind === 'ready' ? this.state.loaded.info : null;
  }

  async load(): Promise<void> {
    try {
      this.set({ loaded: { kind: 'ready', info: await this.api.jarvisMode() } });
    } catch (e) {
      const { status, text } = this.problem(e);
      this.set({ loaded: status === 404 ? { kind: 'older' } : { kind: 'failed', text } });
    }
  }

  /** A press on a mode. Nothing happens while another change is being saved, or for a mode the server does not allow. */
  async choose(mode: JarvisMode): Promise<void> {
    const info = this.info;
    if (!info || this.state.saving || mode === info.selected || !info.modes[mode]?.allowed) return;
    if (needsPrivacyConfirmation(mode, info)) {
      this.set({ asking: mode, result: null });
      return;
    }
    await this.save(mode);
  }

  async confirm(): Promise<void> {
    if (this.state.asking && !this.state.saving) await this.save(this.state.asking);
  }

  cancel(): void {
    if (!this.state.saving) this.set({ asking: null });
  }

  private async save(mode: JarvisMode): Promise<void> {
    this.set({ saving: mode, asking: null, result: null });
    try {
      const next = await this.api.setJarvisMode(mode);
      this.set({
        loaded: { kind: 'ready', info: next },
        saving: null,
        result:
          next.selected === mode
            ? { ok: true, text: `Saved. Jarvis now uses ${MODE_TITLES[mode]}.` }
            : { ok: false, text: `The server kept ${MODE_TITLES[next.selected]}.` },
      });
    } catch (e) {
      this.set({ result: { ok: false, text: `Not changed. ${this.problem(e).text}` } });
      await this.load(); // show what the server really uses
      this.set({ saving: null });
    }
  }
}
