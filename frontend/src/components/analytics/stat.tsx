import { StyleSheet, Text, View } from 'react-native';

import { Muted } from '@/components/ui';
import { num } from '@/lib/format';
import { colors } from '@/theme';

/** One labelled value. Use a few of them side by side in a row. */
export function Stat({ label, value, unit }: { label: string; value: number; unit: string }) {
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
  value: { color: colors.text, fontSize: 20, fontWeight: '700' },
  unit: { color: colors.muted, fontSize: 14, fontWeight: '500' },
});
