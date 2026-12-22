import { ApiError, apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import type { DashDays } from '@/types/dashboard';
import type { LiveReport, ReportRunDetail, SavedLiveReport, SavedLiveReportInput } from '@/types/reportsLive';

/** Fetches a server CSV with the session cookie and saves it under the server's file name. */
async function downloadFile(path: string, fallback: string): Promise<{ filename: string }> {
  let res: Response;
  try {
    res = await fetch(`${config.apiBaseUrl}${path}`, { credentials: 'include' });
  } catch {
    throw new ApiError(`Cannot reach the NADIA API at ${config.apiBaseUrl}. Is the backend running?`, 0, 'network_error');
  }
  if (!res.ok) throw new ApiError(`Download failed (${res.status})`, res.status);
  const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '');
  const filename = match?.[1] ?? fallback;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return { filename };
}

const saved = (id: string) => `/reports/saved-live/${encodeURIComponent(id)}`;

/** Live workspace only (api mode): the demo build never calls it. */
export const reportsLiveService = {
  get: (days: DashDays) => apiClient.get<LiveReport>(`/reports/live?days=${days}`),

  /** Downloads the server's CSV (one row per figure, with its status; a missing figure is an empty cell). */
  downloadCsv: (days: DashDays) => downloadFile(`/reports/live.csv?days=${days}`, `nadia-performance-${days}d.csv`),

  // P2-3 saved live reports
  listSaved: () => apiClient.get<SavedLiveReport[]>('/reports/saved-live'),
  getSaved: (id: string) => apiClient.get<SavedLiveReport>(saved(id)),
  createSaved: (body: SavedLiveReportInput) => apiClient.post<SavedLiveReport>('/reports/saved-live', body),
  updateSaved: (id: string, body: SavedLiveReportInput) => apiClient.put<SavedLiveReport>(saved(id), body),
  deleteSaved: (id: string) => apiClient.delete<void>(saved(id)),
  generateNow: (id: string) => apiClient.post<ReportRunDetail>(`${saved(id)}/runs`),
  getRun: (id: string, runId: string) => apiClient.get<ReportRunDetail>(`${saved(id)}/runs/${encodeURIComponent(runId)}`),
  /** The run's stored figures as CSV (what was generated and delivered, not a recalculation). */
  downloadRunCsv: (id: string, runId: string) =>
    downloadFile(`${saved(id)}/runs/${encodeURIComponent(runId)}/csv`, `nadia-report-${runId}.csv`),
  /** The same stored figures as an Excel workbook: the "Report" sheet holds exactly the CSV's cells. */
  downloadRunXlsx: (id: string, runId: string) =>
    downloadFile(`${saved(id)}/runs/${encodeURIComponent(runId)}/xlsx`, `nadia-report-${runId}.xlsx`),
};
