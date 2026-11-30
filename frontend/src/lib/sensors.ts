// What the app knows about each kind of sensor reading. Both analytics modes use this, so names, units,
// colours and scales always match.
import { sensorColors } from '@/theme';

export type SensorIconName = 'thermometer-outline' | 'water-outline' | 'wind' | 'leaf-outline';

export interface SensorInfo {
  /** A short name for a card, for example "Plant 1". */
  name: string;
  /** What was measured, at the start of a sentence, for example "Soil moisture". */
  subject: string;
  /** The full name, for example "Soil moisture: plant 1". */
  title: string;
  icon: SensorIconName;
  color: string;
  /** Beside a large number. */
  unit: string;
  /** After each number in a sentence, for example "21.3°C to 26.7°C". */
  unitEach: string;
  /** Only after the last number in a sentence, for example "71.0 to 89.0 out of 100". */
  unitEnd: string;
  /** Beside the value axis of a chart. */
  axisUnit: string;
  /** "fixed" is 0 to 100. "auto" fits the data. */
  scale: 'fixed' | 'auto';
  /** What an Overview card says: how far the values ranged, or when they were highest and lowest. */
  summary: 'range' | 'times';
  hint?: string;
}

const PERCENT = { unit: '%', unitEach: '%', unitEnd: '', axisUnit: '%', scale: 'fixed', summary: 'times' } as const;

/** Null for anything the app does not know how to show. */
export function sensorInfo(metric: string): SensorInfo | null {
  switch (metric) {
    case 'temp_c':
      return {
        name: 'Temperature',
        subject: 'Temperature',
        title: 'Temperature',
        icon: 'thermometer-outline',
        color: sensorColors.temperature,
        unit: '°C',
        unitEach: '°C',
        unitEnd: '',
        axisUnit: '°C',
        scale: 'auto',
        summary: 'range',
      };
    case 'humidity':
      return { name: 'Humidity', subject: 'Humidity', title: 'Humidity', icon: 'water-outline', color: sensorColors.humidity, ...PERCENT };
    case 'iaq':
      return {
        name: 'Air quality',
        subject: 'The score',
        title: 'Air quality',
        icon: 'wind',
        color: sensorColors.air,
        unit: '/ 100',
        unitEach: '',
        unitEnd: ' out of 100',
        axisUnit: 'Score out of 100',
        scale: 'fixed',
        summary: 'range',
        hint: 'A score from 0 (bad) to 100 (good). Higher is better.',
      };
  }
  const plant = /^soil_(\d+)$/.exec(metric)?.[1];
  if (plant === undefined) return null;
  return {
    name: `Plant ${plant}`,
    subject: 'Soil moisture',
    title: `Soil moisture: plant ${plant}`,
    icon: 'leaf-outline',
    color: sensorColors.soil,
    ...PERCENT,
  };
}
