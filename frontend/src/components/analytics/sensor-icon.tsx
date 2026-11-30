import { Feather, Ionicons } from '@expo/vector-icons';
import { View } from 'react-native';

import type { SensorInfo } from '@/lib/sensors';
import { radius } from '@/theme';

const SIZE = 40;

/** Decoration only: the sensor's name is always written beside it, so screen readers skip it. */
export function SensorIcon({ info }: { info: SensorInfo }) {
  return (
    <View aria-hidden style={{ width: SIZE, height: SIZE, alignItems: 'center', justifyContent: 'center' }}>
      <View style={{ position: 'absolute', width: SIZE, height: SIZE, borderRadius: radius.md, backgroundColor: info.color, opacity: 0.16 }} />
      {info.icon === 'wind' ? (
        <Feather name="wind" size={21} color={info.color} />
      ) : (
        <Ionicons name={info.icon} size={22} color={info.color} />
      )}
    </View>
  );
}
