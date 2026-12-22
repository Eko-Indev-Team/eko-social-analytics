import { ApiError, apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import type { DashDays } from '@/types/dashboard';
import type { LiveReport } from '@/types/reportsLive';

/** Live workspace only (api mode): the demo build never calls it. */
export const reportsLiveService = {
  get: (days: DashDays) => apiClient.get<LiveReport>(`/reports/live?days=${days}`),

  /** Downloads the server's CSV (one row per figure, with its status; a missing figure is an empty cell). */
  async downloadCsv(days: DashDays): Promise<{ filename: string }> {
    let res: Response;
    try {
      res = await fetch(`${config.apiBaseUrl}/reports/live.csv?days=${days}`, { credentials: 'include' });
    } catch {
      throw new ApiError(`Cannot reach the NADIA API at ${config.apiBaseUrl}. Is the backend running?`, 0, 'network_error');
    }
    if (!res.ok) throw new ApiError(`Download failed (${res.status})`, res.status);
    const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '');
    const filename = match?.[1] ?? `nadia-performance-${days}d.csv`;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return { filename };
  },
};
