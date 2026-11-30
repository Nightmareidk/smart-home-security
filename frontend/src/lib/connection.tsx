import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Alert as NativeAlert } from 'react-native';

import { addCritical, addRecent, LiveList, loadCritical, markSeen, NO_CRITICAL, PAGE, removeCritical, shouldReload, type Critical, type Loaded } from './alerts';
import { ApiError, cleanBaseUrl, createApi, type Api } from './api';
import { moment, type Moment } from './freshness';
import { getItem, setItem } from './storage';
import type { Alert, HomeSnapshot, LiveMessage, LiveStatus } from './types';

export type Status = 'unconfigured' | 'connecting' | 'live' | 'offline' | 'unauthorised';

export interface Config {
  url: string;
  token: string;
}

interface Connection {
  loaded: boolean;
  config: Config | null;
  status: Status;
  snapshot: HomeSnapshot | null;
  /** How old everything is, at the moment it was received. null if the server is too old to say. Use useLive. */
  live: LiveStatus | null;
  received: Moment | null;
  /** The newest alerts. An older critical alert might not be here: use `critical`. */
  alerts: Alert[];
  alertsStatus: Loaded<Alert[]>['status'];
  /** Every open critical alert, with the full count. */
  critical: Loaded<Critical>;
  api: Api | null;
  saveConfig: (config: Config) => Promise<void>;
  refreshAlerts: () => Promise<void>;
  loadMoreCritical: () => Promise<void>;
  /** Says that someone has seen an alert. False if it could not be saved. */
  acknowledge: (id: number) => Promise<boolean>;
  /** Run something the user asked for; shows a message if it fails. */
  act: (fn: (api: Api) => Promise<unknown>) => Promise<boolean>;
}

const Ctx = createContext<Connection | null>(null);

const URL_KEY = 'home.server_url';
const TOKEN_KEY = 'home.api_token';
const MAX_BACKOFF_MS = 15000;
// The connection counts as lost after this many messages that should have arrived did not.
const MISSED_MESSAGES = 3;

const NO_ALERTS: Loaded<Alert[]> = { status: 'loading', error: null, value: [] };
const CRITICAL_NOT_LOADED: Loaded<Critical> = { status: 'loading', error: null, value: NO_CRITICAL };

interface Lists {
  recent: LiveList<Alert[]>;
  critical: LiveList<Critical>;
  /** How many critical alerts to load. */
  wanted: number;
}

function toWsUrl(base: string, token: string): string {
  return `${cleanBaseUrl(base).replace(/^http/, 'ws')}/ws?token=${encodeURIComponent(token)}`;
}

