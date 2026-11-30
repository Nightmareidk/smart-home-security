// The calculations behind the history charts. No drawing and no React, so they are easy to test: npm test
import type { AnalyticsPoint } from './types';

/** Space inside the edges of the plot, in px, so dots and thick lines are not cut off. */
export const PLOT_PADDING = 5;

const DOT_RANGE_WIDTH = 4;
const MIN_LABEL_SPACING = 50;

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export interface Scale {
  min: number;
  max: number;
  ticks: number[];
}

export interface Shapes {
  /** One SVG path for each unbroken line of averages. */
  lines: string[];
  /** One closed SVG path for each unbroken min to max area. */
  bands: string[];
  /** Averages with no neighbour on either side. One point cannot make a line. */
  dots: { x: number; y: number }[];
}

export interface Gap {
  from: number;
  to: number;
}

export interface TimeTick {
  ts: number;
  kind: 'time' | 'date';
}

// ---- time ------------------------------------------------------------------------

/** The part of a bucket that is inside the period. The first and last buckets can be partly outside it. */
function inside(ts: number, bucket: number, start: number, end: number): [number, number] {
  return [Math.max(ts, start), Math.min(ts + bucket, end)];
}

/** When to draw a bucket: the middle of the part of it that is inside the period. */
export function plotTime(ts: number, bucket: number, start: number, end: number): number {
  const [from, to] = inside(ts, bucket, start, end);
  return (from + to) / 2;
}

/** Splits the points wherever a bucket is missing, so nothing is ever drawn across missing time. */
export function splitRuns(points: AnalyticsPoint[], bucket: number): AnalyticsPoint[][] {
  const runs: AnalyticsPoint[][] = [];
  points.forEach((p, i) => {
    if (i > 0 && p.ts - points[i - 1].ts === bucket) runs[runs.length - 1].push(p);
    else runs.push([p]);
  });
  return runs;
}

/**
 * The times with no readings. At the start and end, only a whole bucket or more counts: less than that can
 * just mean that the next reading was not due yet.
 */
export function findGaps(points: AnalyticsPoint[], bucket: number, start: number, end: number): Gap[] {
  if (points.length === 0) return [{ from: start, to: end }];
  const gaps: Gap[] = [];
  if (points[0].ts - start >= bucket) gaps.push({ from: start, to: points[0].ts });
  for (let i = 1; i < points.length; i++) {
    const from = points[i - 1].ts + bucket;
    if (points[i].ts > from) gaps.push({ from, to: points[i].ts });
  }
  const last = points[points.length - 1].ts + bucket;
  if (end - last >= bucket) gaps.push({ from: last, to: end });
  return gaps;
}

// ---- the value axis ----------------------------------------------------------------

/** For percentages and scores. It never changes, so charts can be compared fairly. */
export function fixedScale(): Scale {
  return { min: 0, max: 100, ticks: [0, 25, 50, 75, 100] };
}

/** For simple charts: the lowest and highest labels, and the middle one if there is one. The scale is the same. */
export function fewerTicks(ticks: number[]): number[] {
  const middle = ticks.length % 2 === 1 ? [ticks[(ticks.length - 1) / 2]] : [];
  return [ticks[0], ...middle, ticks[ticks.length - 1]];
}

/** Fits the lowest min and the highest max, with space around them, and rounds outwards to tidy numbers. */
export function autoScale(points: AnalyticsPoint[]): Scale {
  const low = Math.min(...points.map((p) => p.min));
  const high = Math.max(...points.map((p) => p.max));
  const padding = Math.max((high - low) * 0.1, 0.5); // a flat line still gets some space
  const step = tidyStep((high - low + 2 * padding) / 4);
  const first = Math.floor((low - padding) / step);
  const last = Math.ceil((high + padding) / step);
  const ticks = Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step);
  return { min: ticks[0], max: ticks[ticks.length - 1], ticks };
}

/** The smallest of 0.5, 1, 2, 5, 10, 20, 50 and so on that is at least this big. */
function tidyStep(atLeast: number): number {
  if (atLeast <= 0.5) return 0.5;
  for (let size = 1; ; size *= 10) {
    for (const step of [1, 2, 5]) if (step * size >= atLeast) return step * size;
  }
}

