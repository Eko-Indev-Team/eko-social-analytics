import { apiClient } from '@/lib/api/client';
import type { LiveAudience } from '@/types/audienceLive';

/** Live workspace only (api mode): the demo build never calls it. */
export const audienceLiveService = {
  get: (days = 28) => apiClient.get<LiveAudience>(`/audience/live?days=${days}`),
};
