import { apiClient } from '@/lib/api/client';

/** Chat with NADIA (backend: app/chat, routes /chat/*). Cards are plain JSON the panel renders (see features/chat/ChatCards). */
export type ChatTier = 'instant' | 'cache' | 'waiting' | 'claude' | 'fallback';
export type ChatLang = 'en' | 'hinglish' | 'hi';

export interface ChatCard {
  type: 'stats' | 'ranking' | 'compare' | 'lead' | 'agents' | 'tables' | 'pages' | 'creative' | 'notice' | 'link' | 'confirm' | 'claude';
  [key: string]: unknown;
}

export interface ChatReply {
  tier: ChatTier;
  lang: ChatLang;
  text: string;
  cards: ChatCard[];
  ms: number;
  suggestions: string[];
  intent?: string;
  question_id?: string;
  status?: 'waiting' | 'asking' | 'answered' | 'failed';
  waited?: number;
  reason?: string;
}

export interface ChatSummary {
  snapshot: {
    leads: number;
    leads_facebook: number;
    /** Meta-ad leads whose platform was not recorded, included in leads_facebook (as on the Leads page). */
    leads_facebook_unrecorded?: number;
    leads_instagram: number;
    leads_kiosk: number;
    qualified: number;
    top_campaign: string | null;
    ads: number;
    ads_delivered: number;
    spend: number;
    ad_leads: number;
    cpl: number | null;
    best_ad: { name: string; leads: number; cpl: number | null } | null;
    agents_on: number;
    agents_total: number;
  };
  suggestions: { en: string[]; hinglish: string[] };
  claude: { enabled: boolean; online: boolean; blocked: string | null; calls_day: number; calls_day_cap: number; calls_5h: number; calls_5h_cap: number };
  can: { manage_agents: boolean; see_names: boolean };
  ms: number;
}

export interface ChatAction {
  kind: 'agent_toggle';
  key: string;
  enabled: boolean;
  lang?: ChatLang;
}

export const chatService = {
  summary: () => apiClient.get<ChatSummary>('/chat/summary'),
  ask: (question: string) => apiClient.post<ChatReply>('/chat/ask', { question }),
  question: (id: string) => apiClient.get<ChatReply>(`/chat/questions/${encodeURIComponent(id)}`),
  confirm: (action: ChatAction) => apiClient.post<ChatReply>('/chat/confirm', { action }),
};