export function ConnectionProvider({ children }: { children: ReactNode }) {
  const [loaded, setLoaded] = useState(false);
  const [config, setConfig] = useState<Config | null>(null);
  const [status, setStatus] = useState<Status>('unconfigured');
  const [state, setState] = useState<{ snapshot: HomeSnapshot; live: LiveStatus | null; received: Moment } | null>(null);
  const [recent, setRecent] = useState(NO_ALERTS);
  const [critical, setCritical] = useState(CRITICAL_NOT_LOADED);
  const lists = useRef<Lists | null>(null);
  const latestCritical = useRef(NO_CRITICAL);

  const api = useMemo(() => (config ? createApi(config.url, config.token) : null), [config]);

  useEffect(() => {
    (async () => {
      const [url, token] = await Promise.all([getItem(URL_KEY), getItem(TOKEN_KEY)]);
      if (url && token) setConfig({ url, token });
      setLoaded(true);
    })();
  }, []);

  const saveConfig = useCallback(async (next: Config) => {
    const clean = { url: cleanBaseUrl(next.url), token: next.token.trim() };
    await setItem(URL_KEY, clean.url);
    await setItem(TOKEN_KEY, clean.token);
    // Nothing from the old server may be shown for the new one.
    setState(null);
    setRecent(NO_ALERTS);
    setCritical(CRITICAL_NOT_LOADED);
    setConfig(clean);
  }, []);

  // New lists for each server. Stopping the old ones means that their late answers are ignored.
  useEffect(() => {
    if (!api) return;
    const mine: Lists = {
      recent: new LiveList(() => api.alerts(), setRecent),
      critical: new LiveList(() => loadCritical(api.criticalAlerts, mine.wanted).catch(explainOldServer), setCritical),
      wanted: PAGE,
    };
    lists.current = mine;
    // Also without a live connection, so a failure is shown instead of loading for ever.
    mine.recent.refresh();
    mine.critical.refresh();
    return () => {
      mine.recent.stop();
      mine.critical.stop();
      if (lists.current === mine) lists.current = null;
    };
  }, [api]);

  useEffect(() => {
    latestCritical.current = critical.value;
  }, [critical]);

  const refreshAlerts = useCallback(async () => {
    const mine = lists.current;
    if (mine) await Promise.all([mine.recent.refresh(), mine.critical.refresh()]);
  }, []);

  const loadMoreCritical = useCallback(async () => {
    const mine = lists.current;
    if (!mine) return;
    mine.wanted = latestCritical.current.alerts.length + PAGE;
    await mine.critical.refresh();
  }, []);

  const seen = useCallback((id: number) => {
    const mine = lists.current;
    if (!mine) return;
    const refresh = shouldReload(latestCritical.current, id);
    mine.recent.change((alerts) => markSeen(alerts, id));
    mine.critical.change((value) => removeCritical(value, id));
    if (refresh) mine.critical.refresh();
  }, []);

  const acknowledge = useCallback(
    async (id: number) => {
      const mine = lists.current;
      if (!api) return false;
      try {
        await api.ackAlert(id);
      } catch {
        return false;
      }
      if (lists.current === mine) seen(id); // the server also tells every open app, but an older one does not
      return true;
    },
    [api, seen],
  );

  // Live connection: reconnects by itself, waiting a little longer each time it fails.
  useEffect(() => {
    if (!config) {
      setStatus('unconfigured');
      return;
    }
    let closed = false;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let silence: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;

    const connect = () => {
      setStatus('connecting');
      const mine = new WebSocket(toWsUrl(config.url, config.token));
      let first = true;
      socket = mine;

      const lost = (code?: number) => {
        if (closed || socket !== mine) return; // this connection has already been replaced
        socket = null;
        clearTimeout(silence);
        if (code === 1008) {
          setStatus('unauthorised');
          return;
        }
        setStatus('offline');
        attempt += 1;
        timer = setTimeout(connect, Math.min(1000 * 2 ** attempt, MAX_BACKOFF_MS));
      };

      mine.onmessage = (event) => {
        if (closed || socket !== mine) return;
        try {
          const message = JSON.parse(String(event.data)) as LiveMessage;
          if (message.type === 'state') {
            const live = message.live ?? null;
            setState({ snapshot: message.data, live, received: moment() });
            // If the network fails, the connection can look open for a long time. The server sends something at least
            // this often, so its silence means that the connection is lost.
            clearTimeout(silence);
            if (live?.heartbeat_seconds) {
              silence = setTimeout(() => {
                lost();
                mine.close();
              }, live.heartbeat_seconds * MISSED_MESSAGES * 1000);
            }
            if (first) {
              // Only now: before this, everything on the screen is from an earlier connection.
              first = false;
              attempt = 0;
              setStatus('live');
              refreshAlerts();
            }
          } else if (message.type === 'alert') {
            lists.current?.recent.change((alerts) => addRecent(alerts, message.data));
            lists.current?.critical.change((value) => addCritical(value, message.data));
          } else if (message.type === 'acknowledged') {
            seen(message.data.id);
          }
        } catch {
          // ignore anything that is not a message we know
        }
      };
      mine.onclose = (event) => lost(event.code);
      mine.onerror = () => {
        // onclose follows and handles the retry
      };
    };

    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      clearTimeout(silence);
      socket?.close();
    };
  }, [config, refreshAlerts, seen]);

  const act = useCallback(
    async (fn: (api: Api) => Promise<unknown>) => {
      if (!api) return false;
      try {
        await fn(api);
        return true;
      } catch (e) {
        const message = e instanceof ApiError ? e.message : 'Something went wrong.';
        NativeAlert.alert('Could not do that', message);
        return false;
      }
    },
    [api],
  );

  const value = useMemo(
    () => ({
      loaded,
      config,
      status,
      snapshot: state?.snapshot ?? null,
      live: state?.live ?? null,
      received: state?.received ?? null,
      alerts: recent.value,
      alertsStatus: recent.status,
      critical,
      api,
      saveConfig,
      refreshAlerts,
      loadMoreCritical,
      acknowledge,
      act,
    }),
    [loaded, config, status, state, recent, critical, api, saveConfig, refreshAlerts, loadMoreCritical, acknowledge, act],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

function explainOldServer(e: unknown): never {
  if (e instanceof ApiError && e.status === 404) {
    throw new ApiError(404, 'This server cannot list every critical alert. Update it, then restart it.');
  }
  throw e;
}

export function useConnection(): Connection {
  const value = useContext(Ctx);
  if (!value) throw new Error('useConnection must be used inside ConnectionProvider');
  return value;
}
