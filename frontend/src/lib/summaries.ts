// Short sentences about saved readings, made only from the server's answer. Tested in tests/summaries.test.mjs.
//
// They describe what was measured, and nothing more. They never say what it means (such as mold, health or
// watering), because the readings alone cannot prove that.
import { getBucket, splitRuns } from './chart';
import { between, clock, dayMonth, num } from './format';
import type { SensorInfo } from './sensors';
import type { Analytics, AnalyticsPoint, AnalyticsRange, AnalyticsSeries } from './types';

const PERIOD_NAMES: Record<AnalyticsRange, string> = { '1h': '1-hour', '24h': '24-hour', '7d': '7-day' };

/** For example "24-hour", as in "24-hour average". */
export function periodName(range: AnalyticsRange): string {
  return PERIOD_NAMES[range];
}

export function readingCount(count: number): string {
  return `${count.toLocaleString('en-US')} ${count === 1 ? 'reading' : 'readings'}`;
}

/** For example "21.3°C" or "80.7 out of 100". */
export function valueText(value: number, info: SensorInfo): string {
  return `${num(value, 1)}${info.unitEach}${info.unitEnd}`;
}

/** The sentence for an Overview card, or null when there are no readings to describe. */
export function summarise(info: SensorInfo, { stats, points }: AnalyticsSeries, data: Analytics): string | null {
  if (!stats) return null;
  if (stats.count === 1) return `There is only one saved reading: ${valueText(stats.avg, info)}.`;
  if (stats.min === stats.max) return `${info.subject} was ${valueText(stats.min, info)} in every saved reading.`;
  if (num(stats.min, 1) === num(stats.max, 1)) {
    return `${info.subject} stayed close to ${valueText(stats.avg, info)} in the saved readings.`;
  }
  const ranged = `${info.subject} ranged from ${num(stats.min, 1)}${info.unitEach} to ${valueText(stats.max, info)} during this period.`;
  if (info.summary === 'range' || points.length === 1) return ranged;

  const highest = timeOf(points, data, (p) => p.max === stats.max);
  const lowest = timeOf(points, data, (p) => p.min === stats.min);
  if (!highest && !lowest) return ranged;
  if (highest && lowest) {
    // Compare what people will see. Times that only differ by seconds look the same.
    if (between(highest.from, highest.to) === between(lowest.from, lowest.to)) {
      return `${info.subject} had its highest and lowest readings ${between(highest.from, highest.to)}.`;
    }
    const times = [highest.from, highest.to, lowest.from, lowest.to];
    const sameDay = times.every((ts) => dayMonth(ts) === dayMonth(times[0]));
    const [high, low] = [highest, lowest].map(({ from, to }) => (clock(from) === clock(to) ? null : `between ${clock(from)} and ${clock(to)}`));
    if (sameDay && high && low) return `${info.subject} was highest ${high} and lowest ${low} on ${dayMonth(times[0])}.`;
  }
  return (
    `${info.subject} ${highest ? `was highest ${between(highest.from, highest.to)}` : 'reached its highest level at different times'}. ` +
    `It ${lowest ? `was lowest ${between(lowest.from, lowest.to)}` : 'reached its lowest level at different times'}.`
  );
}

/**
 * The two times something was true between. The server gives values for each bucket, not the exact time of
 * each reading. Null if it was true at separate times, because choosing one of them would be misleading.
 */
function timeOf(points: AnalyticsPoint[], data: Analytics, matches: (p: AnalyticsPoint) => boolean): { from: number; to: number } | null {
  const runs = splitRuns(points.filter(matches), data.bucket_seconds);
  if (runs.length !== 1) return null;
  const [run] = runs;
  const period = { points, start: data.start, end: data.end, bucketSeconds: data.bucket_seconds };
  return { from: getBucket(run[0].ts, period).from, to: getBucket(run[run.length - 1].ts, period).to };
}
