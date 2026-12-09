// These shapes match what the server sends (see docs/CONTRACT.md and backend/app/state.py).

export type Severity = 'info' | 'warning' | 'critical';

export type ActuatorName = 'light' | 'growlight' | 'pump' | 'fan' | 'humidifier' | 'heater' | 'buzzer';

export interface Alert {
  id: number;
  ts: number;
  type: string;
  severity: Severity;
  message: string;
  data: Record<string, unknown>;
  acknowledged: boolean;
}

export interface Person {
  name: string;
  last_seen: number;
  present: boolean;
}

export interface CameraEvent {
  type: 'person' | 'movement' | 'fire' | 'smoke' | 'face';
  confidence: number | null;
  name: string | null;
  snapshot: string | null;
  ts: number;
}

export interface HomeSnapshot {
  env: { temp_c?: number; humidity?: number; iaq?: number; pressure_hpa?: number; ts?: number };
  soil: { id: number; moisture_pct: number }[];
  fire: { flame?: boolean; gas_level?: number };
  door: { locked: boolean | null };
  actuators: Record<ActuatorName, boolean | null>;
  armed: boolean;
  nodes: Record<string, boolean>;
  people: Person[];
  mold: { risk: boolean; building_seconds: number };
  last_camera: CameraEvent | null;
  ts: number;
}

// What the server knows about how old things are (see docs/HOUSE_TOOLS.md and backend/app/house_tools.py).

export interface Reading<T extends number | boolean = number> {
  sensor: string;
  /** null if there is no valid value. Never 0 or "no flame" for a missing sensor. */
  value: T | null;
  unit: string | null;
  last_updated: string | null;
  age_seconds: number | null;
  /** fresh, stale, missing, invalid, unknown_time, disconnected, or restored (a flame or gas danger saved before the
   * server restarted). Only "fresh" can be current. */
  status: string;
  /** The oldest that a fresh reading can be. This is a server setting. */
  fresh_seconds: number;
  /** mqtt_disconnected, board_offline or null */
  problem: string | null;
}

export interface PlantReading extends Reading {
  plant: number;
  below_dry_limit: boolean | null;
}

export interface FireAndGas {
  flame: Reading<boolean> & { danger: boolean | null };
  gas: Reading & { danger: boolean | null };
  gas_limit: number | null;
  /** "failed" if a danger could not be saved or loaded. An older server does not send it. */
  storage?: string;
}

/** For devices and the door, which only report a change. An old report can still be right. */
export interface DeviceReport {
  state: string | null;
  /** reported, stale, unknown, invalid, unknown_time or disconnected. Only "reported" is confirmed. */
  status: string;
  last_reported: string | null;
  age_seconds: number | null;
  problem: string | null;
  board: string | null;
  /** A command that was sent, with no new report since then. */
  pending_command: { action: string; sent_at: string | null; age_seconds: number | null } | null;
  /** The broker refused the last command, so it never reached the board. An older server does not send it. */
  refused_command?: { action: string; sent_at: string | null; age_seconds: number | null } | null;
}

export interface LiveStatus {
  environment: {
    readings: Record<'temperature' | 'humidity' | 'air_quality' | 'pressure', Reading>;
    mold: {
      /** risk, building or low. unknown if it cannot be checked now. */
      status: string;
      /** The same, from the last readings. "risk" is a warning that has not ended. */
      last_known: string | null;
      /** How long damp, warm air has been measured without a gap, and how long a warning needs. An older server does not send these. */
      measured_seconds?: number;
      needed_seconds?: number;
    };
  };
  plants: { plants: PlantReading[]; status: string; dry_limit: number | null; problem: string | null };
  fire_and_gas: FireAndGas;
  devices: Record<string, DeviceReport>;
  door: DeviceReport;
  /** refused: why the broker refused the server's login, if it did. An older server does not send it. */
  connectivity: { mqtt: { status: string; refused?: string | null } };
  /** There is a message at least this often. null if the server is too old to say. */
  heartbeat_seconds: number | null;
}

// GET /api/alerts/critical
export interface CriticalPage {
  total: number;
  alerts: Alert[];
  /** Where the next page starts, or null if this is the last one. */
  next_before: number | null;
}

/** Why the alarm cannot be silenced (see backend/app/alarm.py). */
export interface SilenceReason {
  code: string;
  message: string;
}

// GET /api/alarm
export interface AlarmStatus {
  can_silence: boolean;
  reasons: SilenceReason[];
  alarm: DeviceReport;
}

export interface AccessEntry {
  ts: number;
  method: 'fingerprint' | 'keypad' | 'face' | 'app';
  user: string | null;
  success: boolean;
}

export interface LabResult {
  id: number;
  ts: number;
  result: 'detected' | 'not_detected' | 'inconclusive';
  target: string;
  notes: string;
  author: string;
}

// GET /api/analytics (see backend/app/analytics.py)
export type AnalyticsRange = '1h' | '24h' | '7d';

export interface AnalyticsStats {
  min: number;
  max: number;
  avg: number;
  count: number;
  first_ts: number;
  last_ts: number;
}

/** One bucket of time. Buckets with no readings are left out. */
export interface AnalyticsPoint {
  ts: number;
  min: number;
  max: number;
  avg: number;
  count: number;
}

