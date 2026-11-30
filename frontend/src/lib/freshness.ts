// How old things are, and what the app says about them. Tested in tests/freshness.test.mjs.
//
// The server decides if a reading is fresh, with the same rules as JARVIS (see docs/HOUSE_TOOLS.md). It also sends the
// age of each reading and its limit. The app only adds the time since that message arrived, so a reading becomes
// outdated by itself, even if no new message comes. The limit is never written here.
import type { DeviceReport, FireAndGas, HomeSnapshot, LiveStatus, Reading } from './types';

// ---- time -----------------------------------------------------------------------------------------------

/** A moment on two of this device's clocks, in milliseconds. */
export interface Moment {
  wall: number;
  steady: number;
}

export function moment(): Moment {
  return { wall: Date.now(), steady: performance.now() };
}

/**
 * The wall clock can be changed, and the steady clock can stop while a phone sleeps. Whichever says that more time has
 * passed is used, so a mistake can make something look older, but never newer.
 */
export function secondsBetween(from: Moment, to: Moment): number {
  return Math.max(0, to.wall - from.wall, to.steady - from.steady) / 1000;
}

/** Rounded down, for example "5 seconds ago". */
export function ageText(seconds: number): string {
  for (const [size, unit] of [[86400, 'day'], [3600, 'hour'], [60, 'minute'], [1, 'second']] as const) {
    if (seconds >= size) {
      const n = Math.floor(seconds / size);
      return `${n} ${unit}${n === 1 ? '' : 's'} ago`;
    }
  }
  return 'just now';
}

// ---- sensor readings ------------------------------------------------------------------------------------------

export interface ReadingView<T extends number | boolean = number | boolean> {
  /** The last known value. Only `current` says if it is also the value now. */
  value: T | null;
  /** What the server said, or "app_offline" if the app cannot reach the server. */
  status: string;
  problem?: string | null;
  age: number | null;
  current: boolean;
}

/** A reading as it is now, `elapsed` seconds after the server sent it. */
export function viewReading<T extends number | boolean>(reading: Reading<T>, elapsed: number, connected: boolean): ReadingView<T> {
  const { value, problem } = reading;
  const age = reading.age_seconds === null ? null : reading.age_seconds + elapsed;
  if (!connected) return { value, status: 'app_offline', age, current: false };
  const outdated = reading.status === 'fresh' && age !== null && age > reading.fresh_seconds;
  const status = outdated ? 'stale' : reading.status;
  const view: ReadingView<T> = { value, status, age, current: status === 'fresh' && value !== null && age !== null };
  return problem ? { ...view, problem } : view;
}

export interface Note {
  text: string;
  tone: 'live' | 'warning';
}

export function readingNote({ value, status, problem, age, current }: ReadingView): Note {
  const warning = (text: string): Note => ({ text, tone: 'warning' });
  if (current && age !== null) return { text: `Live reading · Updated ${ageText(age)}`, tone: 'live' };

  const lost = status === 'app_offline' || problem === 'mqtt_disconnected' ? 'Connection lost' : problem === 'board_offline' ? 'Sensor board offline' : null;
  if (value === null) {
    return warning(`Sensor unavailable · ${lost ?? (status === 'invalid' ? 'The reading was not valid' : 'No reading received')}`);
  }
  const known = age === null ? 'Last known value' : `Last known value from ${ageText(age)}`;
  if (lost) return warning(`${lost} · ${known}`);
  if (status === 'stale') return warning(`Outdated reading · ${known}`);
  if (status === 'invalid') return warning(`The newest reading was not valid · ${known}`);
  return warning(age === null ? `${known} · Time unknown` : known);
}

// ---- fire and gas ------------------------------------------------------------------------------------------------

export interface SafetyView {
  /** "clear" only means that both sensors have a current reading with no danger. */
  level: 'danger' | 'last_danger' | 'unknown' | 'clear';
  title: string | null;
  text: string;
  flame: ReadingView<boolean>;
  gas: ReadingView<number>;
}

const CHECK = 'Check the house now. If you see fire or smell gas, leave and call emergency services.';

/** Any danger comes first. An old danger is still a danger, until a new reading from the same sensor shows otherwise. */
export function viewSafety(fire: FireAndGas, elapsed: number, connected: boolean): SafetyView {
  const flame = viewReading(fire.flame, elapsed, connected);
  const gas = viewReading(fire.gas, elapsed, connected);
  const dangers = [
    { name: 'flame detected', danger: fire.flame.danger === true, current: flame.current },
    { name: 'high gas level', danger: fire.gas.danger === true, current: gas.current },
  ].filter((sensor) => sensor.danger);
  const names = (current: boolean) => dangers.filter((sensor) => sensor.current === current).map((sensor) => sensor.name).join(' and ');
  const [now, before] = [names(true), names(false)];
  const views = { flame, gas };

  if (dangers.length) {
    const title = [now && `Danger: ${now}`, before && `Last known danger: ${before}`].filter(Boolean).join('. ');
    const old = before ? 'Treat it as a real danger until a new reading shows otherwise. ' : '';
    return { level: now ? 'danger' : 'last_danger', title, text: old + CHECK, ...views };
  }
  if (!flame.current || !gas.current) {
    const which = !flame.current && !gas.current ? 'Fire and gas' : flame.current ? 'Gas' : 'Fire';
    return { level: 'unknown', title: `${which} cannot be checked now`, text: 'The app cannot tell if there is a danger.', ...views };
  }
  return { level: 'clear', title: null, text: 'No danger in the latest readings. This does not prove that the house is safe.', ...views };
}

