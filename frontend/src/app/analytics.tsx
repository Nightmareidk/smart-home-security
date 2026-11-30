import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';

import { IconButton, ModeTabs, RangePicker, type AnalyticsMode } from '@/components/analytics/controls';
import { Detailed } from '@/components/analytics/detailed';
import { Overview } from '@/components/analytics/overview';
import { StatusPill } from '@/components/status-pill';
import { Button, Card, Empty, Label, Muted, Screen, Title } from '@/components/ui';
import { useConnection } from '@/lib/connection';
import { dateTime } from '@/lib/format';
import type { Analytics as AnalyticsData } from '@/lib/types';
import { useAnalytics } from '@/lib/use-analytics';
import { colors, space } from '@/theme';

const MAX_WIDTH = 1200;

/** Loads the data once, and shows it in one of two ways. Changing the view never loads it again. */
export default function Analytics() {
  const { loaded, api, status } = useConnection();
  const { range, data, error, loading, select, refresh } = useAnalytics(api);
  const [mode, setMode] = useState<AnalyticsMode>('overview');
  const router = useRouter();

  // If this screen was opened directly (by its address), there is nothing to go back to.
  const close = () => {
    if (router.canGoBack()) router.back();
    else router.replace('/');
  };
  const busy = !loading ? null : data ? 'Updating…' : 'Loading…';

  return (
    <Screen onRefresh={api ? refresh : undefined} refreshing={loading && data !== null}>
      <View style={{ width: '100%', maxWidth: MAX_WIDTH, alignSelf: 'center', gap: space.md }}>
        {/* Nothing here changes size, so a button never moves away just as someone taps it.
            Refresh is always here because the browser version has no pull-to-refresh. */}
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <View style={{ flex: 1 }}>
            <Title hint="Saved sensor readings">Analytics</Title>
          </View>
          <IconButton icon="refresh" label={busy ?? 'Refresh'} disabled={loading || !api} onPress={refresh} />
          <IconButton icon="close" label="Close" onPress={close} />
        </View>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
          <StatusPill status={status} />
          <View aria-live="polite">{busy ? <Muted>{busy}</Muted> : null}</View>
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
            {/* Side by side when there is space, otherwise one above the other. */}
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: space.md }}>
              <View style={{ flexGrow: 1, flexBasis: 280 }}>
                <ModeTabs value={mode} onChange={setMode} />
              </View>
              <View style={{ flexGrow: 1, flexBasis: 280 }}>
                <RangePicker value={range} onChange={select} />
              </View>
            </View>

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

            {data ? <Results data={data} mode={mode} /> : null}
            {loading && !data ? (
              <Card>
                <Empty text="Loading readings…" />
              </Card>
            ) : null}
          </>
        ) : null}
      </View>
    </Screen>
  );
}

function Results({ data, mode }: { data: AnalyticsData; mode: AnalyticsMode }) {
  return (
    <>
      <Muted>
        {dateTime(data.start)} to {dateTime(data.end)}
      </Muted>
      {!data.series.some((s) => s.stats) ? (
        <Card>
          <Empty text="No readings in this period." />
        </Card>
      ) : mode === 'overview' ? (
        <Overview data={data} />
      ) : (
        <Detailed data={data} />
      )}
    </>
  );
}
