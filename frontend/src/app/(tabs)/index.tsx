import { useRouter } from 'expo-router';
import { Text, View } from 'react-native';

import { CriticalSummary } from '@/components/critical-alerts';
import { ClimateCard, ConnectionNotice, MoldCard, QuickControls, SafetyCard, SecurityCard, SoilCard } from '@/components/live-readings';
import { StatusPill } from '@/components/status-pill';
import { Button, Card, Label, Muted, Screen, Title } from '@/components/ui';
import { otherAlerts } from '@/lib/alerts';
import { ALERT_TITLE, timeAgo } from '@/lib/format';
import { useConnection } from '@/lib/connection';
import { colors, severityColor } from '@/theme';

export default function Home() {
  const { status, alerts } = useConnection();
  const router = useRouter();
  const latest = otherAlerts(alerts).find((a) => !a.acknowledged);

  return (
    <Screen>
      <View style={{ gap: 8 }}>
        <Title>Home</Title>
        <StatusPill status={status} />
      </View>

      {status === 'unconfigured' ? (
        <Card>
          <Muted>Set the server address to connect to the house.</Muted>
          <Button label="Open settings" onPress={() => router.push('/settings')} />
        </Card>
      ) : null}

      {/* Danger first, and always in the same place. */}
      <ConnectionNotice />
      <CriticalSummary />
      <SafetyCard />
      <MoldCard />
      <ClimateCard />
      <SoilCard />
      <SecurityCard />

      <QuickControls />

      {latest ? (
        <Card style={{ borderColor: severityColor[latest.severity] }}>
          <Label>{ALERT_TITLE[latest.type] ?? latest.type}</Label>
          <Text style={{ color: colors.text, fontSize: 16 }}>{latest.message}</Text>
          <Muted>{timeAgo(latest.ts)}</Muted>
        </Card>
      ) : null}

      <Button label="Analytics" tone="quiet" onPress={() => router.push('/analytics')} />
      <Button label="Lab results" tone="quiet" onPress={() => router.push('/lab')} />
      <Button label="Settings" tone="quiet" onPress={() => router.push('/settings')} />
    </Screen>
  );
}
