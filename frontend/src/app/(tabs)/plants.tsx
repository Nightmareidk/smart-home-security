import { SoilCard } from '@/components/live-readings';
import { Button, Card, Label, Muted, Screen, SwitchRow, Title } from '@/components/ui';
import { useConnection } from '@/lib/connection';

const WATER_SECONDS = 10;

export default function Plants() {
  const { snapshot, act } = useConnection();
  const pumpOn = snapshot?.actuators.pump;

  return (
    <Screen>
      <Title>Plants</Title>

      <SoilCard meters />

      <Card>
        <Label>Watering</Label>
        <Muted>The pump runs for {WATER_SECONDS} seconds, then stops by itself.</Muted>
        <Button
          label={pumpOn ? 'Watering…' : 'Water now'}
          disabled={!!pumpOn}
          onPress={() => act((api) => api.setActuator('pump', 'on', WATER_SECONDS))}
        />
      </Card>

      <Card>
        <Label>Light</Label>
        <SwitchRow
          label="Grow light"
          value={snapshot?.actuators.growlight}
          onChange={(on) => act((api) => api.setActuator('growlight', on ? 'on' : 'off'))}
        />
      </Card>
    </Screen>
  );
}
