import { useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, View, type GestureResponderEvent } from 'react-native';
import Svg, { Circle, Line, Path, Rect } from 'react-native-svg';

import { BucketDetails } from '@/components/analytics/bucket-details';
import {
  areas,
  autoScale,
  bucketAtX,
  fewerTicks,
  findGaps,
  fixedScale,
  getBucket,
  nextBucket,
  plotTime,
  shapes,
  timeTicks,
  xAt,
  yAt,
  type Bucket,
  type Period,
  type Scale,
} from '@/lib/chart';
import { clock, dateTime, dayMonth, num } from '@/lib/format';
import type { SensorInfo } from '@/lib/sensors';
import type { Analytics, AnalyticsPoint } from '@/lib/types';
import { colors } from '@/theme';

const LAYOUT = {
  // A simple chart has few labels with units, a thick line, and no key.
  simple: { height: 84, valueLabels: 44, labelSpacing: 80, line: 3 },
  // A detailed chart also has the min to max area, more grid lines, and a key.
  detailed: { height: 150, valueLabels: 34, labelSpacing: 50, line: 2 },
} as const;
const RIGHT_SPACE = 6;
const TIME_LABELS = 20; // space below
const TIME_LABEL_WIDTH = 56;
const LINE_HEIGHT = 16;
const MAX_TEXT_SCALE = 1.2; // axis labels would overlap if they grew any more

type Variant = keyof typeof LAYOUT;

interface Props {
  info: SensorInfo;
  data: Analytics;
  points: AnalyticsPoint[];
  variant: Variant;
}

/**
 * The average over time. Missing time is left empty. Tapping anywhere on the chart shows the exact values for
 * the time that was tapped, or says that nothing was saved then.
 */
export function HistoryChart({ info, data, points, variant }: Props) {
  const [width, setWidth] = useState(0);
  const [choice, setChoice] = useState<{ data: Analytics; ts: number } | null>(null);
  if (points.length === 0) return null;

  const period: Period = { points, start: data.start, end: data.end, bucketSeconds: data.bucket_seconds };
  const layout = LAYOUT[variant];
  const plotWidth = width - layout.valueLabels - RIGHT_SPACE;

  // A choice only counts for the data it was made on. This is checked on every draw, so a new range, a refresh
  // or another server clears it straight away.
  const chosen = choice !== null && choice.data === data ? getBucket(choice.ts, period) : null;
  const choose = (ts: number) => setChoice({ data, ts });
  const step = (direction: 1 | -1) => {
    const next = chosen && nextBucket(chosen.ts, direction, period);
    return next === null ? null : () => choose(next);
  };
  const gap =
    chosen && !chosen.point
      ? (findGaps(points, data.bucket_seconds, data.start, data.end).find((g) => g.from < chosen.to && g.to > chosen.from) ?? null)
      : null;

  return (
    <View style={{ gap: 8 }}>
      <View>
        <View role="img" accessible aria-label={summary(info, period)} style={{ gap: 8 }}>
          {variant === 'detailed' ? <Key info={info} /> : null}
          {/* The height is fixed, so nothing moves once the width is known. */}
          <View style={{ height: layout.height + TIME_LABELS }} onLayout={(e) => setWidth(Math.floor(e.nativeEvent.layout.width))}>
            {plotWidth > 0 ? <Plot info={info} period={period} variant={variant} width={plotWidth} chosen={chosen} /> : null}
          </View>
        </View>

        {/* Only taps and clicks, never drags, so this cannot get in the way of scrolling the page. With a keyboard
            or screen reader there is no position, so it opens the latest readings. */}
        {plotWidth > 0 ? (
          <Pressable
            role="button"
            aria-label={`Look at one time: ${info.title}`}
            onPress={(e) => {
              const x = pressX(e);
              choose(x === null ? points[points.length - 1].ts : bucketAtX(x, period, plotWidth));
            }}
            style={{ position: 'absolute', left: layout.valueLabels, bottom: 0, width: plotWidth, height: layout.height + TIME_LABELS }}
          />
        ) : null}
      </View>

      {chosen ? (
        <BucketDetails info={info} bucket={chosen} gap={gap} onEarlier={step(-1)} onLater={step(1)} onClose={() => setChoice(null)} />
      ) : null}
    </View>
  );
}