export interface AnalyticsSeries {
  /** temp_c, humidity, iaq, or soil_ followed by the plant number */
  metric: string;
  /** null when there are no readings in the range */
  stats: AnalyticsStats | null;
  points: AnalyticsPoint[];
}

export interface Analytics {
  range: AnalyticsRange;
  start: number;
  end: number;
  bucket_seconds: number;
  series: AnalyticsSeries[];
}

export type LiveMessage =
  // An older server does not send "live".
  | { type: 'state'; data: HomeSnapshot; live?: LiveStatus }
  | { type: 'alert'; data: Alert }
  | { type: 'acknowledged'; data: { id: number } };

/** JARVIS's answer. understood_by is missing on servers older than Stage 2.3. */
export interface JarvisReply {
  ok: boolean;
  reply: string;
  intent: string;
  understood_by?: 'rules' | 'local_model' | 'cloud_model';
  /** Only when automatic mode used the cloud because the local AI could not answer (Stage 2.3.4). */
  fallback?: { from: 'local'; reason: string };
  /** Only when JARVIS asks what was meant (intent "ambiguous", Stage 2.3.5): whole read-only questions it suggests. */
  suggestions?: string[];
  /** Stage 2.3.6: what a question back asks for, when it is not two meanings: which period, or fewer things at once. */
  asks?: 'period' | 'narrow';
  /** Stage 2.3.7: only when the app sent a conversation. Send this id with the next question of the same conversation. */
  conversation?: string;
  /** Stage 2.3.7: the question was understood with the conversation's last question ("and yesterday?"). */
  followup?: boolean;
  /** Stage 2.3.8: a command that was sent: confirmed by the board, still pending, or failed. */
  command_status?: 'confirmed' | 'pending' | 'failed';
  /** Stage 2.4, spoken questions only: the words the laptop heard, and where to fetch the spoken reply (or null). */
  heard?: string;
  audio?: string | null;
  /** Stage 2.5: shorter words to SAY (the reply is always shown in full), and the saved conversation's id. */
  speech?: string;
  history_id?: string;
}

/** Stage 2.5: JARVIS's saved conversations. */
export interface HistorySettings {
  enabled: boolean;
  retention_days: number;
}
export interface ConversationSummary {
  id: string;
  title: string;
  created: number;
  updated: number;
  messages: number;
}
export interface ConversationList extends HistorySettings {
  conversations: ConversationSummary[];
}
export interface SavedMessage {
  role: 'user' | 'jarvis';
  text: string;
  ts: number;
  spoken: boolean;
  intent?: string;
  understood_by?: 'rules' | 'local_model' | 'cloud_model';
  command_status?: string;
}
export interface SavedConversation {
  id: string;
  title: string;
  created: number;
  updated: number;
  messages: SavedMessage[];
}

/** JARVIS's intelligence modes (Stage 2.3.4). */
export type JarvisMode = 'local' | 'cloud' | 'auto' | 'rules' | 'smart';

/** How one model is. The server never sends a key, a prompt or an error's text. */
export interface ModelSummary {
  provider: string;
  location: 'local' | 'cloud';
  model: string;
  state: 'unknown' | 'starting' | 'ready' | 'unavailable' | 'disabled' | string;
  problem: string | null;
  busy: boolean;
  usage?: { requests: number; prompt_tokens: number; completion_tokens: number; reasoning_tokens: number; rate_limited: number };
}

/** GET and PUT /api/jarvis/mode. Only the server's settings decide which modes are allowed. */
export interface JarvisModeInfo {
  llm_enabled: boolean;
  /** From the server's settings, before anything chosen in the app. */
  configured: JarvisMode;
  /** Chosen in the app and saved, or null. Kept even when it is not allowed now. */
  stored: JarvisMode | null;
  /** What new questions use: the saved choice if it is allowed, otherwise the settings. */
  selected: JarvisMode;
  /** Really used: cloud without permission or a key is the rules. */
  effective: JarvisMode;
  notice: 'stored_invalid' | 'stored_not_allowed' | null | string;
  cloud_allowed: boolean;
  auto_cloud_fallback_allowed: boolean;
  /** Automatic mode may really use the cloud: permission, fallback permission and a key. */
  auto_cloud_fallback: boolean;
  auto_cloud_fallback_reason: string | null;
  modes: Record<JarvisMode, { allowed: boolean; reason: string | null }>;
  providers: { local: ModelSummary; cloud: ModelSummary } | null;
}

/** If JARVIS has a language model. The server never sends a prompt, a key, a setting or an error's text. */
export interface JarvisStatus {
  llm:
    | { enabled: false }
    | {
        enabled: true;
        provider: string;
        location: 'local' | 'cloud';
        model: string;
        state: 'unknown' | 'starting' | 'ready' | 'unavailable' | 'disabled' | string;
        problem: string | null;
        /** Cloud only: counts since the server started. */
        usage?: { requests: number; prompt_tokens: number; completion_tokens: number; reasoning_tokens: number; rate_limited: number };
      };
  /** Servers from Stage 2.3.4 with the models turned on. */
  mode?: JarvisModeInfo;
  /** Stage 2.3.7: the server keeps short conversations (forgotten after this many minutes without a question). */
  memory?: { idle_minutes: number };
}
