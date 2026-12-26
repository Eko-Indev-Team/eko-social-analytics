import { readState } from './stack.mjs';

/** Synthetic people seeded by backend/e2e/seed.py (reserved .example domains). Their password is generated per run. */
export const seededPassword = (): string => readState().seedPassword;

export type Person = { key: string; name: string; email: string; access: 'Owner' | 'Admin' | 'Editor' | 'Viewer'; workspace: string; workspaceName: string };

const alpha = { workspace: 'ws-e2e-alpha', workspaceName: 'Alpha Synthetic Co' };
export const PEOPLE = {
  alphaOwner: { key: 'alpha-owner', name: 'Olivia Owner', email: 'owner@alpha.e2e.example', access: 'Owner', ...alpha },
  alphaAdmin: { key: 'alpha-admin', name: 'Adam Admin', email: 'admin@alpha.e2e.example', access: 'Admin', ...alpha },
  alphaEditor: { key: 'alpha-editor', name: 'Edith Editor', email: 'editor@alpha.e2e.example', access: 'Editor', ...alpha },
  alphaViewer: { key: 'alpha-viewer', name: 'Victor Viewer', email: 'viewer@alpha.e2e.example', access: 'Viewer', ...alpha },
  betaOwner: { key: 'beta-owner', name: 'Bea Owner', email: 'owner@beta.e2e.example', access: 'Owner', workspace: 'ws-e2e-beta', workspaceName: 'Beta Synthetic Co' },
  demoOwner: { key: 'demo-owner', name: 'Dara Demo', email: 'demo@demo.e2e.example', access: 'Owner', workspace: 'ws-eko-india', workspaceName: 'Eko India Financial Services' },
} satisfies Record<string, Person>;

/** Seeded synthetic ad leads per live workspace. */
export const LEADS = {
  alpha: ['Asha Synthetic', 'Ravi Synthetic', 'Meera Synthetic'],
  beta: ['Bharat BetaOnly'],
};
