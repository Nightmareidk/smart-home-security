// The chart calculations. Run with:  npm test
// Uses only Node's built-in test runner. Expected values are worked out by hand.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { autoScale, findGaps, fixedScale, plotTime, PLOT_PADDING, shapes, splitRuns, timeTicks } from '../src/lib/chart.ts';
import { clock, dateTime, dayMonth, duration } from '../src/lib/format.ts';

const T0 = 1_800_000_000; // a whole number of 1-minute, 15-minute and 2-hour buckets
const point = (ts, avg, min = avg, max = avg) => ({ ts, min, max, avg, count: 1 });
const pointsAt = (...times) => times.map((ts) => point(ts, 50));

function inZone(zone, fn) {
  const before = process.env.TZ;
  process.env.TZ = zone;
  try {
    fn();
  } finally {
    if (before === undefined) delete process.env.TZ;
    else process.env.TZ = before;
  }
}
const utc = (text) => Date.parse(text) / 1000;

// ---- where a point goes -----------------------------------------------------------

test('a full bucket is drawn at its middle', () => {
  assert.equal(plotTime(T0, 900, T0 - 3600, T0 + 3600), T0 + 450);
});

test('a partial first or last bucket uses only the part inside the period', () => {
  // The period starts 30 s into the first 60 s bucket, so the part inside is 30 to 60 s: middle 45 s.
  assert.equal(plotTime(T0, 60, T0 + 30, T0 + 3630), T0 + 45);
  // It ends 20 s into the last bucket: the part inside is 0 to 20 s, so the middle is 10 s.
  assert.equal(plotTime(T0, 60, T0 - 3580, T0 + 20), T0 + 10);
  // A bucket that starts exactly when the period ends is still inside it.
  assert.equal(plotTime(T0, 60, T0 - 3600, T0), T0);
});

// ---- gaps ---------------------------------------------------------------------------

test('a missing bucket starts a new run, and buckets side by side stay together', () => {
  const runs = splitRuns(pointsAt(T0, T0 + 60, T0 + 180, T0 + 420, T0 + 480, T0 + 540), 60);
  assert.deepEqual(runs.map((r) => r.map((p) => p.ts - T0)), [[0, 60], [180], [420, 480, 540]]);
  assert.deepEqual(splitRuns([], 60), []);
});

test('gaps at the start, middle and end are found with their real times', () => {
  const gaps = findGaps(pointsAt(T0 + 120, T0 + 180, T0 + 360), 60, T0, T0 + 600);
  assert.deepEqual(gaps.map((g) => [g.from - T0, g.to - T0]), [[0, 120], [240, 360], [420, 600]]);
});

test('a part of a bucket with no reading yet at either end is not called a gap', () => {
  // The first bucket inside starts 59 s after the period does; the last one ended 59 s before it finishes.
  assert.deepEqual(findGaps(pointsAt(T0 + 60, T0 + 120), 60, T0 + 1, T0 + 239), []);
});

test('with no points there is one gap: the whole period', () => {
  assert.deepEqual(findGaps([], 60, T0, T0 + 3600), [{ from: T0, to: T0 + 3600 }]);
});

// ---- the value axis --------------------------------------------------------------------

test('the fixed scale is always 0 to 100', () => {
  assert.deepEqual(fixedScale(), { min: 0, max: 100, ticks: [0, 25, 50, 75, 100] });
});

test('the automatic scale covers the lowest min and highest max with space around them', () => {
  // 21.3 to 26.7 is 5.4 wide, plus 10% (0.54) on each side: 20.76 to 27.24. A quarter of that is 1.62, so steps of 2.
  assert.deepEqual(autoScale([point(T0, 24, 21.3, 25), point(T0 + 60, 25, 24, 26.7)]), { min: 20, max: 28, ticks: [20, 22, 24, 26, 28] });
});

test('the automatic scale gives a flat line space above and below', () => {
  assert.deepEqual(autoScale([point(T0, 24), point(T0 + 60, 24)]), { min: 23.5, max: 24.5, ticks: [23.5, 24, 24.5] });
});

test('the automatic scale works below zero, around zero, and for the full sensor range', () => {
  assert.deepEqual(autoScale([point(T0, 0)]), { min: -0.5, max: 0.5, ticks: [-0.5, 0, 0.5] });
  const cold = autoScale([point(T0, -8, -10, -5)]);
  assert.ok(cold.min < -10 && cold.max > -5 && cold.max < 0, JSON.stringify(cold));
  assert.deepEqual(autoScale([point(T0, 20, -40, 85)]), { min: -100, max: 100, ticks: [-100, -50, 0, 50, 100] });
});

