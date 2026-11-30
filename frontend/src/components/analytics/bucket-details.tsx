import { StyleSheet, Text, View } from 'react-native';

import { IconButton } from '@/components/analytics/controls';
import { Stat } from '@/components/analytics/stat';
import { Muted } from '@/components/ui';
import type { Bucket, Gap } from '@/lib/chart';
import { timeSpan } from '@/lib/format';
import type { SensorInfo } from '@/lib/sensors';
import { readingCount } from '@/lib/summaries';
import { colors, radius } from '@/theme';

interface Props {
  info: SensorInfo;
  bucket: Bucket;
  /** The gap this bucket is in, when it has no readings. */
  gap: Gap | null;
  /** Null when there is nothing further in that direction. */
  onEarlier: (() => void) | null;
  onLater: (() => void) | null;
  onClose: () => void;
}

/** The exact values for the chosen time. The buttons also let people use a keyboard or screen reader. */
export function BucketDetails({ info, bucket, gap, onEarlier, onLater, onClose }: Props) {
  const { point, from, to } = bucket;
  return (
    <View style={styles.panel}>
      <View aria-live="polite" style={{ gap: 8 }}>
        <Text style={styles.time}>{timeSpan(from, to)}</Text>
        {point ? (
          <>
            <View style={styles.row}>
              <Stat label="Average" value={point.avg} unit={info.unit} />
              <Stat label="Min" value={point.min} unit={info.unit} />
              <Stat label="Max" value={point.max} unit={info.unit} />
            </View>
            <Muted>
              {point.count === 1
                ? 'From 1 saved reading.'
                : `From ${readingCount(point.count)} saved in this time. The average is not one exact measurement.`}
            </Muted>
          </>
        ) : (
          <>
            <Text style={styles.missing}>No saved readings in this time.</Text>
            {gap && gap.to - gap.from > to - from ? <Muted>{`It is part of a longer gap: ${timeSpan(gap.from, gap.to)}.`}</Muted> : null}
          </>
        )}
      </View>
      <View style={styles.row}>
        <IconButton icon="chevron-back" label={`Earlier time: ${info.title}`} disabled={!onEarlier} onPress={() => onEarlier?.()} />
        <IconButton icon="chevron-forward" label={`Later time: ${info.title}`} disabled={!onLater} onPress={() => onLater?.()} />
        <View style={{ flex: 1 }} />
        <IconButton icon="close" label={`Close details: ${info.title}`} onPress={onClose} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  panel: { gap: 8, padding: 12, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.bg },
  row: { flexDirection: 'row', gap: 8 },
  time: { color: colors.text, fontSize: 16, fontWeight: '700' },
  missing: { color: colors.text, fontSize: 16 },
});