/** How far across the chart it was pressed, or null if it was pressed with a keyboard or screen reader. */
function pressX(e: GestureResponderEvent): number | null {
  const event = e.nativeEvent as { locationX?: number; offsetX?: number; detail?: number };
  // Browsers give a click's position as offsetX, and its number of clicks as detail: 0 for anything but a mouse.
  if (Platform.OS === 'web') return event.detail && event.offsetX !== undefined ? event.offsetX : null;
  return event.locationX ?? null;
}

function Key({ info }: { info: SensorInfo }) {
  return (
    <View style={styles.key}>
      <Text maxFontSizeMultiplier={MAX_TEXT_SCALE} style={styles.small}>
        {info.axisUnit}
      </Text>
      <View style={styles.keyItems}>
        <View style={styles.keyItem}>
          <View style={[styles.keyLine, { backgroundColor: info.color }]} />
          <Text maxFontSizeMultiplier={MAX_TEXT_SCALE} style={styles.small}>
            Average
          </Text>
        </View>
        <View style={styles.keyItem}>
          <View style={[styles.keyBand, { backgroundColor: info.color }]} />
          <Text maxFontSizeMultiplier={MAX_TEXT_SCALE} style={styles.small}>
            Min to max
          </Text>
        </View>
      </View>
    </View>
  );
}

interface PlotProps {
  info: SensorInfo;
  period: Period;
  variant: Variant;
  width: number;
  chosen: Bucket | null;
}

function Plot({ info, period, variant, width, chosen }: PlotProps) {
  const { start, end, points } = period;
  const { height, valueLabels, labelSpacing, line } = LAYOUT[variant];
  const simple = variant === 'simple';

  // Both kinds of chart use the same scale, so they have the same shape. A simple chart only labels less of it.
  const scale = info.scale === 'fixed' ? fixedScale() : autoScale(points);
  const ticks = simple ? fewerTicks(scale.ticks) : scale.ticks;
  const digits = ticks.every(Number.isInteger) ? 0 : 1;
  const times = timeTicks(start, end, width, labelSpacing);
  const drawing = { ...period, scale, width, height };
  const { lines, bands, dots } = shapes(drawing);

  return (
    <>
      <Svg width={width} height={height} style={{ position: 'absolute', left: valueLabels, top: 0 }}>
        {ticks.map((value) => (
          <Line key={value} x1={0} x2={width} y1={yAt(value, scale, height)} y2={yAt(value, scale, height)} stroke={colors.border} strokeWidth={1} />
        ))}
        {times.map(({ ts }) => (
          <Line
            key={ts}
            x1={xAt(ts, start, end, width)}
            x2={xAt(ts, start, end, width)}
            y1={simple ? height - 5 : 0}
            y2={height}
            stroke={colors.border}
            strokeWidth={1}
          />
        ))}
        {simple
          ? // Only down to a real zero. Below a scale that starts higher, shading would exaggerate the changes.
            scale.min === 0 && info.scale === 'fixed' && areas(drawing).map((d) => <Path key={d} d={d} fill={info.color} fillOpacity={0.14} />)
          : bands.map((d) => <Path key={d} d={d} fill={info.color} fillOpacity={0.3} />)}
        {lines.map((d) => (
          <Path key={d} d={d} fill="none" stroke={info.color} strokeWidth={line} strokeLinejoin="round" strokeLinecap="round" />
        ))}
        {dots.map(({ x, y }) => (
          <Circle key={x} cx={x} cy={y} r={4} fill={info.color} />
        ))}
        {chosen ? <Chosen info={info} bucket={chosen} period={period} scale={scale} width={width} height={height} /> : null}
      </Svg>

      {ticks.map((value) => (
        <Text
          key={value}
          numberOfLines={1}
          maxFontSizeMultiplier={MAX_TEXT_SCALE}
          style={[styles.small, styles.valueLabel, { width: valueLabels - 4, top: yAt(value, scale, height) - LINE_HEIGHT / 2 }]}>
          {`${num(value, digits)}${simple ? info.unitEach : ''}`}
        </Text>
      ))}
      {times.map(({ ts, kind }) => (
        <Text
          key={ts}
          numberOfLines={1}
          maxFontSizeMultiplier={MAX_TEXT_SCALE}
          style={[styles.small, styles.timeLabel, { top: height + 2, left: valueLabels + xAt(ts, start, end, width) - TIME_LABEL_WIDTH / 2 }]}>
          {kind === 'date' ? dayMonth(ts) : clock(ts)}
        </Text>
      ))}
    </>
  );
}