test('every automatic scale has 3 to 6 evenly spaced labels, and no value touches its edges', () => {
  for (let low = -40; low <= 80; low += 3.7) {
    for (const width of [0, 0.1, 0.9, 1, 2.4, 5, 11.3, 40]) {
      const s = autoScale([point(T0, low, low, low + width)]);
      const steps = s.ticks.slice(1).map((t, i) => t - s.ticks[i]);
      const text = JSON.stringify({ low, width, s });
      assert.ok(s.min < low && s.max > low + width, text);
      assert.ok(s.ticks.length >= 3 && s.ticks.length <= 6, text);
      assert.ok(steps.every((x) => x === steps[0]) && s.ticks[0] === s.min && s.ticks.at(-1) === s.max, text);
    }
  }
});

// ---- the drawing ------------------------------------------------------------------------

const P = PLOT_PADDING;
// 100 px wide and 200 px high inside the padding, so positions are easy to work out.
const draw = (points, extra = {}) =>
  shapes({ points, start: T0, end: T0 + 1000, bucketSeconds: 100, scale: fixedScale(), width: 100 + 2 * P, height: 200 + 2 * P, ...extra });
const numbers = (d) => d.match(/-?\d+(\.\d+)?/g).map(Number);
const pairs = (d) => numbers(d).reduce((out, n, i) => (i % 2 ? out.at(-1).push(n) : out.push([n]), out), []);

test('points are placed by real time, and the band goes along the max and back along the min', () => {
  const { lines, bands, dots } = draw([point(T0, 50, 25, 75), point(T0 + 100, 100, 50, 100)]);
  assert.deepEqual(lines.map(pairs), [[[P + 5, P + 100], [P + 15, P + 0]]]);
  assert.deepEqual(bands.map(pairs), [[[P + 5, P + 50], [P + 15, P + 0], [P + 15, P + 100], [P + 5, P + 150]]]);
  assert.ok(bands[0].endsWith('Z') && !lines[0].includes('Z'));
  assert.deepEqual(dots, []);
});

test('a gap gives separate lines and bands, spaced by time and not by how many points there are', () => {
  const { lines, bands } = draw([point(T0, 50), point(T0 + 100, 50), point(T0 + 800, 50), point(T0 + 900, 50)]);
  assert.deepEqual(lines.map((l) => pairs(l).map(([x]) => x - P)), [[5, 15], [85, 95]]);
  assert.equal(bands.length, 2);
  assert.ok([...lines, ...bands].every((d) => d.match(/M/g).length === 1), 'one path must never jump over a gap');
});

test('a single bucket is a dot with its own range, as wide as the bucket', () => {
  const { lines, bands, dots } = draw([point(T0 + 400, 50, 25, 75)]);
  assert.deepEqual([lines, dots], [[], [{ x: P + 45, y: P + 100 }]]);
  assert.deepEqual(bands.map(pairs), [[[P + 40, P + 50], [P + 50, P + 50], [P + 50, P + 150], [P + 40, P + 150]]]);
});

test('a very short single bucket still has a range wide enough to see', () => {
  const [band] = draw([point(T0 + 1000, 50, 25, 75)]).bands.map(pairs);
  assert.equal(band[1][0] - band[0][0], 4);
});

test('single buckets between gaps are dots, and longer runs are still lines', () => {
  const { lines, dots } = draw([point(T0, 10), point(T0 + 200, 20), point(T0 + 500, 30), point(T0 + 600, 40)]);
  assert.deepEqual(dots.map((d) => d.x - P), [5, 25]);
  assert.equal(lines.length, 1);
});

test('a real zero is drawn on the bottom line, and 100 on the top line', () => {
  const [line] = draw([point(T0, 0), point(T0 + 100, 100), point(T0 + 200, 0)]).lines.map(pairs);
  assert.deepEqual(line.map(([, y]) => y - P), [200, 0, 200]);
});

test('a flat line stays flat', () => {
  const [line] = draw([point(T0, 24), point(T0 + 100, 24)], { scale: autoScale([point(T0, 24)]) }).lines.map(pairs);
  assert.deepEqual(line.map(([, y]) => y - P), [100, 100]);
});

test('no points means nothing is drawn', () => {
  assert.deepEqual(draw([]), { lines: [], bands: [], dots: [] });
});

test('nothing is drawn outside the period, even for partial first and last buckets', () => {
  const start = T0 + 70;
  const { lines, bands } = draw([0, 1, 2, 3, 4].map((i) => point(T0 + i * 100, 50, 0, 100)), { start, end: T0 + 410 });
  const xs = [...lines, ...bands].flatMap(pairs).map(([x]) => x);
  assert.ok(Math.min(...xs) > P && Math.max(...xs) < 100 + P);
  // The first bucket covers 70 to 100, so its middle is 85: 15 s into the 340 s period. 15 / 340 * 100 = 4.41.
  assert.equal(pairs(lines[0])[0][0], Math.round((P + (15 / 340) * 100) * 100) / 100);
});

