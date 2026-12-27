import { useAuth } from '@/app/AuthContext';
import { config } from '@/lib/config';

/**
 * Where the data on screen comes from (P0-4):
 * - `demo-build`: the browser-only demo (VITE_DATA_SOURCE=demo), sample data from src/data;
 * - `demo-workspace`: api mode, the server says this workspace is a demo workspace (`workspace.isDemo === true`);
 * - `live`: api mode, any other workspace. Fail closed: unknown means live, so sample views are never shown as real.
 */
export type WorkspaceMode = 'demo-build' | 'demo-workspace' | 'live';

export function workspaceModeOf(dataSource: string, isDemo: boolean | undefined): WorkspaceMode {
  if (dataSource !== 'api') return 'demo-build';
  return isDemo === true ? 'demo-workspace' : 'live';
}

export function useWorkspaceMode(): WorkspaceMode {
  const { me } = useAuth();
  return workspaceModeOf(config.dataSource, me?.workspace.isDemo);
}

export const isSampleMode = (mode: WorkspaceMode) => mode !== 'live';
