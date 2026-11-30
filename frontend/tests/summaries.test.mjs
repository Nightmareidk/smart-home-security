// The sentences on the Overview cards. Run with:  npm test
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { between, timeSpan } from '../src/lib/format.ts';
import { sensorInfo } from '../src/lib/sensors.ts';
import { periodName, readingCount, summarise, valueText } from '../src/lib/summaries.ts';

before(() => {
  process.env.TZ = 'Europe/Istanbul'; // 3 hours ahead of UTC
});

const utc = (text) => Date.parse(text) / 1000;
const START = utc('2026-11-28T21:00:00Z'); // midnight at the start of 29 November in Turkey
const HOUR = 3600;

const point = (hours, min, avg, max, count = 90) => ({ ts: START + hours * HOUR, min, avg, max, count });

/** A 24-hour period with a few 15-minute buckets. Statistics are worked out from the points. */
function about(metric, points) {
  const count = points.reduce((n, p) => n + p.count, 0);
  const stats = points.length
    ? {
        min: Math.min(...points.map((p) => p.min)),
        max: Math.max(...points.map((p) => p.max)),
        avg: points.reduce((sum, p) => sum + p.avg * p.count, 0) / count,
        count,
        first_ts: points[0].ts,
        last_ts: points.at(-1).ts,
      }
    : null;
  return summarise(sensorInfo(metric), { metric, points, stats }, { range: '24h', start: START, end: START + 24 * HOUR, bucket_seconds: 900, series: [] });
}

// ---- temperature and air quality: how far the values ranged -------------------------------------

test('temperature says how far it ranged, with the real values', () => {
  assert.equal(about('temp_c', [point(5, 21.3, 22, 23), point(17, 25, 26, 26.7)]), 'Temperature ranged from 21.3°C to 26.7°C during this period.');
  assert.equal(about('temp_c', [point(5, -4.25, -2, -1), point(6, 0, 0.5, 1.04)]), 'Temperature ranged from -4.3°C to 1.0°C during this period.');
});

test('air quality gives the score out of 100, and never says what a score means for health', () => {
  const text = about('iaq', [point(5, 71, 80, 85), point(6, 80, 85, 89)]);
  assert.equal(text, 'The score ranged from 71.0 to 89.0 out of 100 during this period.');
  for (const low of [0, 20, 50, 80, 100]) {
    assert.doesNotMatch(about('iaq', [point(5, low, low, low), point(6, low, low, low)]), /good|bad|poor|excellent|healthy|danger|safe/i);
  }
});

// ---- humidity and soil: when the values were highest and lowest --------------------------------------

test('humidity says when it was highest and lowest, as times between two clock times', () => {
  assert.equal(
    about('humidity', [point(5, 43, 44, 45), point(6, 50, 51, 52), point(17.25, 70, 75, 77)]),
    'Humidity was highest between 17:15 and 17:30 and lowest between 05:00 and 05:15 on 29 Nov.',
  );
});

test('each time has its own date when they are not all on the same day', () => {
  assert.equal(
    about('humidity', [point(5, 43, 44, 45), point(6, 50, 51, 52), point(23.75, 70, 75, 77)]),
    'Humidity was highest between 23:45 on 29 Nov and 00:00 on 30 Nov. It was lowest between 05:00 and 05:15 on 29 Nov.',
  );
});

test('each plant is described by its soil moisture, and nothing is said about watering', () => {
  const text = about('soil_2', [point(1, 16, 16, 16), point(2, 60, 60, 60)]);
  assert.equal(text, 'Soil moisture was highest between 02:00 and 02:15 and lowest between 01:00 and 01:15 on 29 Nov.');
  assert.doesNotMatch(text, /water|dry|thirsty|needs|rain/i);
});

test('humidity never mentions mold', () => {
  assert.doesNotMatch(about('humidity', [point(5, 80, 85, 90), point(6, 95, 97, 99)]), /mou?ld|damp|risk/i);
});

test('neighbouring buckets with the same highest value are joined into one time', () => {
  assert.equal(
    about('soil_1', [point(1, 20, 20, 20), point(2, 60, 60, 60), point(2.25, 60, 60, 60), point(2.5, 59, 60, 60), point(2.75, 50, 55, 58)]),
    'Soil moisture was highest between 02:00 and 02:45 and lowest between 01:00 and 01:15 on 29 Nov.',
  );
});

test('if the highest or lowest value happened at separate times, no single time is chosen', () => {
  assert.equal(
    about('humidity', [point(1, 40, 50, 60), point(2, 50, 55, 70), point(5, 45, 50, 70)]),
    'Humidity reached its highest level at different times. It was lowest between 01:00 and 01:15 on 29 Nov.',
  );
  assert.equal(
    about('humidity', [point(1, 40, 50, 80), point(2, 50, 55, 70), point(5, 40, 50, 70)]),
    'Humidity was highest between 01:00 and 01:15 on 29 Nov. It reached its lowest level at different times.',
  );
});

test('if neither has one clear time, the sentence gives the range, which is more useful', () => {
  assert.equal(
    about('humidity', [point(1, 43, 50, 77), point(2, 50, 55, 60), point(5, 43, 50, 77)]),
    'Humidity ranged from 43.0% to 77.0% during this period.',
  );
});

test('a gap between two equal highest values also counts as separate times', () => {
  // 02:00 and 02:30 are not neighbours: the bucket at 02:15 is missing.
  assert.match(about('humidity', [point(1, 40, 40, 40), point(2, 60, 60, 60), point(2.5, 60, 60, 60)]), /^Humidity reached its highest level at different times\./);
});