// ---- the time axis -------------------------------------------------------------------------

const labels = (start, seconds, width) =>
  timeTicks(start, start + seconds, width).map((t) => (t.kind === 'date' ? dayMonth(t.ts) : clock(t.ts)));

test('1 hour: labels are on whole quarter hours in local time', () => {
  inZone('Europe/Istanbul', () => assert.deepEqual(labels(utc('2026-11-29T17:37:00Z'), 3600, 250), ['20:45', '21:00', '21:15', '21:30']));
  // India is 5 hours 30 minutes ahead of UTC.
  inZone('Asia/Kolkata', () => assert.deepEqual(labels(utc('2026-11-29T17:37:00Z'), 3600, 250), ['23:15', '23:30', '23:45', '00:00']));
});

test('24 hours: labels are on whole local hours, and midnight shows the date', () => {
  const start = utc('2026-11-28T19:42:00Z');
  inZone('Europe/Istanbul', () => assert.deepEqual(labels(start, 86_400, 250), ['29 Nov', '06:00', '12:00', '18:00']));
  inZone('Asia/Kolkata', () => assert.deepEqual(labels(start, 86_400, 250), ['06:00', '12:00', '18:00', '30 Nov']));
});

test('7 days: labels are dates at local midnight', () => {
  inZone('Europe/Istanbul', () => {
    const start = utc('2026-11-22T19:42:00Z');
    const ticks = timeTicks(start, start + 604_800, 250);
    assert.ok(ticks.length >= 3 && ticks.length <= 4);
    assert.ok(ticks.every((t) => t.kind === 'date' && clock(t.ts) === '00:00'));
    assert.ok(ticks.every((t, i) => !i || t.ts - ticks[i - 1].ts === 2 * 86_400));
    assert.equal(timeTicks(start, start + 604_800, 1200).length, 7);
  });
});

test('7 days: still local midnight when the clocks change', () => {
  // New York goes back an hour on 1 November 2026, so that day lasts 25 hours.
  inZone('America/New_York', () => {
    const start = utc('2026-10-29T12:00:00Z');
    const ticks = timeTicks(start, start + 604_800, 1200);
    assert.deepEqual(ticks.map((t) => dayMonth(t.ts)), ['30 Oct', '31 Oct', '1 Nov', '2 Nov', '3 Nov', '4 Nov', '5 Nov']);
    assert.ok(ticks.every((t) => clock(t.ts) === '00:00'));
  });
});

test('24 hours: labels are still on whole hours when the clocks change', () => {
  inZone('America/New_York', () => {
    const start = utc('2026-11-01T02:30:00Z'); // 22:30 on 31 October; the clocks go back overnight
    assert.deepEqual(labels(start, 86_400, 250), ['1 Nov', '06:00', '12:00', '18:00']);
  });
});

test('labels are always inside the period, in order, and at least 50 px apart, at every width', () => {
  for (const seconds of [3600, 86_400, 604_800]) {
    for (const width of [200, 250, 320, 600, 1200]) {
      for (let offset = 0; offset < 86_400; offset += 4111) {
        const start = T0 + offset;
        const ticks = timeTicks(start, start + seconds, width);
        const text = JSON.stringify({ seconds, width, offset, n: ticks.length });
        assert.ok(ticks.length >= 2, text);
        assert.ok(ticks.every((t) => t.ts >= start && t.ts <= start + seconds), text);
        assert.ok(ticks.every((t, i) => !i || ((t.ts - ticks[i - 1].ts) / seconds) * width >= 50), text);
      }
    }
  }
});

// ---- text --------------------------------------------------------------------------------------

test('dates and times are in local time', () => {
  inZone('Europe/Istanbul', () => {
    assert.equal(dateTime(utc('2026-11-29T21:05:00Z')), '30 Nov, 00:05');
    assert.equal(dayMonth(utc('2026-11-29T21:05:00Z')), '30 Nov');
    assert.equal(clock(utc('2026-11-29T21:05:00Z')), '00:05');
  });
  inZone('America/New_York', () => assert.equal(dateTime(utc('2026-11-29T21:05:00Z')), '29 Nov, 16:05'));
});

test('lengths of time are easy to read', () => {
  const cases = [[60, '1 min'], [600, '10 min'], [3600, '1 h'], [5400, '1 h 30 min'], [86_400, '1 day'], [97_200, '1 day 3 h'], [604_800, '7 days']];
  for (const [seconds, text] of cases) assert.equal(duration(seconds), text);
  assert.equal(duration(3599), '1 h');
});
