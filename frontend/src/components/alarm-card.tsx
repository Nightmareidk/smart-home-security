import { useRouter } from 'expo-router';
import { useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Button, Card, Label, Muted } from '@/components/ui';
import { ApiError, type Api } from '@/lib/api';
import { useConnection } from '@/lib/connection';
import { alarmText } from '@/lib/freshness';
import type { SilenceReason } from '@/lib/types';
import { useLive } from '@/lib/use-live';
import { colors } from '@/theme';

type Step =
  | { name: 'start' | 'checking' | 'confirm' | 'sending' | 'sent' }
  /** The server said no. */
  | { name: 'refused'; reasons: SilenceReason[] }
  /** It is certain that no command was sent. */
  | { name: 'not_sent'; text: string }
  /** The answer was lost, so nobody knows. */
  | { name: 'unsure'; text: string };

const START: Step = { name: 'start' };

/**
 * Silencing the alarm takes two steps, and only the server decides if it is allowed. It checks its safety rules both
 * times (see backend/app/alarm.py), so nothing depends on what this card shows or which buttons are disabled.
 */
export function AlarmCard() {
  const { api } = useConnection();
  const { live, elapsed, connected } = useLive();
  const router = useRouter();
  // A step only counts for the server it was made on. This is checked on every draw.
  const [saved, setSaved] = useState<{ api: Api | null; step: Step }>({ api, step: START });
  const step = saved.api === api ? saved.step : START;
  // Changes straight away, unlike the state above, so a quick second press cannot send anything.
  const busy = useRef<Api | null>(null);

  const go = (next: Step) => setSaved({ api, step: next });

  const run = async (first: Step, work: (server: Api) => Promise<Step>) => {
    if (!api || busy.current === api) return;
    busy.current = api;
    go(first);
    const next = await work(api);
    if (busy.current === api) busy.current = null;
    // Ignored if the person has changed to another server.
    setSaved((now) => (now.api === api ? { api, step: next } : now));
  };

  const check = () =>
    run({ name: 'checking' }, async (server): Promise<Step> => {
      try {
        const { can_silence: allowed, reasons } = await server.alarm();
        return allowed ? { name: 'confirm' } : { name: 'refused', reasons };
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          return { name: 'not_sent', text: 'This server cannot check if it is safe. Update it, then restart it.' };
        }
        return { name: 'not_sent', text: e instanceof ApiError ? e.message : 'Something went wrong.' };
      }
    });

  const silence = () =>
    run({ name: 'sending' }, async (server): Promise<Step> => {
      try {
        await server.silenceAlarm();
        return { name: 'sent' };
      } catch (e) {
        if (!(e instanceof ApiError) || e.status === 0) {
          return { name: 'unsure', text: e instanceof ApiError ? e.message : 'Something went wrong.' };
        }
        return e.reasons.length ? { name: 'refused', reasons: e.reasons } : { name: 'not_sent', text: e.message };
      }
    });

  const alarm = live?.devices.buzzer;
  return (
    <Card>
      <Label>Alarm</Label>
      <Text style={styles.text}>{alarm ? alarmText(alarm, elapsed, connected) : 'The alarm has not reported its state.'}</Text>
      {step.name === 'confirm' || step.name === 'sending' ? null : (
        <Button
          label={step.name === 'checking' ? 'Checking if it is safe…' : 'Silence alarm'}
          tone="quiet"
          disabled={!api || !connected || step.name === 'checking'}
          onPress={check}
        />
      )}
      {connected ? null : <Muted>Connection lost. You cannot silence the alarm from the app now.</Muted>}

      <View aria-live="polite">
        {step.name === 'confirm' || step.name === 'sending' ? (
          <View style={[styles.box, { borderColor: colors.danger }]}>
            <Text style={styles.title}>Silence the alarm?</Text>
            <Text style={styles.text}>
              Only do this after you have checked the house. It does not put out a fire or stop a gas leak, and the app cannot hear if the alarm stops.
            </Text>
            <Button
              label={step.name === 'sending' ? 'Sending…' : 'Yes, silence the alarm'}
              tone="danger"
              disabled={step.name === 'sending' || !connected}
              onPress={silence}
            />
            <Button label="Cancel" tone="quiet" disabled={step.name === 'sending'} onPress={() => go(START)} />
          </View>
        ) : null}

        {step.name === 'refused' ? (
          <View style={[styles.box, { borderColor: colors.warning }]}>
            <Text style={styles.title}>Not silenced. It is not safe yet.</Text>
            <Text style={styles.text}>No command was sent, because:</Text>
            {step.reasons.map((reason) => (
              <View key={reason.code} style={{ flexDirection: 'row', gap: 8 }}>
                <Text style={styles.text}>•</Text>
                <Text style={[styles.text, { flex: 1 }]}>{reason.message}</Text>
              </View>
            ))}
            {step.reasons.some((reason) => reason.code === 'critical_alert') ? (
              <Button label="See critical alerts" tone="quiet" onPress={() => router.push('/alerts')} />
            ) : null}
            <Button label="Close message" tone="quiet" onPress={() => go(START)} />
          </View>
        ) : null}

        {step.name === 'sent' ? (
          <View style={[styles.box, { borderColor: colors.info }]}>
            <Text style={styles.title}>Command sent</Text>
            <Text style={styles.text}>
              This does not mean that the alarm has stopped. Its last report is shown above. Check for yourself.
            </Text>
            <Button label="Close message" tone="quiet" onPress={() => go(START)} />
          </View>
        ) : null}

        {step.name === 'not_sent' || step.name === 'unsure' ? (
          <View style={[styles.box, { borderColor: colors.warning }]}>
            <Text style={styles.title}>{step.name === 'not_sent' ? 'The command was not sent' : 'The command may or may not have been sent'}</Text>
            <Text style={styles.text}>{step.text}</Text>
            {step.name === 'unsure' ? <Text style={styles.text}>Check the alarm yourself. The app does not try again by itself.</Text> : null}
            <Button label="Close message" tone="quiet" onPress={() => go(START)} />
          </View>
        ) : null}
      </View>
    </Card>
  );
}

const styles = StyleSheet.create({
  box: { borderWidth: 1, borderRadius: 14, padding: 12, gap: 8 },
  title: { color: colors.text, fontSize: 17, fontWeight: '700' },
  text: { color: colors.text, fontSize: 15 },
});
