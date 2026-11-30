// How old a reading is, and what the app says about it. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ageText, alarmText, armedPill, assumeOld, doorPill, houseLink, readingNote, secondsBetween, viewReading, viewSafety } from '../src/lib/freshness.ts';

const reading = (extra = {}) => ({
  sensor: 'temperature', value: 24.1, unit: 'C', last_updated: 'x', age_seconds: 4, status: 'fresh', fresh_seconds: 60, problem: null, ...extra,
});
const missing = (extra = {}) => reading({ value: null, age_seconds: null, status: 'missing', ...extra });
const note = (r, elapsed = 0, connected = true) => readingNote(viewReading(r, elapsed, connected));

// ---- the age, and the server's limit ---------------------------------------------------------------------

test('a reading gets older by itself, and is outdated after the limit the server sent', () => {
  for (const [elapsed, status, age] of [[0, 'fresh', 4], [1, 'fresh', 5], [56, 'fresh', 60], [56.1, 'stale', 60.1], [3600, 'stale', 3604]]) {
    const view = viewReading(reading(), elapsed, true);
    assert.deepEqual([view.status, view.current], [status, status === 'fresh'], `after ${elapsed} s`);
    assert.ok(Math.abs(view.age - age) < 1e-9);
    assert.equal(view.value, 24.1, 'the last known value is kept');
  }
});

test('the limit is never decided in the app', () => {
  assert.equal(viewReading(reading({ fresh_seconds: 5 }), 1, true).status, 'fresh');
  assert.equal(viewReading(reading({ fresh_seconds: 5 }), 1.1, true).status, 'stale');
  assert.equal(viewReading(reading({ fresh_seconds: 900 }), 800, true).status, 'fresh');
});

test('waiting never makes a reading better', () => {
  for (const status of ['stale', 'missing', 'invalid', 'unknown_time', 'disconnected', 'something new']) {
    for (const elapsed of [0, 5, 1000]) {
      const view = viewReading(reading({ status }), elapsed, true);
      assert.deepEqual([view.status, view.current], [status, false]);
    }
  }
});

test('nothing is current while the app is not connected to the server', () => {
  for (const status of ['fresh', 'stale', 'unknown_time', 'invalid', 'disconnected']) {
    assert.deepEqual(viewReading(reading({ status }), 0, false), { value: 24.1, status: 'app_offline', age: 4, current: false });
  }
  assert.equal(viewReading(missing(), 0, false).current, false);
});

test('a reading whose age is not known is never current', () => {
  assert.equal(viewReading(reading({ age_seconds: null }), 0, true).current, false);
  assert.equal(viewReading(reading({ status: 'unknown_time', age_seconds: null }), 0, true).age, null);
});

test('a clock that is changed cannot make a reading look newer', () => {
  const from = { wall: 1_000_000, steady: 500 };
  assert.equal(secondsBetween(from, { wall: 1_010_000, steady: 10_500 }), 10);
  assert.equal(secondsBetween(from, { wall: 400_000, steady: 10_500 }), 10, 'set back: the steady clock counts');
  assert.equal(secondsBetween(from, { wall: 1_100_000, steady: 500 }), 100, 'asleep: the steady clock may have stopped');
  assert.equal(secondsBetween(from, { wall: 999_000, steady: 400 }), 0, 'never less than nothing');
});

test('ages are rounded down and easy to read', () => {
  assert.deepEqual(
    [0, 0.9, 1, 5.9, 59.9, 60, 125, 3599, 3600, 7300, 86400, 200000].map(ageText),
    ['just now', 'just now', '1 second ago', '5 seconds ago', '59 seconds ago', '1 minute ago', '2 minutes ago', '59 minutes ago', '1 hour ago', '2 hours ago', '1 day ago', '2 days ago'],
  );
});

// ---- what is said about a reading ----------------------------------------------------------------------------

