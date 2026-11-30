import { Pill } from '@/components/ui';
import type { Status } from '@/lib/connection';
import { useLive } from '@/lib/use-live';
import { colors } from '@/theme';

const LABEL: Record<Status, [string, string]> = {
  unconfigured: ['Not set up', colors.warning],
  connecting: ['Connecting', colors.warning],
  // Not green: this is only about the connection, so it must not look as if the house is safe.
  live: ['Connected', colors.info],
  offline: ['Offline, retrying', colors.danger],
  unauthorised: ['Wrong token', colors.danger],
};

/** The app can be connected to the server while the server is not connected to the house. */
export function StatusPill({ status }: { status: Status }) {
  const { link } = useLive();
  const [text, color] = status === 'live' && link === 'house_lost' ? ['House not connected', colors.warning] : LABEL[status];
  return <Pill text={text} color={status === 'live' && link === 'unknown' ? colors.warning : color} />;
}
