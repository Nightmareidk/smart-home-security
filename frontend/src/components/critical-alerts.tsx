import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Button, Card, Label, Muted } from '@/components/ui';
import { criticalToShow, PAGE } from '@/lib/alerts';
import { useConnection } from '@/lib/connection';
import { ALERT_TITLE, timeAgo } from '@/lib/format';
import type { Alert } from '@/lib/types';
import { colors, severityColor } from '@/theme';

/** One alert. Pressing "Got it" only says that someone has seen it. */
export function AlertCard({ alert }: { alert: Alert }) {
  const { acknowledge } = useConnection();
  const [state, setState] = useState<'idle' | 'saving' | 'failed'>('idle');
  const critical = alert.severity === 'critical' && !alert.acknowledged;

  const gotIt = async () => {
    setState('saving');
    setState((await acknowledge(alert.id)) ? 'idle' : 'failed');
  };

  return (
    <Card
      style={{
        borderColor: alert.acknowledged ? colors.border : severityColor[alert.severity],
        borderWidth: critical ? 2 : 1,
        opacity: alert.acknowledged ? 0.6 : 1,
      }}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <Label>{ALERT_TITLE[alert.type] ?? alert.type}</Label>
        <Muted>{timeAgo(alert.ts)}</Muted>
      </View>
      <Text style={styles.text}>{alert.message}</Text>
      {state === 'failed' ? (
        <Text role="alert" style={{ color: colors.warning, fontSize: 14 }}>
          This was not saved, so the alert is still open. Check the connection and try again.
        </Text>
      ) : null}
      {alert.acknowledged ? null : <Button label="Got it" tone="quiet" disabled={state === 'saving'} onPress={gotIt} />}
    </Card>
  );
}

function Heading({ text, color = colors.danger }: { text: string; color?: string }) {
  return (
    <View style={styles.heading}>
      <Ionicons aria-hidden name="alert-circle" size={22} color={color} />
      <Text accessibilityRole="header" style={[styles.title, { color, flex: 1 }]}>
        {text}
      </Text>
    </View>
  );
}

const howMany = (total: number, exact: boolean) => `${exact ? '' : 'At least '}${total} open critical ${total === 1 ? 'alert' : 'alerts'}`;

/** For the Home screen. Shows nothing if there are none, which does not mean that the house is safe. */
export function CriticalSummary() {
  const { critical, alerts, status } = useConnection();
  const router = useRouter();
  const { alerts: shown, total, exact } = criticalToShow(critical, alerts, status === 'live');
  if (total === 0 && critical.status !== 'failed') return null;
  const latest = shown[0];
  return (
    <Card style={{ borderColor: total ? colors.danger : colors.warning, borderWidth: total ? 2 : 1 }}>
      <View role="alert">
        <Heading text={total ? howMany(total, exact) : 'Critical alerts could not be checked'} color={total ? colors.danger : colors.warning} />
      </View>
      {latest ? (
        <Text style={styles.text}>
          {ALERT_TITLE[latest.type] ?? latest.type}: {latest.message} <Text style={{ color: colors.muted }}>({timeAgo(latest.ts)})</Text>
        </Text>
      ) : null}
      {critical.status === 'failed' ? <Muted>There may be more. {critical.error}</Muted> : null}
      <Button label="See critical alerts" tone={total ? 'danger' : 'quiet'} onPress={() => router.push('/alerts')} />
    </Card>
  );
}

/** For the Alerts screen: every open critical alert, however many newer alerts there are. */
export function CriticalList() {
  const { critical, alerts, status, refreshAlerts, loadMoreCritical } = useConnection();
  const [busy, setBusy] = useState(false);
  const { alerts: shown, total, exact } = criticalToShow(critical, alerts, status === 'live');
  const left = total - shown.length;

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    await work();
    setBusy(false);
  };

  return (
    <View style={{ gap: 12 }}>
      {total > 0 ? (
        <>
          <Heading text={howMany(total, exact)} />
          <Muted>Got it means that you have seen an alert. It does not mean that the danger is over.</Muted>
        </>
      ) : null}
      {critical.status === 'loading' ? <Muted>Checking for critical alerts…</Muted> : null}
      {critical.status === 'failed' ? (
        <Card style={{ borderColor: colors.warning }}>
          <View role="alert" style={{ gap: 4 }}>
            <Text style={[styles.title, { color: colors.warning }]}>{total ? 'There may be more critical alerts' : 'Critical alerts could not be checked'}</Text>
            <Text style={styles.text}>{critical.error}</Text>
          </View>
          <Button label={busy ? 'Trying…' : 'Try again'} tone="quiet" disabled={busy} onPress={() => run(refreshAlerts)} />
        </Card>
      ) : null}
      {critical.status === 'ready' && !exact ? <Muted>The app cannot check for new critical alerts now. There may be more.</Muted> : null}
      {exact && total === 0 ? <Muted>There are no open critical alerts. This does not prove that the house is safe.</Muted> : null}
      {shown.map((alert) => (
        <AlertCard key={alert.id} alert={alert} />
      ))}
      {critical.status === 'ready' && left > 0 ? (
        <Button
          label={busy ? 'Loading…' : `Show ${Math.min(left, PAGE)} more critical ${left === 1 ? 'alert' : 'alerts'} (${left} left)`}
          tone="quiet"
          disabled={busy}
          onPress={() => run(loadMoreCritical)}
        />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  heading: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { fontSize: 18, fontWeight: '700' },
  text: { color: colors.text, fontSize: 16 },
});
