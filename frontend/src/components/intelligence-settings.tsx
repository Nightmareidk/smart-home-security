// "JARVIS intelligence" in Settings: which language model, if any, Jarvis uses for questions its rules do not understand.
// The server decides what is allowed and saves the choice. This screen only asks, and shows what the server answered:
// it never says a change worked before the server has confirmed it.
import { useEffect, useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Label, Muted } from '@/components/ui';
import { ApiError, type Api } from '@/lib/api';
import {
  cloudLine,
  localLine,
  MODE_TITLES,
  modelName,
  modeOptions,
  ModeSettings,
  noticeText,
  privacyText,
  whyNot,
  type Line,
  type ModeScreen,
} from '@/lib/intelligence';
import { colors, radius, space } from '@/theme';

const TONES = { good: colors.accent, muted: colors.muted, warning: colors.warning };

const problem = (e: unknown) => ({ status: e instanceof ApiError ? e.status : 0, text: e instanceof ApiError ? e.message : 'Something went wrong.' });

export function IntelligenceSettings({ api }: { api: Api }) {
  const [screen, setScreen] = useState<ModeScreen | null>(null);
  const settings = useMemo(() => new ModeSettings(api, setScreen, problem), [api]);
  useEffect(() => {
    settings.load();
  }, [settings]);
  const { loaded, saving, asking, result } = screen ?? settings.state;
  const info = loaded.kind === 'ready' ? loaded.info : null;

  return (
    <Card>
      <Label>Jarvis intelligence</Label>
      <Muted>How Jarvis understands questions that its built-in rules do not. Commands and safety work the same in every mode.</Muted>

      {loaded.kind === 'loading' ? <Muted>Loading…</Muted> : null}
      {loaded.kind === 'older' ? (
        <Muted>This server is older and has no intelligence modes. Jarvis uses the server's own settings.</Muted>
      ) : null}
      {loaded.kind === 'failed' ? (
        <View style={{ gap: space.sm }}>
          <Text style={{ color: colors.danger, fontSize: 15 }}>Could not load the intelligence mode. {loaded.text}</Text>
          <Button label="Try again" tone="quiet" onPress={() => settings.load()} />
        </View>
      ) : null}

      {info ? (
        <>
          <View accessibilityRole="radiogroup" accessibilityLabel="Jarvis intelligence mode" style={{ gap: space.sm }}>
            {modeOptions(info).map((option) => {
              const selected = info.selected === option.mode;
              const allowed = !!info.modes[option.mode]?.allowed;
              const why = allowed ? null : whyNot(info.modes[option.mode]?.reason);
              const disabled = !allowed || !!saving;
              return (
                <Pressable
                  key={option.mode}
                  onPress={() => settings.choose(option.mode)}
                  disabled={disabled}
                  accessibilityRole="radio"
                  accessibilityLabel={option.title}
                  accessibilityHint={`${option.model}. ${option.description}${why ? ` Not available: ${why}` : ''}`}
                  accessibilityState={{ checked: selected, disabled }}
                  style={[styles.option, selected && styles.selected, !allowed && styles.unavailable]}>
                  <View style={[styles.radio, selected && styles.radioOn]}>{selected ? <View style={styles.radioDot} /> : null}</View>
                  <View style={{ flex: 1, gap: 2 }}>
                    <View style={styles.titleRow}>
                      <Text style={styles.title}>{option.title}</Text>
                      {saving === option.mode ? <Text style={styles.tag}>Saving…</Text> : selected ? <Text style={styles.tag}>Selected</Text> : null}
                    </View>
                    <Text style={styles.model}>{option.model}</Text>
                    <Text style={styles.description}>{option.description}</Text>
                    {why ? <Text style={styles.why}>{why}</Text> : null}
                  </View>
                </Pressable>
              );
            })}
          </View>

          {asking ? (
            <View style={styles.privacy} accessibilityRole="alert">
              <Text style={styles.privacyTitle}>Before you use {MODE_TITLES[asking]}</Text>
              <Text style={styles.description}>{privacyText(asking, info)}</Text>
              <Button label={`Use ${MODE_TITLES[asking]}`} onPress={() => settings.confirm()} disabled={!!saving} />
              <Button label="Cancel" tone="quiet" onPress={() => settings.cancel()} disabled={!!saving} />
            </View>
          ) : null}

          {noticeText(info) ? <Text style={{ color: colors.warning, fontSize: 14 }}>{noticeText(info)}</Text> : null}
          {result ? <Text style={{ color: result.ok ? colors.accent : colors.danger, fontSize: 15 }}>{result.text}</Text> : null}

          <View style={{ gap: 6, marginTop: space.xs }}>
            <ModelRow name={`Local AI · ${modelName(info.providers?.local.model, 'Qwen3 1.7B')}`} line={localLine(info.providers?.local, info.llm_enabled)} />
            <ModelRow name={`Cloud AI · ${modelName(info.providers?.cloud.model, 'GPT-OSS 20B')}`} line={cloudLine(info.providers?.cloud, info.llm_enabled)} />
            <Muted>
              {info.auto_cloud_fallback
                ? 'Automatic cloud fallback: permitted on the server.'
                : 'Automatic cloud fallback: not permitted on the server.'}{' '}
              Only the server's settings can allow the cloud.
            </Muted>
          </View>
        </>
      ) : null}
    </Card>
  );
}

function ModelRow({ name, line }: { name: string; line: Line }) {
  return (
    <View style={styles.modelRow} accessibilityLabel={`${name}: ${line.text}`}>
      <Text style={styles.modelName}>{name}</Text>
      <Text style={{ color: TONES[line.tone], fontSize: 14, flexShrink: 1, textAlign: 'right' }}>{line.text}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  option: {
    flexDirection: 'row',
    gap: space.md,
    alignItems: 'flex-start',
    minHeight: 48,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.cardAlt,
  },
  selected: { borderColor: colors.accent },
  unavailable: { opacity: 0.6 },
  radio: { width: 20, height: 20, borderRadius: 10, borderWidth: 2, borderColor: colors.muted, alignItems: 'center', justifyContent: 'center', marginTop: 2 },
  radioOn: { borderColor: colors.accent },
  radioDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.accent },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  title: { color: colors.text, fontSize: 16, fontWeight: '600', flexShrink: 1 },
  tag: { color: colors.accent, fontSize: 13, fontWeight: '600' },
  model: { color: colors.text, fontSize: 14 },
  description: { color: colors.muted, fontSize: 14 },
  why: { color: colors.warning, fontSize: 14 },
  privacy: { gap: space.sm, padding: space.md, borderRadius: radius.md, borderWidth: 1, borderColor: colors.warning, backgroundColor: colors.card },
  privacyTitle: { color: colors.text, fontSize: 16, fontWeight: '600' },
  modelRow: { flexDirection: 'row', justifyContent: 'space-between', gap: space.md, alignItems: 'flex-start' },
  modelName: { color: colors.muted, fontSize: 14, flexShrink: 1 },
});
