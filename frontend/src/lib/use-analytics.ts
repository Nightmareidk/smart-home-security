import { useCallback, useEffect, useState } from 'react';

import { ApiError, type Api } from './api';
import type { Analytics, AnalyticsRange } from './types';

// A new object is made for every request, even for the same range, so each one can be told apart.
interface Request {
  range: AnalyticsRange;
}

interface Problem {
  status: number;
  message: string;
}

interface Answer {
  api: Api;
  request: Request;
  data: Analytics | null;
  error: Problem | null;
}

function describeProblem(e: unknown): Problem {
  if (!(e instanceof ApiError)) return { status: 0, message: 'Something went wrong.' };
  if (e.status === 404) return { status: 404, message: 'This server does not have analytics yet. Update it, then restart it.' };
  return { status: e.status, message: e.message };
}

/**
 * Loads the sensor history for one range at a time.
 *
 * An answer is only shown for the server (`api`) and range it was asked for. This is checked on every draw, so
 * changing either one hides the old numbers straight away, and late answers are ignored. If a refresh fails,
 * the earlier numbers for the same server and range are kept, together with the error.
 */
export function useAnalytics(api: Api | null) {
  const [request, setRequest] = useState<Request>({ range: '24h' });
  const [answer, setAnswer] = useState<Answer | null>(null);

  useEffect(() => {
    if (!api) return;
    let current = true;
    const finish = (data: Analytics | null, error: Problem | null) => {
      if (!current) return;
      setAnswer((old) => {
        const earlier = old?.api === api && old.request.range === request.range ? old.data : null;
        return { api, request, data: data ?? earlier, error };
      });
    };
    api.analytics(request.range).then(
      (data) => finish(data, null),
      (e) => finish(null, describeProblem(e)),
    );
    return () => {
      current = false;
    };
  }, [api, request]);

  const select = useCallback(
    (range: AnalyticsRange) => setRequest((old) => (old.range === range ? old : { range })),
    [],
  );
  const refresh = useCallback(() => setRequest((old) => ({ range: old.range })), []);

  const matching = answer !== null && answer.api === api && answer.request.range === request.range ? answer : null;
  const loading = api !== null && matching?.request !== request;
  return {
    range: request.range,
    data: matching?.data ?? null,
    error: loading ? null : (matching?.error ?? null),
    loading,
    select,
    refresh,
  };
}
