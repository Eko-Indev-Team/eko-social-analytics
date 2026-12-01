import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';

/** App-wide UI actions triggered from shared chrome (sidebar CTA, header) and pages. */
interface AppUiValue {
  /** Opens the New campaign page (/campaigns/new), always starting a fresh flow. */
  openCreateCampaign: () => void;
  mobileNavOpen: boolean;
  setMobileNavOpen: (open: boolean) => void;
  lastSyncedLabel: string;
  setLastSyncedLabel: (label: string) => void;
}

const AppUiContext = createContext<AppUiValue | null>(null);

export function AppUiProvider({ children, initialSyncLabel }: { children: ReactNode; initialSyncLabel: string }) {
  const navigate = useNavigate();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [lastSyncedLabel, setLastSyncedLabel] = useState(initialSyncLabel);
  // Every navigation gets a new location key, so the page's wizard restarts even when already on /campaigns/new.
  const openCreateCampaign = useCallback(() => navigate('/campaigns/new'), [navigate]);

  const value = useMemo(() => ({ openCreateCampaign, mobileNavOpen, setMobileNavOpen, lastSyncedLabel, setLastSyncedLabel }), [openCreateCampaign, mobileNavOpen, lastSyncedLabel]);
  return <AppUiContext.Provider value={value}>{children}</AppUiContext.Provider>;
}

export function useAppUi() {
  const ctx = useContext(AppUiContext);
  if (!ctx) throw new Error('useAppUi must be used inside <AppUiProvider>');
  return ctx;
}