test('if the highest and lowest values are in the same bucket, it says so once', () => {
  assert.equal(
    about('humidity', [point(1, 10, 50, 90), point(2, 40, 50, 60)]),
    'Humidity had its highest and lowest readings between 01:00 and 01:15 on 29 Nov.',
  );
});

test('times that only differ by seconds look the same, so they are only said once', () => {
  // The period ends 20 s into the bucket at 01:00. The highest value is in the bucket from 00:59 to 01:00. The
  // lowest is in that bucket and the next one, from 00:59 to 01:00:20, which people also see as 00:59 to 01:00.
  const points = [
    { ts: START + 58 * 60, min: 50, avg: 50, max: 50, count: 5 },
    { ts: START + 59 * 60, min: 20, avg: 50, max: 80, count: 5 },
    { ts: START + 60 * 60, min: 20, avg: 30, max: 40, count: 2 },
  ];
  const stats = { min: 20, max: 80, avg: 46, count: 12, first_ts: points[0].ts, last_ts: points[2].ts };
  const data = { range: '1h', start: START + 20, end: START + HOUR + 20, bucket_seconds: 60, series: [] };
  assert.equal(
    summarise(sensorInfo('soil_2'), { metric: 'soil_2', points, stats }, data),
    'Soil moisture had its highest and lowest readings between 00:59 and 01:00 on 29 Nov.',
  );
});

test('with only one bucket, humidity says how far it ranged instead of repeating one time', () => {
  assert.equal(about('humidity', [point(1, 40, 50, 60)]), 'Humidity ranged from 40.0% to 60.0% during this period.');
});

// ---- values that did not change, zeros and single readings ---------------------------------------------

test('values that never changed are described as staying the same, including zero', () => {
  assert.equal(about('temp_c', [point(1, 24, 24, 24), point(2, 24, 24, 24)]), 'Temperature was 24.0°C in every saved reading.');
  assert.equal(about('soil_1', [point(1, 0, 0, 0), point(2, 0, 0, 0)]), 'Soil moisture was 0.0% in every saved reading.');
  assert.equal(about('iaq', [point(1, 0, 0, 0), point(2, 0, 0, 0)]), 'The score was 0.0 out of 100 in every saved reading.');
});

test('changes too small to show are not described as a range between two equal numbers', () => {
  assert.equal(about('temp_c', [point(1, 23.96, 24, 24.02), point(2, 24, 24, 24.04)]), 'Temperature stayed close to 24.0°C in the saved readings.');
  assert.equal(about('humidity', [point(1, 49.96, 50, 50.04), point(2, 50, 50, 50)]), 'Humidity stayed close to 50.0% in the saved readings.');
});

test('a single reading is called a single reading', () => {
  assert.equal(about('temp_c', [point(1, 21.5, 21.5, 21.5, 1)]), 'There is only one saved reading: 21.5°C.');
  assert.equal(about('iaq', [point(1, 0, 0, 0, 1)]), 'There is only one saved reading: 0.0 out of 100.');
});

test('with no readings there is no sentence, so nothing can be made up', () => {
  assert.equal(about('temp_c', []), null);
});

// ---- small pieces of text ---------------------------------------------------------------------------------

test('sensors have the right names, units and scales, and unknown names are ignored', () => {
  assert.deepEqual(['temp_c', 'humidity', 'iaq', 'soil_0', 'soil_12'].map((m) => sensorInfo(m).name), ['Temperature', 'Humidity', 'Air quality', 'Plant 0', 'Plant 12']);
  assert.deepEqual(['temp_c', 'humidity', 'iaq', 'soil_1'].map((m) => sensorInfo(m).scale), ['auto', 'fixed', 'fixed', 'fixed']);
  assert.equal(new Set(['temp_c', 'humidity', 'iaq', 'soil_1'].map((m) => sensorInfo(m).color)).size, 4);
  assert.equal(new Set(['temp_c', 'humidity', 'iaq', 'soil_1'].map((m) => sensorInfo(m).icon)).size, 4);
  assert.equal(sensorInfo('soil_1').color, sensorInfo('soil_2').color);
  for (const unknown of ['soil_', 'soil_x', 'gas_level', 'toString', 'constructor', '']) assert.equal(sensorInfo(unknown), null, unknown);
});

test('values have one decimal place and their unit', () => {
  assert.deepEqual(['temp_c', 'humidity', 'iaq', 'soil_1'].map((m) => valueText(0, sensorInfo(m))), ['0.0°C', '0.0%', '0.0 out of 100', '0.0%']);
});

test('reading counts and periods are easy to read', () => {
  assert.deepEqual([1, 2, 57_540].map(readingCount), ['1 reading', '2 readings', '57,540 readings']);
  assert.deepEqual(['1h', '24h', '7d'].map(periodName), ['1-hour', '24-hour', '7-day']);
});

test('lengths of time name the day, or both days when they cross midnight', () => {
  const at = (hours) => START + hours * HOUR;
  assert.equal(timeSpan(at(17.25), at(17.5)), '29 Nov, 17:15 to 17:30');
  assert.equal(timeSpan(at(23), at(25)), '29 Nov, 23:00 to 30 Nov, 01:00');
  assert.equal(between(at(17.25), at(17.5)), 'between 17:15 and 17:30 on 29 Nov');
  assert.equal(between(at(22), at(24)), 'between 22:00 on 29 Nov and 00:00 on 30 Nov');
});

test('less than a minute is given as one time, not as "17:15 to 17:15"', () => {
  const at = START + 17.25 * HOUR;
  assert.equal(timeSpan(at, at + 30), '29 Nov, 17:15');
  assert.equal(between(at, at + 30), 'around 17:15 on 29 Nov');
});
