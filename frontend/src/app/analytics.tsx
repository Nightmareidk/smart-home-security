import { useRouter } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { StatusPill } from '@/components/status-pill';
import { Button, Card, Empty, Label, Muted, Screen, Title } from '@/components/ui';
import { useConnection } from '@/lib/connection';
import { dateTime, num } from '@/lib/format';
import type { Analytics as AnalyticsData, AnalyticsRange, AnalyticsSeries } from '@/lib/types';
import { useAnalytics } from '@/lib/use-analytics';
import { colors, radius } from '@/theme';

const RANGES: { value: AnalyticsRange; label: string }[] = [
  { value: '1h', label: '1 hour' },
  { value: '24h', label: '24 hours' },
  { value: '7d', label: '7 days' },
];

interface MetricInfo {
  title: string;
  unit: string;
  hint?: string;
}

const MAIN_METRICS: Record<string, MetricInfo> = {
  temp_c: { title: 'Temperature', unit: '°C' },
  humidity: { title: 'Humidity', unit: '%' },
  iaq: { title: 'Air quality', unit: '/ 100', hint: 'A score from 0 (bad) to 100 (good). Higher is better.' },
};

function metricInfo(metric: string): MetricInfo | null {
  const plant = /^soil_(\d+)$/.exec(metric)?.[1];
  return plant ? { title: `Soil moisture: plant ${plant}`, unit: '%' } : (MAIN_METRICS[metric] ?? null);
}

export default function Analytics() {
  const { loaded, api, status } = useConnection();
  const { range, data, error, loading, select, refresh } = useAnalytics(api);
  const router = useRouter();

  // If this screen was opened directly (by its address), there is nothing to go back to.
  const close = () => {
    if (router.canGoBack()) router.back();
    else router.replace('/');
  };

  return (
    <Screen onRefresh={api ? refresh : undefined} refreshing={loading && data !== null}>
      <View style={{ gap: 8 }}>
        <Title hint="Saved sensor readings">Analytics</Title>
        <StatusPill status={status} />
      </View>

      {/* Above everything that changes, so a button never moves away just as someone taps it.
          Refresh is always here because the browser version has no pull-to-refresh. */}
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <View style={{ flex: 1 }}>
          <Button
            label={!loading ? 'Refresh' : data ? 'Updating…' : 'Loading…'}
            tone="quiet"
            disabled={loading || !api}
            onPress={refresh}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Button label="Close" tone="quiet" onPress={close} />
        </View>
      </View>

      {!loaded ? <Empty text="Loading…" /> : null}
      {loaded && !api ? (
        <Card>
          <Muted>Set the server address to see saved readings.</Muted>
          <Button label="Open settings" onPress={() => router.push('/settings')} />
        </Card>
      ) : null}

      {api ? (
        <>
          <RangePicker value={range} onChange={select} />

          {error ? (
            <Card style={{ borderColor: colors.danger }}>
              <View aria-live="polite" style={{ gap: 8 }}>
                <Label>{data ? 'Could not update' : 'Could not load'}</Label>
                <Text style={{ color: colors.text, fontSize: 16 }}>{error.message}</Text>
                {data ? <Muted>The readings below are out of date. They were loaded at {dateTime(data.end)}.</Muted> : null}
              </View>
              <Button label="Try again" onPress={refresh} />
              {error.status === 401 ? (
                <Button label="Open settings" tone="quiet" onPress={() => router.push('/settings')} />
              ) : null}
            </Card>
          ) : null}

          {data ? <Results data={data} /> : null}
          {loading && !data ? (
            <Card>
              <Empty text="Loading readings…" />
            </Card>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}

function RangePicker({ value, onChange }: { value: AnalyticsRange; onChange: (range: AnalyticsRange) => void }) {
  return (
    <View role="radiogroup" aria-label="Time range" style={{ flexDirection: 'row', gap: 8 }}>
      {RANGES.map((r) => {
        const on = r.value === value;
        return (
          <Pressable
            key={r.value}
            role="radio"
            aria-checked={on}
            aria-label={r.label}
            onPress={() => onChange(r.value)}
            style={[styles.choice, on && styles.choiceOn]}>
            <Text style={{ color: on ? colors.accentText : colors.text, fontWeight: '600' }}>{r.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

function Results({ data }: { data: AnalyticsData }) {
  const hasReadings = data.series.some((s) => s.stats);
  const hasPlants = data.series.some((s) => s.metric.startsWith('soil_'));
  return (
    <>
      <Muted>
        {dateTime(data.start)} to {dateTime(data.end)}
      </Muted>
      {hasReadings ? (
        data.series.map((s) => <MetricCard key={s.metric} series={s} />)
      ) : (
        <Card>
          <Empty text="No readings in this period." />
        </Card>
      )}
      {hasReadings && !hasPlants ? (
        <Card>
          <Label>Soil moisture</Label>
          <Muted>No plant readings in this period.</Muted>
        </Card>
      ) : null}
    </>
  );
}

function MetricCard({ series }: { series: AnalyticsSeries }) {
  const info = metricInfo(series.metric);
  if (!info) return null;
  const { stats } = series;
  return (
    <Card>
      <Label>{info.title}</Label>
      {info.hint ? <Muted>{info.hint}</Muted> : null}
      {stats ? (
        <>
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Stat label="Min" value={stats.min} unit={info.unit} />
            <Stat label="Average" value={stats.avg} unit={info.unit} />
            <Stat label="Max" value={stats.max} unit={info.unit} />
          </View>
          <Muted>
            {stats.count.toLocaleString('en-US')} {stats.count === 1 ? 'reading' : 'readings'} · Last: {dateTime(stats.last_ts)}
          </Muted>
        </>
      ) : (
        <Muted>No readings in this period.</Muted>
      )}
    </Card>
  );
}

function Stat({ label, value, unit }: { label: string; value: number; unit: string }) {
  return (
    <View style={{ flex: 1 }}>
      <Muted>{label}</Muted>
      <Text style={styles.value}>
        {num(value, 1)}
        <Text style={styles.unit}> {unit}</Text>
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  choice: { flex: 1, alignItems: 'center', justifyContent: 'center', minHeight: 48, borderRadius: radius.md, backgroundColor: colors.cardAlt, borderWidth: 1, borderColor: colors.border },
  choiceOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  value: { color: colors.text, fontSize: 20, fontWeight: '700' },
  unit: { color: colors.muted, fontSize: 14, fontWeight: '500' },
});
