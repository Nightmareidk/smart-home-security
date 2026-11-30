import { StyleSheet, Text, View } from 'react-native';

import { CardGrid } from '@/components/analytics/card-grid';
import { MissingData } from '@/components/analytics/missing-data';
import { SensorIcon } from '@/components/analytics/sensor-icon';
import { Stat } from '@/components/analytics/stat';
import { HistoryChart } from '@/components/history-chart';
import { Card, Muted } from '@/components/ui';
import { findGaps } from '@/lib/chart';
import { dateTime, duration } from '@/lib/format';
import { sensorInfo, type SensorInfo } from '@/lib/sensors';
import { readingCount } from '@/lib/summaries';
import type { Analytics, AnalyticsSeries } from '@/lib/types';
import { colors, space } from '@/theme';

const ABOUT = [
  'The line is the average for each chart point. The shaded area goes from its lowest to its highest saved reading.',
  'Every saved reading counts equally in an average, even if the readings were not evenly spaced.',
  'The server does not save every sensor message. Each time is when the server got the message, shown in this device’s time zone.',
  'Charts are empty where no readings were saved. Missing readings are never replaced with zero, and a real zero is kept.',
];

/** For engineering and biology work: every number, and how to read them. */
export function Detailed({ data }: { data: Analytics }) {
  const hasPlants = data.series.some((s) => s.metric.startsWith('soil_'));
  return (
    <>
      <Muted>{`Each chart point covers up to ${duration(data.bucket_seconds)}. Short gaps may not show.`}</Muted>
      <Muted>Tap a chart to see its values at that time.</Muted>
      <CardGrid columnsFrom={[1000]}>
        {data.series.map((series) => {
          const info = sensorInfo(series.metric);
          return info ? <MetricCard key={series.metric} info={info} series={series} data={data} /> : null;
        })}
        {hasPlants ? null : (
          <Card key="no-plants">
            <Text style={styles.name}>Soil moisture</Text>
            <Muted>No plant readings in this period.</Muted>
          </Card>
        )}
      </CardGrid>
      <Card>
        <Text role="heading" style={styles.name}>
          About this data
        </Text>
        {ABOUT.map((text) => (
          <Muted key={text}>{text}</Muted>
        ))}
      </Card>
    </>
  );
}

function MetricCard({ info, series, data }: { info: SensorInfo; series: AnalyticsSeries; data: Analytics }) {
  const { stats, points } = series;
  return (
    <Card style={styles.card}>
      <View style={styles.header}>
        <SensorIcon info={info} />
        <Text role="heading" style={[styles.name, { flex: 1 }]}>
          {info.title}
        </Text>
      </View>
      {info.hint ? <Muted>{info.hint}</Muted> : null}
      {stats ? (
        <>
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Stat label="Min" value={stats.min} unit={info.unit} />
            <Stat label="Average" value={stats.avg} unit={info.unit} />
            <Stat label="Max" value={stats.max} unit={info.unit} />
          </View>
          <Muted>{`${readingCount(stats.count)} · Last: ${dateTime(stats.last_ts)}`}</Muted>
          <HistoryChart info={info} data={data} points={points} variant="detailed" />
          <MissingData
            detailed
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

const styles = StyleSheet.create({
  card: { flexGrow: 1, gap: space.md },
  header: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  name: { color: colors.text, fontSize: 17, fontWeight: '700' },
});