test('each kind of reading has a simple label', () => {
  assert.deepEqual(note(reading()), { text: 'Live reading · Updated 4 seconds ago', tone: 'live' });
  assert.deepEqual(note(reading({ age_seconds: 0 })), { text: 'Live reading · Updated just now', tone: 'live' });
  assert.deepEqual(note(reading(), 400), { text: 'Outdated reading · Last known value from 6 minutes ago', tone: 'warning' });
  assert.deepEqual(note(reading({ status: 'unknown_time', age_seconds: null })), { text: 'Last known value · Time unknown', tone: 'warning' });
  assert.deepEqual(note(reading({ status: 'invalid' })), { text: 'The newest reading was not valid · Last known value from 4 seconds ago', tone: 'warning' });
  assert.deepEqual(note(reading({ status: 'disconnected', problem: 'mqtt_disconnected' })), { text: 'Connection lost · Last known value from 4 seconds ago', tone: 'warning' });
  assert.deepEqual(note(reading({ status: 'disconnected', problem: 'board_offline' })), { text: 'Sensor board offline · Last known value from 4 seconds ago', tone: 'warning' });
  assert.deepEqual(note(reading(), 0, false), { text: 'Connection lost · Last known value from 4 seconds ago', tone: 'warning' });
  assert.deepEqual(note(reading({ status: 'unknown_time', age_seconds: null }), 0, false), { text: 'Connection lost · Last known value', tone: 'warning' });
});

test('a sensor with no value is unavailable, with the reason', () => {
  assert.deepEqual(note(missing()), { text: 'Sensor unavailable · No reading received', tone: 'warning' });
  assert.deepEqual(note(missing({ status: 'invalid' })), { text: 'Sensor unavailable · The reading was not valid', tone: 'warning' });
  assert.deepEqual(note(missing({ problem: 'mqtt_disconnected' })), { text: 'Sensor unavailable · Connection lost', tone: 'warning' });
  assert.deepEqual(note(missing({ problem: 'board_offline' })), { text: 'Sensor unavailable · Sensor board offline', tone: 'warning' });
  assert.deepEqual(note(missing(), 0, false), { text: 'Sensor unavailable · Connection lost', tone: 'warning' });
});

test('zero is a real value', () => {
  assert.deepEqual(note(reading({ value: 0 })).tone, 'live');
  assert.equal(viewReading(reading({ value: 0 }), 0, true).value, 0);
  for (const value of [0, false]) {
    assert.deepEqual(note(reading({ value }), 400), { text: 'Outdated reading · Last known value from 6 minutes ago', tone: 'warning' });
    assert.match(note(reading({ value }), 0, false).text, /^Connection lost · Last known value/);
  }
});

test('only a current reading has the live label', () => {
  for (const status of ['fresh', 'stale', 'missing', 'invalid', 'unknown_time', 'disconnected', 'something new']) {
    for (const value of [null, 0, 5]) {
      for (const connected of [true, false]) {
        for (const elapsed of [0, 1000]) {
          const view = viewReading(reading({ status, value }), elapsed, connected);
          assert.equal(readingNote(view).tone === 'live', view.current);
          assert.equal(view.current, status === 'fresh' && value !== null && connected && elapsed === 0);
        }
      }
    }
  }
});

// ---- fire and gas ------------------------------------------------------------------------------------------------

const fire = (flame = {}, gas = {}) => ({
  status: 'ignored by the app',
  flame: reading({ sensor: 'flame', value: false, unit: null, danger: false, ...flame }),
  gas: reading({ sensor: 'gas', value: 8, unit: 'out of 100', danger: false, ...gas }),
  gas_limit: 60,
});
const FLAME = { value: true, danger: true };
const GAS = { value: 85, danger: true };

