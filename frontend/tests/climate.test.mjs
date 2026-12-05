// What the app says about separate climate readings, and about mold. Run with:  npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { assumeOld, liveNote, readingNote, viewMold, viewReading } from '../src/lib/freshness.ts';

const reading = (extra = {}) => ({
  sensor: 'temperature', value: 24.1, unit: 'C', last_updated: 'x', age_seconds: 4, status: 'fresh', fresh_seconds: 60, problem: null, ...extra,
});
const view = (extra = {}, elapsed = 0, connected = true) => viewReading(reading(extra), elapsed, connected);

// ---- labels -----------------------------------------------------------------------------------------------

test('live readings share one label, with the age of the oldest one', () => {
  const ages = (...list) => liveNote(list.map((age_seconds) => view({ age_seconds })));
  assert.deepEqual(ages(2, 5), { text: 'Live reading · Updated 5 seconds ago', tone: 'live' });
  assert.deepEqual(ages(5, 2, 0), { text: 'Live reading · Updated 5 seconds ago', tone: 'live' });
  assert.deepEqual(ages(0, 59.9), { text: 'Live reading · Updated 59 seconds ago', tone: 'live' });
  assert.deepEqual(ages(0), { text: 'Live reading · Updated just now', tone: 'live' });
  assert.equal(liveNote([]), null);
});

test('readings never share a live label if one of them is not live', () => {
  for (const other of [{ status: 'stale', age_seconds: 180 }, { status: 'invalid' }, { status: 'unknown_time', age_seconds: null }, { status: 'missing', value: null, age_seconds: null }, { status: 'disconnected', problem: 'board_offline' }]) {
    assert.equal(liveNote([view(), view(other)]), null, other.status);
    assert.equal(liveNote([view(other), view()]), null, other.status);
  }
  assert.equal(liveNote([view({}, 0, false), view({}, 0, false)]), null, 'not connected');
  assert.ok(liveNote([view({ age_seconds: 50 }, 10), view({}, 10)]));
  assert.equal(liveNote([view({ age_seconds: 50 }, 10.1), view({}, 10.1)]), null, 'one became outdated with no new message');
});

test('each reading says what is true for itself', () => {
  assert.equal(readingNote(view({ age_seconds: 2 })).text, 'Live reading · Updated 2 seconds ago');
  assert.equal(readingNote(view({ age_seconds: 180, status: 'stale' })).text, 'Outdated reading · Last known value from 3 minutes ago');
});

// ---- mold ----------------------------------------------------------------------------------------------------

const air = (mold, { temperature = {}, humidity = {} } = {}) => ({
  readings: { temperature: reading(temperature), humidity: reading({ sensor: 'humidity', value: 80, ...humidity }) },
  mold: { damp_and_warm: true, measured_seconds: 130, needed_seconds: 120, ...mold },
});
const RISK = { status: 'risk', last_known: 'risk' };
const LOST = { status: 'unknown', last_known: 'risk', damp_and_warm: null, measured_seconds: 0 };
const OLD = { status: 'stale', age_seconds: 180 };

test('a mold risk is only current while both readings are', () => {
  const now = viewMold(air(RISK), 0, true);
  assert.deepEqual([now.level, now.title], ['risk', 'Mold risk']);
  assert.match(now.text, /^The air has been damp and warm for a while\./);
  for (const [elapsed, connected] of [[57, true], [0, false]]) {
    const old = viewMold(air(RISK), elapsed, connected);
    assert.deepEqual([old.level, old.title], ['last_risk', 'Last known mold risk'], `${elapsed} ${connected}`);
    assert.equal(old.text, 'There was a mold warning, but there are no current temperature and humidity readings. The app cannot tell if the risk has ended.');
  }
});

test('if one reading is not current, its name is given and the warning is kept', () => {
  const text = (...args) => viewMold(air(...args), 0, true);
  for (const problem of [OLD, { status: 'invalid' }, { status: 'missing', value: null, age_seconds: null }, { status: 'unknown_time', age_seconds: null }, { status: 'disconnected' }]) {
    assert.equal(text(LOST, { humidity: problem }).text, 'There was a mold warning, but there is no current humidity reading. The app cannot tell if the risk has ended.');
    assert.equal(text(LOST, { temperature: problem }).text, 'There was a mold warning, but there is no current temperature reading. The app cannot tell if the risk has ended.');
    assert.equal(text(LOST, { temperature: problem }).level, 'last_risk');
  }
  // The humidity became outdated before the next message from the server.
  assert.equal(viewMold(air(RISK, { humidity: { age_seconds: 58 } }), 3, true).level, 'last_risk');
});

test('after reconnecting, fresh readings from before are not enough', () => {
  const old = viewMold(air(LOST), 0, true);
  assert.deepEqual([old.level, old.text], ['last_risk', 'There was a mold warning, but new readings are needed first. The app cannot tell if the risk has ended.']);
});

test('after a gap, the app does not say that the air was damp during it', () => {
  const after = viewMold(air({ ...RISK, measured_seconds: 10 }), 0, true);
  assert.deepEqual([after.level, after.title], ['risk', 'Mold risk']);
  assert.equal(
    after.text,
    'The air is damp and warm, and an earlier mold warning has not ended. Some readings were missing, so the time is being measured again. Switch on the fan or open a window.',
  );
  assert.match(viewMold(air({ ...RISK, measured_seconds: 120 }), 0, true).text, /^The air has been damp/);
});

test('not being able to check is not the same as no risk', () => {
  for (const last_known of ['building', 'low']) {
    assert.deepEqual(viewMold(air({ status: last_known, last_known }), 0, true), { level: 'none', title: null, text: '' });
    for (const [mold, readings, elapsed, connected] of [
      [{ status: 'unknown', last_known }, { humidity: OLD }, 0, true],
      [{ status: last_known, last_known }, {}, 57, true],
      [{ status: last_known, last_known }, {}, 0, false],
      [{ status: 'unknown', last_known }, {}, 0, true],
      [{ status: 'something new', last_known }, {}, 0, true],
    ]) {
      assert.deepEqual(viewMold(air(mold, readings), elapsed, connected), { level: 'unknown', title: null, text: 'Mold risk cannot be checked now.' });
    }
  }
  const none = { status: 'missing', value: null, age_seconds: null };
  assert.equal(viewMold(air({ status: 'unknown', last_known: null }, { temperature: none, humidity: none }), 0, true).level, 'unknown');
});

test('older servers still work, and never give a current mold risk without fresh readings', () => {
  // Stage 2.2.1 does not say how long it measured. Earlier ones do not say how old anything is.
  const { damp_and_warm, measured_seconds, needed_seconds, ...mold } = air(RISK).mold;
  assert.match(viewMold({ ...air(RISK), mold }, 0, true).text, /^The air has been damp and warm for a while\./);
  const old = assumeOld({ env: { temp_c: 25, humidity: 80 }, soil: [], fire: {}, door: { locked: null }, actuators: {}, mold: { risk: true, building_seconds: 0 } });
  assert.equal(viewMold(old.environment, 0, true).level, 'last_risk');
});
