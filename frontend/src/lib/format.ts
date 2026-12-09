export function timeAgo(tsSeconds: number, nowMs: number = Date.now()): string {
  const s = Math.max(0, Math.round(nowMs / 1000 - tsSeconds));
  if (s < 10) return 'just now';
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// These all use the phone's own time zone.

/** For example "29 Nov". */
export function dayMonth(tsSeconds: number): string {
  const d = new Date(tsSeconds * 1000);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** For example "17:05". */
export function clock(tsSeconds: number): string {
  const d = new Date(tsSeconds * 1000);
  const two = (n: number) => String(n).padStart(2, '0');
  return `${two(d.getHours())}:${two(d.getMinutes())}`;
}

/** When a saved conversation was last used, in the phone's own time (Stage 2.5 fix: toLocaleString and toTimeString
 * gave UTC on the Android phone). "just now", "12 min ago", "today 08:55", "yesterday 21:10" or "29 Nov, 17:05". */
export function lastUsed(tsSeconds: number, nowMs: number = Date.now()): string {
  const age = nowMs / 1000 - tsSeconds;
  if (age < 60) return 'just now';
  if (age < 3600) return `${Math.floor(age / 60)} min ago`;
  const day = (ms: number) => {
    const d = new Date(ms);
    return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  };
  if (day(tsSeconds * 1000) === day(nowMs)) return `today ${clock(tsSeconds)}`;
  if (day(tsSeconds * 1000) === day(nowMs - 86_400_000)) return `yesterday ${clock(tsSeconds)}`;
  return dateTime(tsSeconds);
}

/** For example "29 Nov, 17:05". */
export function dateTime(tsSeconds: number): string {
  return `${dayMonth(tsSeconds)}, ${clock(tsSeconds)}`;
}

/** For example "29 Nov, 17:15 to 17:30", or both dates if they are different. */
export function timeSpan(from: number, to: number): string {
  if (dateTime(from) === dateTime(to)) return dateTime(from); // less than a minute
  return `${dateTime(from)} to ${dayMonth(from) === dayMonth(to) ? clock(to) : dateTime(to)}`;
}

/** The same, to use in a sentence: "between 17:15 and 17:30 on 29 Nov". */
export function between(from: number, to: number): string {
  if (dateTime(from) === dateTime(to)) return `around ${clock(from)} on ${dayMonth(from)}`;
  if (dayMonth(from) === dayMonth(to)) return `between ${clock(from)} and ${clock(to)} on ${dayMonth(from)}`;
  return `between ${clock(from)} on ${dayMonth(from)} and ${clock(to)} on ${dayMonth(to)}`;
}

/** A length of time, for example "10 min", "1 h 30 min" or "1 day 3 h". */
export function duration(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 24 * 60) {
    const rest = minutes % 60;
    return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ''}`;
  }
  const hours = Math.round(minutes / 60);
  const days = Math.floor(hours / 24);
  const rest = hours % 24;
  return `${days} ${days === 1 ? 'day' : 'days'}${rest ? ` ${rest} h` : ''}`;
}

export function num(value: number | undefined | null, digits = 0): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '–';
}

export const ALERT_TITLE: Record<string, string> = {
  mold_risk: 'Mold risk',
  fire: 'Fire',
  intrusion: 'Intruder',
  unknown_person: 'Unknown person',
  plant_dry: 'Thirsty plant',
  door_failed_attempts: 'Door attempts',
  node_offline: 'Board offline',
};
