// The alert lists. Tested in tests/alerts.test.mjs.
//
// The recent list only has the newest alerts, so an older critical alert might not be in it. Open critical alerts have
// their own list, with the full count from the server and pages that can reach every one of them.
import type { Alert, CriticalPage } from './types';

export const PAGE = 50;
const MOST_AT_ONCE = 200; // the server's limit for one page
const MOST_RECENT = 100;

export interface Critical {
  /** Every open critical alert, including any that are not loaded yet. */
  total: number;
  alerts: Alert[];
}

export const NO_CRITICAL: Critical = { total: 0, alerts: [] };

const isOpenCritical = (a: Alert) => a.severity === 'critical' && !a.acknowledged;

// ---- live changes -----------------------------------------------------------------------------------------

export function addRecent(recent: Alert[], alert: Alert): Alert[] {
  return [alert, ...recent.filter((a) => a.id !== alert.id)].slice(0, MOST_RECENT);
}

/** Acknowledging only means that someone has seen an alert, so it stays in the recent list. */
export function markSeen(recent: Alert[], id: number): Alert[] {
  return recent.map((a) => (a.id === id ? { ...a, acknowledged: true } : a));
}

export function addCritical(critical: Critical, alert: Alert): Critical {
  if (!isOpenCritical(alert) || critical.alerts.some((a) => a.id === alert.id)) return critical;
  return { total: critical.total + 1, alerts: [alert, ...critical.alerts] };
}

export function removeCritical(critical: Critical, id: number): Critical {
  const alerts = critical.alerts.filter((a) => a.id !== id);
  return alerts.length === critical.alerts.length ? critical : { total: critical.total - 1, alerts };
}

const FEW = 10;

/**
 * After an alert is seen: whether to ask the server again. Only it knows the new count if the alert could be one that
 * is counted but not loaded. And if only a few are left, more are loaded before the list looks empty.
 */
export function shouldReload({ total, alerts }: Critical, id: number): boolean {
  return total > alerts.length && (alerts.length <= FEW || alerts.every((a) => id < a.id));
}

// ---- what is shown ---------------------------------------------------------------------------------------------

/**
 * The open critical alerts to show. If the full list could not be loaded, those in the recent list are used too, so
 * that none of the known ones are hidden. Then, or if the app cannot reach the server, the count is not exact: there
 * may be more.
 */
export function criticalToShow({ status, value }: Loaded<Critical>, recent: Alert[], connected: boolean): Critical & { exact: boolean } {
  if (status === 'ready') return { ...value, exact: connected };
  const extra = recent.filter((a) => isOpenCritical(a) && !value.alerts.some((b) => b.id === a.id));
  const alerts = [...extra, ...value.alerts].sort((a, b) => b.id - a.id);
  return { alerts, total: Math.max(alerts.length, value.total), exact: false };
}

/** The recent alerts without the ones that are already shown as open critical alerts. */
export function otherAlerts(recent: Alert[]): Alert[] {
  return recent.filter((a) => !isOpenCritical(a));
}

// ---- loading ------------------------------------------------------------------------------------------------------

/** Loads pages until there are enough alerts, or no more. */
export async function loadCritical(getPage: (before: number | null, limit: number) => Promise<CriticalPage>, wanted: number): Promise<Critical> {
  const found = new Map<number, Alert>();
  let before: number | null = null;
  for (;;) {
    const size = found.size;
    const page = await getPage(before, Math.min(MOST_AT_ONCE, wanted - size));
    for (const alert of page.alerts) found.set(alert.id, alert);
    before = page.next_before;
    if (before === null || found.size >= wanted || found.size === size) {
      return { total: Math.max(page.total, found.size), alerts: [...found.values()] };
    }
  }
}

export interface Loaded<T> {
  status: 'loading' | 'ready' | 'failed';
  error: string | null;
  /** Kept if loading fails, so what is known stays visible. */
  value: T;
}

/**
 * A list that is loaded from the server, and also changed by live messages. A change that arrives during a request is
 * made again on its answer, because the server may have answered before the change. There is only one request at a
 * time. Asking for more during it makes one more afterwards.
 */
export class LiveList<T> {
  #load: () => Promise<T>;
  #set: (change: (old: Loaded<T>) => Loaded<T>) => void;
  #changes: ((value: T) => T)[] = [];
  #running: Promise<void> | null = null;
  #again = false;
  #stopped = false;

  constructor(load: () => Promise<T>, set: (change: (old: Loaded<T>) => Loaded<T>) => void) {
    this.#load = load;
    this.#set = set;
  }

  /** A live message changed something. */
  change(change: (value: T) => T): void {
    if (this.#stopped) return;
    if (this.#running) this.#changes.push(change);
    this.#set((old) => ({ ...old, value: change(old.value) }));
  }

  /** Finishes when there is an answer, or a failure, to a request made after this call. */
  refresh(): Promise<void> {
    if (this.#stopped) return Promise.resolve();
    if (this.#running) {
      this.#again = true;
      return this.#running;
    }
    this.#running = this.#run().finally(() => {
      this.#running = null;
    });
    return this.#running;
  }

  /** Nothing changes after this, even if an answer arrives late. */
  stop(): void {
    this.#stopped = true;
  }

  async #run(): Promise<void> {
    do {
      this.#again = false;
      this.#changes = [];
      try {
        const answer: T = await this.#load();
        if (this.#stopped) return;
        let value: T = answer;
        for (const change of this.#changes) value = change(value);
        this.#set(() => ({ status: 'ready', error: null, value }));
      } catch (e) {
        if (this.#stopped) return;
        const error = e instanceof Error ? e.message : 'Something went wrong.';
        this.#set((old) => ({ ...old, status: 'failed', error }));
      }
    } while (this.#again);
  }
}