// ---- things that only report a change: their age alone never makes them outdated ----------------------------------------

export interface PillView {
  text: string;
  /** Only something confirmed is "good", which is green. */
  tone: 'good' | 'warning' | 'muted';
}

export function doorPill(door: DeviceReport, connected: boolean): PillView {
  if (door.state === null) return { text: 'Unknown', tone: 'muted' };
  const unlocked = door.state === 'unlocked';
  if (connected && door.status === 'reported') return { text: unlocked ? 'Unlocked' : 'Locked', tone: unlocked ? 'warning' : 'good' };
  return { text: `Last known: ${door.state}`, tone: unlocked ? 'warning' : 'muted' };
}

/** The app talks to the server, and the server talks to the house. Either connection can be lost. */
export type HouseLink = 'connected' | 'house_lost' | 'app_lost' | 'unknown';

export function houseLink(live: { connectivity: { mqtt: { status: string } } } | null, connected: boolean): HouseLink {
  if (!connected) return 'app_lost';
  const status = live?.connectivity.mqtt.status;
  return status === 'connected' ? 'connected' : status === 'disconnected' ? 'house_lost' : 'unknown';
}

export function armedPill(armed: boolean | undefined, link: HouseLink): PillView {
  if (armed === undefined) return { text: 'Unknown', tone: 'muted' };
  const text = armed ? 'Armed' : 'Disarmed';
  if (link === 'app_lost') return { text: `Last known: ${text.toLowerCase()}`, tone: armed ? 'warning' : 'muted' };
  if (!armed) return { text, tone: 'muted' };
  if (link === 'connected') return { text, tone: 'good' };
  return { text: link === 'house_lost' ? 'Armed, but the house is not connected' : 'Armed', tone: 'warning' };
}

/** Never says that the alarm is silent: a report cannot prove that. */
export function alarmText(alarm: DeviceReport, elapsed: number, connected: boolean): string {
  const when = (age: number | null) => (age === null ? '' : ` ${ageText(age + elapsed)}`);
  const sure = connected && alarm.status === 'reported';
  const report =
    alarm.state === null
      ? 'The alarm has not reported its state.'
      : `Last reported as ${alarm.state}${when(alarm.age_seconds)}${sure ? '' : ', but this cannot be confirmed now'}.`;
  const command = alarm.pending_command;
  return command ? `${report} A command to turn it ${command.action} was sent${when(command.age_seconds)}, but it is not confirmed yet.` : report;
}

// ---- an older server ----------------------------------------------------------------------------------------------------

/**
 * For a server that does not say how old things are. Nothing from it is current. It also sent "no flame" and a gas
 * level of 0 when a sensor was missing, so only a flame is used.
 */
export function assumeOld(snapshot: Pick<HomeSnapshot, 'env' | 'soil' | 'fire' | 'door' | 'actuators' | 'mold'>): LiveStatus {
  const reading = <T extends number | boolean>(sensor: string, unit: string | null, value: T | null | undefined): Reading<T> => ({
    sensor,
    unit,
    value: value ?? null,
    last_updated: null,
    age_seconds: null,
    status: value == null ? 'missing' : 'unknown_time',
    fresh_seconds: 0,
    problem: null,
  });
  const report = (state: string | null): DeviceReport => ({
    state,
    status: state === null ? 'unknown' : 'unknown_time',
    last_reported: null,
    age_seconds: null,
    problem: null,
    board: null,
    pending_command: null,
  });
  const { env, soil, fire, door, actuators, mold } = snapshot;
  const flame = fire.flame === true ? true : null;
  return {
    environment: {
      readings: {
        temperature: reading('temperature', 'C', env.temp_c),
        humidity: reading('humidity', '%', env.humidity),
        air_quality: reading('air_quality', 'out of 100', env.iaq),
        pressure: reading('pressure', 'hPa', env.pressure_hpa),
      },
      mold: { status: 'unknown', last_known: mold.risk ? 'risk' : null },
    },
    plants: {
      plants: soil.map((p) => ({ ...reading('soil_moisture', '%', p.moisture_pct), plant: p.id, below_dry_limit: null })),
      status: 'unknown_time',
      dry_limit: null,
      problem: null,
    },
    fire_and_gas: {
      flame: { ...reading('flame', null, flame), danger: flame },
      gas: { ...reading<number>('gas', 'out of 100', null), danger: null },
      gas_limit: null,
    },
    devices: Object.fromEntries(Object.entries(actuators).map(([name, on]) => [name, report(on == null ? null : on ? 'on' : 'off')])),
    door: report(door.locked === null ? null : door.locked ? 'locked' : 'unlocked'),
    connectivity: { mqtt: { status: 'unknown' } },
    heartbeat_seconds: null,
  };
}
