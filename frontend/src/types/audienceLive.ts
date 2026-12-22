/** `GET /audience/live` (Batch 14, P1-2): synced Instagram follower data per account. Never sample data. */
export interface FollowerChange {
  status: 'ok' | 'unavailable';
  value: number | null;
  fromDate: string | null;
  toDate: string | null;
  reason: string | null;
}

export interface LiveAudienceAccount {
  id: string;
  username: string;
  name: string | null;
  profilePictureUrl: string | null;
  /** Profile count read at the last sync; null = never read (not zero). */
  followersCount: number | null;
  followsCount: number | null;
  profileFetchedAt: string | null;
  lastSyncedAt: string | null;
  followerChange: FollowerChange;
  /** One point per UTC day; value null = no sync stored a count that day (a gap). */
  followerSeries: Array<{ date: string; value: number | null }>;
  observedDays: number;
  demographics: { status: 'not_synced'; reason: string };
}

export interface LiveAudience {
  source: 'instagram_api';
  days: number;
  syncedAt: string | null;
  accounts: LiveAudienceAccount[];
  note: string;
}
