// Choosing a bucket on a chart, and the calculations for the simpler Overview charts. Run with:  npm test
// Expected values are worked out by hand.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { areas, bucketAtX, fewerTicks, fixedScale, getBucket, nextBucket, PLOT_PADDING, timeTicks } from '../src/lib/chart.ts';

const T0 = 1_800_000_000; // a whole number of 1-minute, 15-minute and 2-hour buckets
const P = PLOT_PADDING;
const point = (ts, avg, min = avg, max = avg) => ({ ts, min, max, avg, count: 1 });

// 100 px wide inside the padding, for 1000 s in buckets of 100 s: each bucket is 10 px wide.
const period = (...times) => ({ points: times.map((t) => point(T0 + t, 50)), start: T0, end: T0 + 1000, bucketSeconds: 100 });
const WIDTH = 100 + 2 * P;

// ---- which bucket was tapped --------------------------------------------------------------

test('a tap chooses the bucket under it, using real time', () => {
  const p = period(0, 100, 200, 300, 400, 500, 600, 700, 800, 900);
  for (const [x, bucket] of [[0.1, 0], [9.9, 0], [10, 100], [45, 400], [99.9, 900]]) {
    assert.equal(bucketAtX(P + x, p, WIDTH), T0 + bucket, `at ${x} px`);
  }
});

test('a tap in the empty edges of the plot chooses the first or last bucket', () => {
  const p = period(0, 100, 200, 900);
  assert.equal(bucketAtX(0, p, WIDTH), T0);
  assert.equal(bucketAtX(-20, p, WIDTH), T0);
  // The period ends exactly where the next bucket starts, so that bucket is the last one in it.
  assert.equal(bucketAtX(WIDTH + 20, p, WIDTH), T0 + 1000);
});

test('a tap where data is missing chooses the empty bucket, and never jumps to nearby data', () => {
  const p = period(0, 100, 200, 700, 800, 900);
  assert.equal(bucketAtX(P + 30.5, p, WIDTH), T0 + 300); // half a pixel after the data stops
  assert.equal(bucketAtX(P + 50, p, WIDTH), T0 + 500);
  assert.equal(bucketAtX(P + 69.5, p, WIDTH), T0 + 600); // half a pixel before it starts again
});

test('a lone dot can be tapped anywhere on the dot, but not further away', () => {
  // The dot for bucket 500 is drawn at 55 px. With 20 s buckets, its bucket is only 2 px wide.
  const p = { points: [point(T0 + 500, 50)], start: T0, end: T0 + 1000, bucketSeconds: 20 };
  const dot = P + 51; // the middle of 500 to 520 s
  assert.equal(bucketAtX(dot - 5.5, p, WIDTH), T0 + 500);
  assert.equal(bucketAtX(dot + 5.5, p, WIDTH), T0 + 500);
  assert.equal(bucketAtX(dot - 7.5, p, WIDTH), T0 + 420);
  assert.equal(bucketAtX(dot + 7.5, p, WIDTH), T0 + 580);
});

test('the end of a line is not treated like a lone dot', () => {
  const p = { points: [point(T0 + 480, 50), point(T0 + 500, 50)], start: T0, end: T0 + 1000, bucketSeconds: 20 };
  assert.equal(bucketAtX(P + 53, p, WIDTH), T0 + 520);
});

// ---- what is in a bucket -------------------------------------------------------------------

test('a bucket gives its time and its exact values', () => {
  const real = { ts: T0 + 100, min: 0, max: 3, avg: 1, count: 7 };
  const p = { ...period(), points: [real] };
  assert.deepEqual(getBucket(T0 + 100, p), { ts: T0 + 100, from: T0 + 100, to: T0 + 200, point: real });
});

test('a missing bucket has no values, not zeros', () => {
  assert.deepEqual(getBucket(T0 + 300, period(0, 100)), { ts: T0 + 300, from: T0 + 300, to: T0 + 400, point: null });
});

test('partial first and last buckets only give the time inside the period', () => {
  const p = { points: [], start: T0 + 30, end: T0 + 250, bucketSeconds: 100 };
  const times = ({ from, to }) => [from - T0, to - T0];
  assert.deepEqual(times(getBucket(T0, p)), [30, 100]);
  assert.deepEqual(times(getBucket(T0 + 200, p)), [200, 250]);
});

// ---- moving earlier and later ----------------------------------------------------------------

test('moving goes through neighbouring buckets one at a time', () => {
  const p = period(0, 100, 200);
  assert.equal(nextBucket(T0 + 100, 1, p), T0 + 200);
  assert.equal(nextBucket(T0 + 100, -1, p), T0);
});

