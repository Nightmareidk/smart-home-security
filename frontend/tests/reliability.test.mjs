// Danger saved before a restart, and switches whose state is not confirmed. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { alarmText, deviceHint, houseLink, houseProblem, readingNote, viewReading, viewSafety } from '../src/lib/freshness.ts';

const reading = (extra = {}) => ({
  sensor: 'flame', value: true, unit: null, last_updated: 'x', age_seconds: 7200, status: 'restored', fresh_seconds: 60, problem: null, ...extra,
});

test('a danger saved before a restart is a last known danger, never a live one', () => {
  const fire = { flame: { ...reading(), danger: true }, gas: { ...reading({ sensor: 'gas', value: 8, status: 'fresh', age_seconds: 1 }), danger: false }, gas_limit: 60 };
  for (const [elapsed, connected] of [[0, true], [0, false], [5000, true]]) {
    const view = viewSafety(fire, elapsed, connected);
    assert.deepEqual([view.level, view.title], ['last_danger', 'Last known danger: flame detected']);
    assert.equal(view.flame.current, false);
  }
  assert.deepEqual(readingNote(viewReading(reading(), 0, true)), { text: 'Saved before the server restarted · Last known value from 2 hours ago', tone: 'warning' });
  assert.deepEqual(readingNote(viewReading(reading({ age_seconds: null }), 0, true)), { text: 'Saved before the server restarted · Last known value', tone: 'warning' });
  assert.match(readingNote(viewReading(reading(), 0, false)).text, /^Connection lost · /);
  for (const problem of ['board_offline', 'mqtt_disconnected']) {
    assert.match(readingNote(viewReading(reading({ problem }), 0, true)).text, /^Saved before the server restarted · /, problem);
  }
});

const device = (extra = {}) => ({ state: 'off', status: 'reported', last_reported: 'x', age_seconds: 5, problem: null, board: 'plant', pending_command: null, ...extra });

test('a switch only needs no hint when its state is confirmed', () => {
  assert.equal(deviceHint(device(), true), null);
  assert.equal(deviceHint(device({ state: 'on', age_seconds: 5 * 86400 }), true), null, 'devices only report changes, so age alone is fine');
});

test('every other switch says that it is not confirmed', () => {
  for (const status of ['stale', 'unknown_time', 'disconnected', 'invalid', 'something new']) {
    assert.equal(deviceHint(device({ status }), true), 'Last known: off · Not confirmed', status);
  }
  assert.equal(deviceHint(device(), false), 'Last known: off · Not confirmed');
  assert.equal(deviceHint(device({ state: null, status: 'unknown' }), true), 'State unknown');
  assert.equal(deviceHint(undefined, true), 'State unknown');
  const waiting = device({ pending_command: { action: 'on', sent_at: 'x', age_seconds: 2 } });
  assert.equal(deviceHint(waiting, true), 'Command to turn it on sent · Not confirmed yet');
  assert.equal(deviceHint(waiting, false), 'Command to turn it on sent · Not confirmed yet');
});

// ---- Stage 2.2.4: what the broker refused ----------------------------------------------------------------------

test('a command that the broker refused is never shown as waiting or as done', () => {
  const refused = device({ refused_command: { action: 'on', sent_at: 'x', age_seconds: 3 } });
  assert.equal(deviceHint(refused, true), 'The broker refused the last command · Not confirmed');
  assert.equal(deviceHint({ ...refused, status: 'stale' }, true), 'The broker refused the last command · Not confirmed');
  assert.equal(deviceHint(device({ refused_command: null }), true), null, 'an older server sends null or nothing');
  const alarm = { ...device({ state: 'on' }), refused_command: { action: 'off', sent_at: 'x', age_seconds: 2 } };
  assert.equal(alarmText(alarm, 1, true), 'Last reported as on 6 seconds ago. The message broker refused the last command to turn it off, so it never reached the alarm.');
});

test('a refused login is explained, and still never looks connected', () => {
  assert.equal(houseLink({ connectivity: { mqtt: { status: 'disconnected', refused: 'Not authorized' } } }, true), 'house_lost');
  assert.equal(houseProblem({ connectivity: { mqtt: { status: 'disconnected', refused: 'Not authorized' } } }), 'The message broker refused the server\'s login, so the server cannot reach the house.');
  assert.equal(houseProblem({ connectivity: { mqtt: { status: 'disconnected', refused: null } } }), 'The server cannot reach the house.');
  assert.equal(houseProblem({ connectivity: { mqtt: { status: 'disconnected' } } }), 'The server cannot reach the house.');
});
