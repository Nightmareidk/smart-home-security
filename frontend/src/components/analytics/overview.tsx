import { StyleSheet, Text, View } from 'react-native';

import { CardGrid } from '@/components/analytics/card-grid';
import { MissingData } from '@/components/analytics/missing-data';
import { SensorIcon } from '@/components/analytics/sensor-icon';
import { HistoryChart } from '@/components/history-chart';
import { Card, Meter, Muted } from '@/components/ui';
import { findGaps } from '@/lib/chart';
import { duration, num } from '@/lib/format';
import { sensorInfo, type SensorInfo } from '@/lib/sensors';
import { periodName, summarise } from '@/lib/summaries';
import type { Analytics, AnalyticsSeries } from '@/lib/types';
import { colors, space } from '@/theme';

/** For everyone at home: one clear card for each sensor. */
export function Overview({ data }: { data: Analytics }) {
  const hasPlants = data.series.some((s) => s.metric.startsWith('soil_'));
  return (
    <>
      <Muted>Tap a chart to see its values at that time.</Muted>
      <CardGrid columnsFrom={[700, 1100]}>
        {data.series.map((series) => {
          const info = sensorInfo(series.metric);
          return info ? <SensorCard key={series.metric} info={info} series={series} data={data} /> : null;
        })}
        {hasPlants ? null : (
          <Card key="no-plants">
            <Text style={styles.name}>Plants</Text>
            <Muted>No plant readings in this period.</Muted>
          </Card>
        )}
      </CardGrid>
      <Muted>{`Each chart point covers up to ${duration(data.bucket_seconds)}. Short gaps may not show.`}</Muted>
    </>
  );
}

function SensorCard({ info, series, data }: { info: SensorInfo; series: AnalyticsSeries; data: Analytics }) {
  const { stats, points } = series;
  const sentence = summarise(info, series, data);
  // Plants are named by number, so their cards also say what was measured.
  const average = `${info.subject !== info.name && info.summary === 'times' ? `${info.subject}, ` : ''}${periodName(data.range)} average`;

  return (
    <Card style={styles.card}>
      <View style={styles.header}>
        <View style={styles.title}>
          <SensorIcon info={info} />
          <View style={{ flex: 1 }}>
            <Text role="heading" style={styles.name}>
              {info.name}
            </Text>
            {stats ? <Muted>{average}</Muted> : null}
          </View>
        </View>
        {stats ? (
          <Text style={styles.average}>
            {num(stats.avg, 1)}
            <Text style={styles.unit}> {info.unit}</Text>
          </Text>
        ) : null}
      </View>

      {stats ? (
        <>
          {series.metric === 'iaq' ? <ScoreBar score={stats.avg} color={info.color} /> : null}
          <HistoryChart info={info} data={data} points={points} variant="simple" />
          {info.summary === 'times' ? (
            <View style={styles.extremes}>
              <Extreme label="Lowest" value={stats.min} unit={info.unit} />
              <Extreme label="Highest" value={stats.max} unit={info.unit} />
            </View>
          ) : null}
          {sentence ? <Text style={styles.sentence}>{sentence}</Text> : null}
          <MissingData
            title={info.title}
            gaps={findGaps(points, data.bucket_seconds, data.start, data.end)}
            bucketSeconds={data.bucket_seconds}
          />
        </>
      ) : (
        <Muted>No readings in this period.</Muted>
      )}
    </Card>
  );
}

function Extreme({ label, value, unit }: { label: string; value: number; unit: string }) {
  return (
    <Text style={styles.extreme}>
      {label} <Text style={styles.extremeValue}>{num(value, 1)}</Text> {unit}
    </Text>
  );
}

/** Only which end is better: nobody has agreed yet what a particular score means. */
function ScoreBar({ score, color }: { score: number; color: string }) {
  return (
    <View role="img" accessible aria-label={`Average score ${num(score, 1)} out of 100. Higher means better air quality.`} style={{ gap: 4 }}>
      <Meter value={score} color={color} />
      <View style={styles.scale}>
        <Text style={styles.scaleText}>0</Text>
        <Text style={styles.scaleText}>Higher means better air quality</Text>
        <Text style={styles.scaleText}>100</Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { flexGrow: 1, gap: 10 },
  // The average moves to its own line if there is not enough space beside the name.
  header: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.md },
  title: { flexDirection: 'row', alignItems: 'center', gap: space.md, flexGrow: 1, flexBasis: 160 },
  name: { color: colors.text, fontSize: 17, fontWeight: '700' },
  average: { color: colors.text, fontSize: 32, fontWeight: '700', letterSpacing: -0.5 },
  unit: { color: colors.muted, fontSize: 16, fontWeight: '500', letterSpacing: 0 },
  extremes: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 20 },
  extreme: { color: colors.muted, fontSize: 14 },
  extremeValue: { color: colors.text, fontSize: 16, fontWeight: '700' },
  sentence: { color: colors.text, fontSize: 14, lineHeight: 20 },
  scale: { flexDirection: 'row', justifyContent: 'space-between' },
  scaleText: { color: colors.muted, fontSize: 12 },
});