test('moving stops once in a gap, so it is noticed, and then continues to the next data', () => {
  const p = period(0, 100, 700, 800);
  assert.equal(nextBucket(T0 + 100, 1, p), T0 + 200); // the first empty bucket
  assert.equal(nextBucket(T0 + 200, 1, p), T0 + 700); // over the rest of the gap
  assert.equal(nextBucket(T0 + 700, -1, p), T0 + 600); // the last empty bucket
  assert.equal(nextBucket(T0 + 600, -1, p), T0 + 100);
  assert.equal(nextBucket(T0 + 400, 1, p), T0 + 700); // from the middle of the gap
  assert.equal(nextBucket(T0 + 400, -1, p), T0 + 100);
});

test('a gap of one bucket is still a stop', () => {
  const p = period(0, 200);
  assert.equal(nextBucket(T0, 1, p), T0 + 100);
  assert.equal(nextBucket(T0 + 100, 1, p), T0 + 200);
});

test('moving never leaves the period', () => {
  const p = { ...period(0, 100, 900), end: T0 + 999 };
  assert.equal(nextBucket(T0, -1, p), null);
  assert.equal(nextBucket(T0 + 900, 1, p), null);
});

test('a gap at either end is a stop, and there is nothing after it', () => {
  const p = { ...period(400, 500), end: T0 + 999 };
  assert.equal(nextBucket(T0 + 500, 1, p), T0 + 600);
  assert.equal(nextBucket(T0 + 600, 1, p), null);
  assert.equal(nextBucket(T0 + 400, -1, p), T0 + 300);
  assert.equal(nextBucket(T0 + 300, -1, p), null);
});

test('every point and every gap can be reached in both directions', () => {
  const p = { ...period(100, 200, 400, 800, 900), end: T0 + 999 };
  const walk = (from, direction) => {
    const seen = [];
    for (let ts = from; ts !== null && seen.length < 50; ts = nextBucket(ts, direction, p)) seen.push(ts - T0);
    return seen;
  };
  assert.deepEqual(walk(T0, 1), [0, 100, 200, 300, 400, 500, 800, 900]);
  assert.deepEqual(walk(T0 + 900, -1), [900, 800, 700, 400, 300, 200, 100, 0]);
});

// ---- the simpler charts -------------------------------------------------------------------------

test('simple charts keep the lowest and highest labels, and the middle one if there is one', () => {
  assert.deepEqual(fewerTicks([0, 25, 50, 75, 100]), [0, 50, 100]);
  assert.deepEqual(fewerTicks([20, 22, 24, 26]), [20, 26]);
  assert.deepEqual(fewerTicks([23.5, 24, 24.5]), [23.5, 24, 24.5]);
});

test('shading goes from the average down to the bottom, and stops at every gap', () => {
  const p = { points: [point(T0, 50), point(T0 + 100, 100), point(T0 + 800, 0), point(T0 + 900, 50)], start: T0, end: T0 + 1000, bucketSeconds: 100 };
  const paths = areas({ ...p, scale: fixedScale(), width: WIDTH, height: 200 + 2 * P });
  const numbers = (d) => d.match(/-?\d+(\.\d+)?/g).map((n) => Number(n) - P);
  assert.deepEqual(paths.map(numbers), [
    [5, 100, 15, 0, 15, 200, 5, 200],
    [85, 200, 95, 100, 95, 200, 85, 200],
  ]);
  assert.ok(paths.every((d) => d.endsWith('Z') && d.match(/M/g).length === 1));
});

test('a lone dot has no shading, because it has no width', () => {
  const p = { points: [point(T0 + 400, 50)], start: T0, end: T0 + 1000, bucketSeconds: 100 };
  assert.deepEqual(areas({ ...p, scale: fixedScale(), width: WIDTH, height: 200 }), []);
});

test('time labels can be spread out more, and there are still at least two on a phone', () => {
  for (const seconds of [3600, 86_400, 604_800]) {
    for (const width of [200, 210, 280, 320, 500]) {
      for (let offset = 0; offset < 86_400; offset += 4111) {
        const ticks = timeTicks(T0 + offset, T0 + offset + seconds, width, 80);
        const text = JSON.stringify({ seconds, width, offset, n: ticks.length });
        assert.ok(ticks.length >= 2 && ticks.length <= 7, text);
        assert.ok(ticks.length <= timeTicks(T0 + offset, T0 + offset + seconds, width).length, text);
        assert.ok(ticks.every((t, i) => !i || ((t.ts - ticks[i - 1].ts) / seconds) * width >= 80), text);
      }
    }
  }
});