// ---- the drawing --------------------------------------------------------------------

interface ShapesInput {
  points: AnalyticsPoint[];
  start: number;
  end: number;
  bucketSeconds: number;
  scale: Scale;
  width: number;
  height: number;
}

/** How far across the plot a time is, in px. */
export function xAt(ts: number, start: number, end: number, width: number): number {
  return PLOT_PADDING + ((ts - start) / (end - start)) * (width - 2 * PLOT_PADDING);
}

/** How far down the plot a value is, in px. */
export function yAt(value: number, scale: Scale, height: number): number {
  return PLOT_PADDING + ((scale.max - value) / (scale.max - scale.min)) * (height - 2 * PLOT_PADDING);
}

export function shapes({ points, start, end, bucketSeconds, scale, width, height }: ShapesInput): Shapes {
  const x = (ts: number) => xAt(ts, start, end, width);
  const y = (value: number) => yAt(value, scale, height);
  const out: Shapes = { lines: [], bands: [], dots: [] };

  for (const run of splitRuns(points, bucketSeconds)) {
    if (run.length === 1) {
      const [p] = run;
      const [from, to] = inside(p.ts, bucketSeconds, start, end).map(x);
      const middle = (from + to) / 2;
      const half = Math.max(to - from, DOT_RANGE_WIDTH) / 2;
      out.dots.push({ x: round(middle), y: round(y(p.avg)) });
      out.bands.push(
        path([
          [middle - half, y(p.max)],
          [middle + half, y(p.max)],
          [middle + half, y(p.min)],
          [middle - half, y(p.min)],
        ]) + 'Z',
      );
      continue;
    }
    const placed = run.map((p) => ({ p, at: x(plotTime(p.ts, bucketSeconds, start, end)) }));
    out.lines.push(path(placed.map(({ p, at }) => [at, y(p.avg)])));
    out.bands.push(
      path([
        ...placed.map(({ p, at }): [number, number] => [at, y(p.max)]),
        ...placed.map(({ p, at }): [number, number] => [at, y(p.min)]).reverse(),
      ]) + 'Z',
    );
  }
  return out;
}

/**
 * Shading from each unbroken line of averages down to the bottom of the scale. Only for scales that start at
 * zero: on any other scale, the size of the shading would make changes look bigger than they are.
 */
export function areas({ points, start, end, bucketSeconds, scale, width, height }: ShapesInput): string[] {
  const bottom = yAt(scale.min, scale, height);
  return splitRuns(points, bucketSeconds)
    .filter((run) => run.length > 1)
    .map((run) => {
      const top = run.map((p): [number, number] => [
        xAt(plotTime(p.ts, bucketSeconds, start, end), start, end, width),
        yAt(p.avg, scale, height),
      ]);
      return path([...top, [top[top.length - 1][0], bottom], [top[0][0], bottom]]) + 'Z';
    });
}

// ---- choosing a bucket ----------------------------------------------------------------

/** How far from the middle of a lone dot a tap still counts as a tap on it, in px. About the size of the dot. */
const DOT_TAP_DISTANCE = 6;

export interface Period {
  points: AnalyticsPoint[];
  start: number;
  end: number;
  bucketSeconds: number;
}

export interface Bucket {
  ts: number;
  /** The part of the bucket that is inside the period. */
  from: number;
  to: number;
  /** Null when there are no saved readings in it. Never zeros, and never values from another bucket. */
  point: AnalyticsPoint | null;
}

function bucketOf(ts: number, bucketSeconds: number): number {
  return Math.floor(ts / bucketSeconds) * bucketSeconds;
}

/**
 * The bucket at a place across the plot, whether or not it has readings. It never moves to nearby data. The only
 * exception is a lone dot, which is drawn wider than its bucket: a tap on the dot itself chooses that dot.
 */
