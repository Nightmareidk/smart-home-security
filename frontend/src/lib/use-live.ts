import { useEffect, useMemo, useState } from 'react';

import { useConnection } from './connection';
import { assumeOld, houseLink, moment, secondsBetween, type HouseLink, type Moment } from './freshness';
import type { LiveStatus } from './types';

/** The time now, updated every second, so readings get older on the screen even if nothing arrives. */
function useClock(): Moment {
  const [now, setNow] = useState(moment);
  useEffect(() => {
    const timer = setInterval(() => setNow(moment()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

export interface Live {
  /** null until the server has sent something. */
  live: LiveStatus | null;
  /** Seconds since `live` arrived. */
  elapsed: number;
  /** If the app can reach the server. */
  connected: boolean;
  link: HouseLink;
}

/**
 * How old everything is, right now. This draws again every second, so use it in a card and not in a whole screen.
 */
export function useLive(): Live {
  const { snapshot, live, received, status } = useConnection();
  const now = useClock();
  const shown = useMemo(() => live ?? (snapshot ? assumeOld(snapshot) : null), [live, snapshot]);
  const connected = status === 'live';
  return { live: shown, elapsed: received ? secondsBetween(received, now) : 0, connected, link: houseLink(shown, connected) };
}