test('danger is clear now, and stays clear when it is old or the connection is lost', () => {
  const now = viewSafety(fire(FLAME), 0, true);
  assert.deepEqual([now.level, now.title], ['danger', 'Danger: flame detected']);
  assert.equal(viewSafety(fire({}, GAS), 0, true).title, 'Danger: high gas level');
  assert.equal(viewSafety(fire(FLAME, GAS), 0, true).title, 'Danger: flame detected and high gas level');
  for (const [elapsed, connected, extra] of [[1000, true, {}], [0, false, {}], [0, true, { status: 'disconnected' }], [0, true, { status: 'invalid' }], [0, true, { status: 'unknown_time', age_seconds: null }]]) {
    const old = viewSafety(fire({ ...FLAME, ...extra }), elapsed, connected);
    assert.deepEqual([old.level, old.title], ['last_danger', 'Last known danger: flame detected']);
    assert.match(old.text, /Treat it as a real danger/);
  }
});

test('a new danger is not hidden by an old one, or an old one by a new normal reading', () => {
  const mixed = viewSafety(fire({ ...FLAME, status: 'stale', age_seconds: 900 }, GAS), 0, true);
  assert.deepEqual([mixed.level, mixed.title], ['danger', 'Danger: high gas level. Last known danger: flame detected']);
  assert.equal(viewSafety(fire({ ...FLAME, status: 'stale', age_seconds: 900 }), 0, true).level, 'last_danger');
});

test('missing or old information is never called clear', () => {
  const none = { value: null, danger: null, status: 'missing', age_seconds: null };
  assert.deepEqual([viewSafety(fire(none, none), 0, true).level, viewSafety(fire(none, none), 0, true).title], ['unknown', 'Fire and gas cannot be checked now']);
  assert.equal(viewSafety(fire({}, none), 0, true).title, 'Gas cannot be checked now');
  assert.equal(viewSafety(fire(none), 0, true).title, 'Fire cannot be checked now');
  assert.equal(viewSafety(fire(), 57, true).level, 'unknown', 'outdated without a new message');
  assert.equal(viewSafety(fire(), 0, false).level, 'unknown');
  for (const status of ['stale', 'invalid', 'unknown_time', 'disconnected', 'something new']) {
    assert.equal(viewSafety(fire({ status }), 0, true).level, 'unknown', status);
  }
});

test('even clear readings are not a promise', () => {
  const clear = viewSafety(fire(), 0, true);
  assert.deepEqual([clear.level, clear.title], ['clear', null]);
  assert.equal(clear.text, 'No danger in the latest readings. This does not prove that the house is safe.');
});

// ---- the door, security, the connection and the alarm ---------------------------------------------------------------

const door = (extra = {}) => ({ state: 'locked', status: 'reported', last_reported: 'x', age_seconds: 5, problem: null, board: 'door', pending_command: null, ...extra });

test('a door that has not changed for days is still current, but only a confirmed one is green', () => {
  assert.deepEqual(doorPill(door({ age_seconds: 5 * 86400 }), true), { text: 'Locked', tone: 'good' });
  assert.deepEqual(doorPill(door({ state: 'unlocked' }), true), { text: 'Unlocked', tone: 'warning' });
  for (const status of ['stale', 'unknown_time', 'disconnected', 'invalid', 'something new']) {
    assert.deepEqual(doorPill(door({ status }), true), { text: 'Last known: locked', tone: 'muted' });
    assert.deepEqual(doorPill(door({ status, state: 'unlocked' }), true), { text: 'Last known: unlocked', tone: 'warning' });
  }
  assert.deepEqual(doorPill(door(), false), { text: 'Last known: locked', tone: 'muted' });
  assert.deepEqual(doorPill(door({ state: null, status: 'unknown' }), true), { text: 'Unknown', tone: 'muted' });
});

test('armed is only green while the house can be watched', () => {
  assert.deepEqual(armedPill(true, 'connected'), { text: 'Armed', tone: 'good' });
  assert.deepEqual(armedPill(false, 'connected'), { text: 'Disarmed', tone: 'muted' });
  assert.deepEqual(armedPill(true, 'house_lost'), { text: 'Armed, but the house is not connected', tone: 'warning' });
  assert.deepEqual(armedPill(true, 'app_lost'), { text: 'Last known: armed', tone: 'warning' });
  assert.deepEqual(armedPill(false, 'app_lost'), { text: 'Last known: disarmed', tone: 'muted' });
  assert.equal(armedPill(true, 'unknown').tone, 'warning');
  assert.deepEqual(armedPill(undefined, 'connected'), { text: 'Unknown', tone: 'muted' });
});