export function bucketAtX(x: number, { points, start, end, bucketSeconds }: Period, width: number): number {
  const across = (x - PLOT_PADDING) / (width - 2 * PLOT_PADDING);
  const ts = bucketOf(start + Math.min(Math.max(across, 0), 1) * (end - start), bucketSeconds);
  if (points.some((p) => p.ts === ts)) return ts;
  const dot = splitRuns(points, bucketSeconds).find(
    (run) =>
      run.length === 1 &&
      Math.abs(xAt(plotTime(run[0].ts, bucketSeconds, start, end), start, end, width) - x) <= DOT_TAP_DISTANCE,
  );
  return dot ? dot[0].ts : ts;
}

export function getBucket(ts: number, { points, start, end, bucketSeconds }: Period): Bucket {
  const [from, to] = inside(ts, bucketSeconds, start, end);
  return { ts, from, to, point: points.find((p) => p.ts === ts) ?? null };
}

/**
 * The next bucket to show when moving later (1) or earlier (-1), or null at the end. It stops at every bucket
 * with readings, and once at each gap: so gaps are noticed, but do not take many steps to get past.
 */
export function nextBucket(ts: number, direction: 1 | -1, { points, start, end, bucketSeconds }: Period): number | null {
  const has = (bucket: number) => points.some((p) => p.ts === bucket);
  const next = ts + direction * bucketSeconds;
  if (next < bucketOf(start, bucketSeconds) || next > bucketOf(end, bucketSeconds)) return null;
  if (has(ts) || has(next)) return next;
  const beyond = points.filter((p) => (p.ts - ts) * direction > 0);
  if (beyond.length === 0) return null;
  return direction === 1 ? beyond[0].ts : beyond[beyond.length - 1].ts;
}

// ---- small helpers ----------------------------------------------------------------------

function path(corners: [number, number][]): string {
  return corners.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${round(x)} ${round(y)}`).join('');
}

function round(n: number): number {
  return Math.round(n * 100) / 100;
}

// ---- the time axis --------------------------------------------------------------------

/** Label positions at tidy local times (such as 18:00, or midnight), at least `spacing` px apart. */
export function timeTicks(start: number, end: number, width: number, spacing = MIN_LABEL_SPACING): TimeTick[] {
  const seconds = end - start;
  const fits = (step: number) => (step / seconds) * width >= spacing;
  const choose = (steps: number[]) => steps.find(fits) ?? steps[steps.length - 1];

  if (seconds <= 2 * HOUR) {
    const step = choose([5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE]);
    return localTimes(start, end, 5 * MINUTE)
      .filter((d) => (d.getMinutes() * MINUTE) % step === 0)
      .map((d) => ({ ts: toSeconds(d), kind: 'time' }));
  }
  if (seconds <= 2 * DAY) {
    const step = choose([HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR]);
    return localTimes(start, end, HOUR)
      .filter((d) => (d.getHours() * HOUR) % step === 0)
      .map((d) => ({ ts: toSeconds(d), kind: d.getHours() === 0 ? 'date' : 'time' }));
  }
  const step = choose([DAY, 2 * DAY, 3 * DAY, 4 * DAY]);
  const ticks: TimeTick[] = [];
  const day = new Date(start * 1000);
  day.setHours(0, 0, 0, 0);
  // Moves by calendar day, not by 24 hours, because a day is 23 or 25 hours long when the clocks change.
  for (; toSeconds(day) <= end; day.setDate(day.getDate() + 1)) {
    const dayNumber = Date.UTC(day.getFullYear(), day.getMonth(), day.getDate()) / (DAY * 1000);
    if (toSeconds(day) >= start && dayNumber % (step / DAY) === 0) ticks.push({ ts: toSeconds(day), kind: 'date' });
  }
  return ticks;
}

/** Every time in the period that is a whole number of steps after the start of a local hour. */
function localTimes(start: number, end: number, step: number): Date[] {
  const hour = new Date(start * 1000);
  hour.setMinutes(0, 0, 0);
  const times: Date[] = [];
  for (let ts = toSeconds(hour); ts <= end; ts += step) if (ts >= start) times.push(new Date(ts * 1000));
  return times;
}

function toSeconds(d: Date): number {
  return d.getTime() / 1000;
}
