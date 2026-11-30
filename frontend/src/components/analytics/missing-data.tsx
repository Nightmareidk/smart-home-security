import { Ionicons } from '@expo/vector-icons';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Muted } from '@/components/ui';
import type { Gap } from '@/lib/chart';
import { duration, timeSpan } from '@/lib/format';
import { colors } from '@/theme';

const MOST_SHOWN = 5;

interface Props {
  /** Whose readings are missing, for screen readers. */
  title: string;
  gaps: Gap[];
  bucketSeconds: number;
  /** Says how much is missing straight away, instead of only in the details. */
  detailed?: boolean;
}

/** Says that readings are missing, and can show when. Shows nothing if no gap is long enough to be seen. */
export function MissingData({ title, gaps, bucketSeconds, detailed = false }: Props) {
  const [open, setOpen] = useState(false);
  if (gaps.length === 0) return null;

  // "At least", because a bucket with any reading in it is not counted, even if some of its time is missing.
  const total = gaps.reduce((sum, gap) => sum + gap.to - gap.from, 0);
  const atLeast = `No readings for at least ${duration(total)} in total, where the chart is empty.`;

  return (
    <View>
      <View style={styles.row}>
        <Ionicons aria-hidden name="information-circle-outline" size={18} color={colors.muted} />
        <Text style={styles.message}>{detailed ? atLeast : 'Some sensor readings are missing during this period.'}</Text>
        <Pressable
          role="button"
          aria-expanded={open}
          aria-label={`${open ? 'Hide' : 'Show'} missing times: ${title}`}
          onPress={() => setOpen(!open)}
          style={styles.toggle}>
          <Text style={styles.toggleText}>{open ? 'Hide' : 'Details'}</Text>
          <Ionicons name={open ? 'chevron-up' : 'chevron-down'} size={16} color={colors.text} />
        </Pressable>
      </View>

      {open ? (
        <View aria-live="polite" style={styles.details}>
          {detailed ? null : <Muted>{atLeast}</Muted>}
          {gaps.slice(0, MOST_SHOWN).map((gap) => (
            <Text key={gap.from} style={styles.time}>
              {timeSpan(gap.from, gap.to)}
            </Text>
          ))}
          {gaps.length > MOST_SHOWN ? <Muted>{`And ${gaps.length - MOST_SHOWN} more.`}</Muted> : null}
          <Muted>{`Readings are grouped into times of up to ${duration(bucketSeconds)}, so each gap may be longer than this, and shorter gaps may not show.`}</Muted>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  // The button is 48 px high so it is easy to tap. The negative space uses the gaps around it, not extra room.
  row: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: -8, marginBottom: -10 },
  message: { flex: 1, color: colors.muted, fontSize: 14 },
  toggle: { flexDirection: 'row', alignItems: 'center', gap: 4, minHeight: 48, paddingLeft: 8 },
  toggleText: { color: colors.text, fontSize: 14, fontWeight: '600' },
  details: { gap: 6, paddingLeft: 26, paddingTop: 12, paddingBottom: 4 },
  time: { color: colors.text, fontSize: 14 },
});
