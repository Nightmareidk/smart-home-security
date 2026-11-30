import { Children, type ReactNode } from 'react';
import { useWindowDimensions, View } from 'react-native';

import { space } from '@/theme';

interface Props {
  children: ReactNode;
  /** The screen widths, in px, where a second, third (and so on) column is added. */
  columnsFrom: number[];
}

/** Puts cards side by side on wide screens. Reading order, and screen reader order, stay left to right by row. */
export function CardGrid({ children, columnsFrom }: Props) {
  const { width } = useWindowDimensions();
  const columns = 1 + columnsFrom.filter((from) => width >= from).length;
  const cards = Children.toArray(children);
  const rows = Array.from({ length: Math.ceil(cards.length / columns) }, (_, row) => cards.slice(row * columns, (row + 1) * columns));

  return (
    <View style={{ gap: space.md }}>
      {rows.map((row, i) => (
        <View key={i} style={{ flexDirection: 'row', gap: space.md }}>
          {Array.from({ length: columns }, (_, column) => (
            // Empty spaces keep the cards in the last row the same width as the rest.
            <View key={column} style={{ flex: 1 }}>
              {row[column]}
            </View>
          ))}
        </View>
      ))}
    </View>
  );
}
