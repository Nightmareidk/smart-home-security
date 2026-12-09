// "Conversation history" in Settings (Stage 2.5): whether Jarvis saves conversations on the server, and for how long.
// The server decides what is saved (text only, never recordings or secrets). Shared by everyone with the token.
import { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Card, Label, Muted } from '@/components/ui';
import { ApiError, type Api } from '@/lib/api';
import type { HistorySettings } from '@/lib/types';
import { colors, radius, space } from '@/theme';

export const RETENTION_CHOICES = [7, 30, 90];

export function HistorySettingsCard({ api }: { api: Api }) {
  const [settings, setSettings] = useState<HistorySettings | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [clearing, setClearing] = useState(false);

  useEffect(() => {
    api.history().then(
      (h) => setSettings({ enabled: h.enabled, retention_days: h.retention_days }),
      () => setSettings(null), // an older server: no saved conversations
    );
  }, [api]);

  const save = useCallback(
    async (next: HistorySettings) => {
      try {
        setSettings(await api.setHistorySettings(next.enabled, next.retention_days));
        setMessage({ ok: true, text: next.enabled ? `Saved. Conversations are kept for ${next.retention_days} days.` : 'Saved. New conversations are not saved.' });
      } catch (e) {
        setMessage({ ok: false, text: e instanceof ApiError ? e.message : 'Could not save.' });
      }
    },
    [api],
  );

  if (!settings) return null;
  return (
    <Card>
      <Label>Conversation history</Label>
      <Muted>Jarvis can keep your conversations (text only, never recordings or passwords) so you can open them again. Everyone who uses this server with its token can see them.</Muted>
      <Pressable
        onPress={() => save({ ...settings, enabled: !settings.enabled })}
        accessibilityRole="switch"
        accessibilityLabel="Save conversations"
        accessibilityState={{ checked: settings.enabled }}
        style={styles.row}>
        <Text style={styles.title}>Save conversations</Text>
        <View style={[styles.track, settings.enabled && styles.trackOn]}>
          <View style={[styles.knob, settings.enabled && styles.knobOn]} />
        </View>
      </Pressable>
      {settings.enabled ? (
        <View accessibilityRole="radiogroup" accessibilityLabel="Keep conversations for" style={styles.choices}>
          {RETENTION_CHOICES.map((days) => {
            const on = settings.retention_days === days;
            return (
              <Pressable
                key={days}
                onPress={() => save({ ...settings, retention_days: days })}
                accessibilityRole="radio"
                accessibilityLabel={`Keep for ${days} days`}
                accessibilityState={{ checked: on }}
                style={[styles.choice, on && styles.choiceOn]}>
                <Text style={{ color: on ? colors.accentText : colors.text, fontWeight: '600' }}>{days} days</Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
      <Pressable
        onPress={async () => {
          if (!clearing) return setClearing(true);
          setClearing(false);
          try {
            const r = await api.clearHistory();
            setMessage({ ok: true, text: `Deleted ${r.deleted} saved ${r.deleted === 1 ? 'conversation' : 'conversations'}.` });
          } catch (e) {
            setMessage({ ok: false, text: e instanceof ApiError ? e.message : 'Could not delete.' });
          }
        }}
        accessibilityRole="button"
        accessibilityLabel={clearing ? 'Press again to delete every saved conversation' : 'Delete all saved conversations'}
        style={styles.clear}>
        <Text style={{ color: colors.danger, fontWeight: '600' }}>{clearing ? 'Press again to delete them all' : 'Delete all saved conversations'}</Text>
      </Pressable>
      {message ? <Text style={{ color: message.ok ? colors.accent : colors.danger, fontSize: 14 }}>{message.text}</Text> : null}
    </Card>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 48 },
  title: { color: colors.text, fontSize: 16, fontWeight: '600' },
  track: { width: 46, height: 28, borderRadius: 14, backgroundColor: colors.cardAlt, borderWidth: 1, borderColor: colors.border, padding: 2 },
  trackOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  knob: { width: 22, height: 22, borderRadius: 11, backgroundColor: colors.muted },
  knobOn: { backgroundColor: colors.accentText, marginLeft: 18 },
  choices: { flexDirection: 'row', gap: space.sm, flexWrap: 'wrap' },
  choice: { minHeight: 44, minWidth: 80, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 12 },
  choiceOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  clear: { minHeight: 48, justifyContent: 'center' },
});
