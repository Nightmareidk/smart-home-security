import { useState } from 'react';

import { AlertCard, CriticalList } from '@/components/critical-alerts';
import { ConnectionNotice } from '@/components/live-readings';
import { Label, Muted, Screen, Title } from '@/components/ui';
import { otherAlerts } from '@/lib/alerts';
import { useConnection } from '@/lib/connection';

export default function Alerts() {
  const { alerts, alertsStatus, refreshAlerts, status } = useConnection();
  const [refreshing, setRefreshing] = useState(false);
  const others = otherAlerts(alerts);

  return (
    <Screen
      refreshing={refreshing}
      onRefresh={async () => {
        setRefreshing(true);
        await refreshAlerts();
        setRefreshing(false);
      }}>
      <Title>Alerts</Title>
      <ConnectionNotice />
      <CriticalList />

      <Label>Other recent alerts</Label>
      {alertsStatus === 'loading' ? <Muted>Loading alerts…</Muted> : null}
      {alertsStatus === 'failed' ? <Muted>The recent alerts could not be loaded. Some may be missing.</Muted> : null}
      {alertsStatus === 'ready' && status === 'live' && others.length === 0 ? <Muted>There are no other recent alerts.</Muted> : null}
      {others.map((alert) => (
        <AlertCard key={alert.id} alert={alert} />
      ))}
    </Screen>
  );
}
