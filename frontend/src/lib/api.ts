import type {
  AccessEntry,
  ActuatorName,
  AlarmStatus,
  Alert,
  Analytics,
  AnalyticsRange,
  ConversationList,
  CriticalPage,
  HistorySettings,
  HomeSnapshot,
  JarvisMode,
  JarvisModeInfo,
  JarvisReply,
  JarvisStatus,
  LabResult,
  SavedConversation,
  SilenceReason,
} from './types';

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** Only when the server refused to silence the alarm. */
    public reasons: SilenceReason[] = [],
  ) {
    super(message);
  }
}

const TIMEOUT_MS = 8000;
// Stage 2.4: a spoken question also waits for the laptop's Whisper and Piper (about 3 to 5 seconds more).
const VOICE_TIMEOUT_MS = 20000;

export function cleanBaseUrl(url: string): string {
  return url.trim().replace(/\/+$/, '');
}

function voiceQuery(conversation?: string, history?: string): string {
  const parts = [
    ...(conversation === undefined ? [] : [`conversation=${encodeURIComponent(conversation)}`]),
    ...(history === undefined ? [] : [`history=${encodeURIComponent(history)}`]),
  ];
  return parts.length ? `?${parts.join('&')}` : '';
}

export function createApi(baseUrl: string, token: string) {
  const base = cleanBaseUrl(baseUrl);

  async function request<T>(path: string, init: RequestInit = {}, timeoutMs = TIMEOUT_MS): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(base + path, {
        ...init,
        signal: controller.signal,
        headers: {
          Authorization: `Bearer ${token}`,
          ...(init.body ? { 'Content-Type': 'application/json' } : {}),
          ...((init.headers as Record<string, string> | undefined) ?? {}),
        },
      });
      if (!res.ok) {
        let detail = '';
        let reasons: SilenceReason[] = [];
        try {
          const body = await res.json();
          detail = typeof body.detail === 'string' ? body.detail : '';
          if (Array.isArray(body.reasons)) reasons = body.reasons;
        } catch {
          // no readable body
        }
        if (res.status === 401) throw new ApiError(401, 'The server did not accept the access token.');
        if (res.status === 429) throw new ApiError(429, 'Too many requests. Wait a moment.');
        throw new ApiError(res.status, detail || `The server answered with an error (${res.status}).`, reasons);
      }
      return (await res.json()) as T;
    } catch (e) {
      if (e instanceof ApiError) throw e;
      if (e instanceof Error && e.name === 'AbortError') {
        throw new ApiError(0, 'The server took too long to answer.');
      }
      throw new ApiError(0, 'Could not reach the server. Check the address and the Wi-Fi.');
    } finally {
      clearTimeout(timer);
    }
  }

  const post = <T>(path: string, body: unknown) => request<T>(path, { method: 'POST', body: JSON.stringify(body) });
  const put = <T>(path: string, body: unknown) => request<T>(path, { method: 'PUT', body: JSON.stringify(body) });

  return {
    health: () => request<{ ok: boolean; mqtt: boolean }>('/api/health'),
    state: () => request<HomeSnapshot>('/api/state'),
    alerts: (limit = 50) => request<Alert[]>(`/api/alerts?limit=${limit}`),
    criticalAlerts: (before: number | null, limit: number) =>
      request<CriticalPage>(`/api/alerts/critical?limit=${limit}${before === null ? '' : `&before=${before}`}`),
    ackAlert: (id: number) => post<{ ok: boolean }>(`/api/alerts/${id}/ack`, undefined),
    access: (limit = 20) => request<AccessEntry[]>(`/api/access?limit=${limit}`),
    setActuator: (name: ActuatorName, action: 'on' | 'off' | 'toggle', seconds?: number) =>
      post(`/api/actuators/${name}`, seconds ? { action, seconds } : { action }),
    alarm: () => request<AlarmStatus>('/api/alarm'),
    /** Only after the person has confirmed it. The server checks the safety rules again. */
    silenceAlarm: () => post<{ result: 'sent'; message: string }>('/api/alarm/silence', { confirm: true }),
    setDoor: (action: 'lock' | 'unlock') => post('/api/door', { action, source: 'app' }),
    setArmed: (armed: boolean) => post('/api/armed', { armed }),
    /** conversation (Stage 2.3.7): "new" or the id the server sent back. Only for a server whose status has `memory`:
     * an older server refuses a field it does not know. */
    /** history (Stage 2.5): "new" or the saved conversation's id, to save this question and answer; left out: not saved. */
    jarvis: (text: string, conversation?: string, history?: string) =>
      post<JarvisReply>('/api/jarvis', {
        text,
        ...(conversation === undefined ? {} : { conversation }),
        ...(history === undefined ? {} : { history }),
      }),
    jarvisStatus: () => request<JarvisStatus>('/api/jarvis/status'),
    /** Stage 2.4: a recording from the phone's microphone (push to talk). The server turns it into words with the
     * laptop's Whisper, answers like typed text, and gives the spoken reply's address in `audio`. */
    jarvisVoice: async (recording: Blob, type: string, conversation?: string, history?: string) =>
      request<JarvisReply>(`/api/jarvis/voice${voiceQuery(conversation, history)}`, {
        method: 'POST',
        body: recording,
        headers: { 'Content-Type': type },
      }, VOICE_TIMEOUT_MS),
    /** Where to play a spoken reply from, with the token (it is only kept on the server for 2 minutes). */
    voiceAudio: (path: string) => ({ uri: base + path, headers: { Authorization: `Bearer ${token}` } }),
    /** Where the phone uploads a recording (the raw file as the body), with the token. */
    voiceUpload: (conversation?: string, history?: string) => ({
      url: `${base}/api/jarvis/voice${voiceQuery(conversation, history)}`,
      headers: { Authorization: `Bearer ${token}` },
    }),
    // Stage 2.5: saved conversations (shared by everyone with the token: there are no accounts).
    history: () => request<ConversationList>('/api/jarvis/history'),
    conversation: (id: string) => request<SavedConversation>(`/api/jarvis/history/${encodeURIComponent(id)}`),
    renameConversation: (id: string, title: string) =>
      request<{ id: string; title: string }>(`/api/jarvis/history/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
    deleteConversation: (id: string) => request<{ deleted: number }>(`/api/jarvis/history/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    clearHistory: () => request<{ deleted: number }>('/api/jarvis/history', { method: 'DELETE' }),
    setHistorySettings: (enabled: boolean, retentionDays: number) =>
      put<HistorySettings>('/api/jarvis/history-settings', { enabled, retention_days: retentionDays }),
    /** A server older than Stage 2.3.4 answers 404. */
    jarvisMode: () => request<JarvisModeInfo>('/api/jarvis/mode'),
    /** Only the mode is sent. The server decides if it is allowed (403) and answers with what it really uses. */
    setJarvisMode: (mode: JarvisMode) => put<JarvisModeInfo>('/api/jarvis/mode', { mode }),
    labResults: () => request<LabResult[]>('/api/lab-results'),
    addLabResult: (r: { result: LabResult['result']; target: string; notes: string; author: string }) =>
      post<{ id: number }>('/api/lab-results', r),
    readings: (metric: string, sinceSeconds = 3600) =>
      request<{ ts: number; value: number }[]>(`/api/readings/${metric}?since_seconds=${sinceSeconds}`),
    analytics: (range: AnalyticsRange) => request<Analytics>(`/api/analytics?range=${range}`),
  };
}

export type Api = ReturnType<typeof createApi>;
