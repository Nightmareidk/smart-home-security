import { Ionicons } from '@expo/vector-icons';
import type { ComponentProps } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { AnalyticsRange } from '@/lib/types';
import { colors, radius } from '@/theme';

export type AnalyticsMode = 'overview' | 'detailed';

const MODES: { value: AnalyticsMode; label: string }[] = [
  { value: 'overview', label: 'Overview' },
  { value: 'detailed', label: 'Detailed' },
];

const RANGES: { value: AnalyticsRange; label: string }[] = [
  { value: '1h', label: '1 hour' },
  { value: '24h', label: '24 hours' },
  { value: '7d', label: '7 days' },
];

/** Switches between two views of the same data. */
export function ModeTabs({ value, onChange }: { value: AnalyticsMode; onChange: (mode: AnalyticsMode) => void }) {
  return (
    <View role="tablist" aria-label="Analytics view" style={styles.tabs}>
      {MODES.map((m) => {
        const on = m.value === value;
        return (
          <Pressable
            key={m.value}
            role="tab"
            aria-selected={on}
            aria-label={m.label}
            onPress={() => onChange(m.value)}
            style={[styles.tab, on && styles.tabOn]}>
            <Text style={[styles.tabText, { color: on ? colors.text : colors.muted }]}>{m.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

/** Changes which data is loaded. */
export function RangePicker({ value, onChange }: { value: AnalyticsRange; onChange: (range: AnalyticsRange) => void }) {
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
            style={[styles.range, on && styles.rangeOn]}>
            <Text style={{ color: on ? colors.accentText : colors.text, fontWeight: '600' }}>{r.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

interface IconButtonProps {
  icon: ComponentProps<typeof Ionicons>['name'];
  /** What it does, for screen readers. */
  label: string;
  onPress: () => void;
  disabled?: boolean;
}

export function IconButton({ icon, label, onPress, disabled = false }: IconButtonProps) {
  return (
    <Pressable
      role="button"
      aria-label={label}
      aria-disabled={disabled}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.iconButton, { opacity: disabled ? 0.4 : pressed ? 0.8 : 1 }]}>
      <Ionicons name={icon} size={22} color={colors.text} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', padding: 4, borderRadius: radius.md + 4, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border },
  tab: { flex: 1, minHeight: 48, alignItems: 'center', justifyContent: 'center', borderRadius: radius.md },
  tabOn: { backgroundColor: colors.border },
  tabText: { fontSize: 16, fontWeight: '700' },
  range: { flex: 1, alignItems: 'center', justifyContent: 'center', minHeight: 48, borderRadius: radius.md, backgroundColor: colors.cardAlt, borderWidth: 1, borderColor: colors.border },
  rangeOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  iconButton: { width: 48, height: 48, alignItems: 'center', justifyContent: 'center', borderRadius: radius.md, backgroundColor: colors.cardAlt },
});