test('the connection to the server and to the house are separate', () => {
  const live = (status) => ({ connectivity: { mqtt: { status } } });
  assert.equal(houseLink(live('connected'), true), 'connected');
  assert.equal(houseLink(live('disconnected'), true), 'house_lost');
  assert.equal(houseLink(live('connected'), false), 'app_lost');
  assert.equal(houseLink(null, false), 'app_lost');
  assert.equal(houseLink(null, true), 'unknown');
  assert.equal(houseLink(live('unknown'), true), 'unknown');
});

test('the alarm text separates a sent command, a report and what cannot be known', () => {
  const alarm = (extra = {}) => ({ device: 'buzzer', ...door({ state: 'on' }), ...extra });
  assert.equal(alarmText(alarm(), 10, true), 'Last reported as on 15 seconds ago.');
  assert.equal(alarmText(alarm({ state: 'off', age_seconds: 5 * 86400 }), 0, true), 'Last reported as off 5 days ago.');
  assert.equal(
    alarmText(alarm({ pending_command: { action: 'off', sent_at: 'x', age_seconds: 2 } }), 1, true),
    'Last reported as on 6 seconds ago. A command to turn it off was sent 3 seconds ago, but it is not confirmed yet.',
  );
  assert.equal(alarmText(alarm({ state: null, status: 'unknown', age_seconds: null }), 0, true), 'The alarm has not reported its state.');
  assert.equal(alarmText(alarm({ status: 'unknown_time', age_seconds: null }), 0, true), 'Last reported as on, but this cannot be confirmed now.');
  assert.equal(alarmText(alarm({ status: 'disconnected' }), 0, true), 'Last reported as on 5 seconds ago, but this cannot be confirmed now.');
  assert.equal(alarmText(alarm(), 0, false), 'Last reported as on 5 seconds ago, but this cannot be confirmed now.');
  for (const text of [alarmText(alarm({ state: 'off' }), 0, true)]) assert.doesNotMatch(text, /silent|stopped|silenced/);
});

// ---- a server that is too old to say how old things are -----------------------------------------------------------------

test('an older server never gives a live reading or a green state', () => {
  const old = assumeOld({
    env: { temp_c: 24, humidity: 50, ts: 1 }, soil: [{ id: 2, moisture_pct: 10 }], fire: { flame: false, gas_level: 0 }, door: { locked: true },
    actuators: { buzzer: true, fan: false }, armed: true, nodes: {}, people: [], mold: { risk: true, building_seconds: 0 }, last_camera: null, ts: 1,
  });
  const { temperature, humidity, air_quality: air } = old.environment.readings;
  for (const r of [temperature, humidity, old.plants.plants[0]]) {
    assert.deepEqual(note(r), { text: 'Last known value · Time unknown', tone: 'warning' });
  }
  assert.equal(air.value, null);
  assert.equal(viewSafety(old.fire_and_gas, 0, true).level, 'unknown', 'its "no flame" and 0 can mean that a sensor is missing');
  assert.deepEqual([old.fire_and_gas.flame.value, old.fire_and_gas.gas.value], [null, null]);
  assert.equal(doorPill(old.door, true).tone, 'muted');
  assert.equal(houseLink(old, true), 'unknown');
  assert.deepEqual([old.environment.mold.status, old.environment.mold.last_known], ['unknown', 'risk']);
  assert.equal(alarmText(old.devices.buzzer, 0, true), 'Last reported as on, but this cannot be confirmed now.');
  const burning = assumeOld({ env: {}, soil: [], fire: { flame: true }, door: { locked: null }, actuators: {}, mold: { risk: false } });
  assert.equal(viewSafety(burning.fire_and_gas, 0, true).level, 'last_danger', 'a flame is always shown');
});