interface ChosenProps {
  info: SensorInfo;
  bucket: Bucket;
  period: Period;
  scale: Scale;
  width: number;
  height: number;
}

/** A line at the chosen time. It has a dot on the average, or a dashed line and grey area if nothing was saved. */
function Chosen({ info, bucket, period: { start, end, bucketSeconds }, scale, width, height }: ChosenProps) {
  const x = xAt(plotTime(bucket.ts, bucketSeconds, start, end), start, end, width);
  if (!bucket.point) {
    const from = xAt(bucket.from, start, end, width);
    const wide = Math.max(xAt(bucket.to, start, end, width) - from, 4);
    return (
      <>
        <Rect x={x - wide / 2} y={0} width={wide} height={height} fill={colors.muted} fillOpacity={0.3} />
        <Line x1={x} x2={x} y1={0} y2={height} stroke={colors.text} strokeWidth={1} strokeDasharray="4 4" />
      </>
    );
  }
  return (
    <>
      <Line x1={x} x2={x} y1={0} y2={height} stroke={colors.text} strokeWidth={1} />
      <Circle cx={x} cy={yAt(bucket.point.avg, scale, height)} r={5} fill={info.color} stroke={colors.text} strokeWidth={2} />
    </>
  );
}

/** What a screen reader says instead of the drawing. Gaps are in the visible note under the chart. */
function summary(info: SensorInfo, { points, start, end, bucketSeconds }: Period): string {
  const at = (p: AnalyticsPoint) => dateTime(plotTime(p.ts, bucketSeconds, start, end));
  const first = points[0];
  const last = points[points.length - 1];
  const low = points.reduce((a, b) => (b.avg < a.avg ? b : a));
  const high = points.reduce((a, b) => (b.avg > a.avg ? b : a));
  const intro = `${info.title} chart, ${info.axisUnit}, from ${dateTime(start)} to ${dateTime(end)}.`;

  if (points.length === 1) {
    return `${intro} One point: average ${num(first.avg, 1)}, min ${num(first.min, 1)}, max ${num(first.max, 1)}, around ${at(first)}.`;
  }
  if (low.avg === high.avg) {
    return `${intro} The average stays at ${num(first.avg, 1)}, from around ${at(first)} to ${at(last)}.`;
  }
  return (
    `${intro} The average starts at ${num(first.avg, 1)} around ${at(first)} and ends at ${num(last.avg, 1)} around ${at(last)}. ` +
    `It is lowest, ${num(low.avg, 1)}, around ${at(low)}, and highest, ${num(high.avg, 1)}, around ${at(high)}.`
  );
}

const styles = StyleSheet.create({
  small: { color: colors.muted, fontSize: 12, lineHeight: LINE_HEIGHT },
  key: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', columnGap: 12 },
  keyItems: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 12 },
  keyItem: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  keyLine: { width: 16, height: 2, borderRadius: 1 },
  keyBand: { width: 16, height: 10, borderRadius: 2, opacity: 0.3 },
  valueLabel: { position: 'absolute', left: 0, textAlign: 'right' },
  timeLabel: { position: 'absolute', width: TIME_LABEL_WIDTH, textAlign: 'center' },
});
