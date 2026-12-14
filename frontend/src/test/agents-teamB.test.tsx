/**
 * Team B (demo mode, sample data): engagement_responder + compliance_guard. The compliance rules engine, the settings
 * panels (FAQ templates, rules list + test box), reply cards with the original comment above the editable reply, and
 * the inline compliance warning.
 */
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { withProviders } from '@/App';
import { AGENT_SETTINGS_PANELS } from '@/features/agents/settings';
import { ComplianceGuardSettings } from '@/features/agents/settings/ComplianceGuardSettings';
import { EngagementResponderSettings, mergeResponderTemplates } from '@/features/agents/settings/EngagementResponderSettings';
import { ComplianceNotice, useComplianceCheck } from '@/features/compliance/ComplianceFindings';
import { checkContent, detectLanguage, effectiveRules, summarize } from '@/features/compliance/complianceRules';
import { clearQueryCache } from '@/hooks/useQuery';
import AgentsInboxPage from '@/pages/agents/AgentsInboxPage';
import { agentsService } from '@/services/agents';
import { complianceService } from '@/services/compliance';

configure({ asyncUtilTimeout: 8000 });

function renderAt(path: string, element: JSX.Element) {
  const router = createMemoryRouter(withProviders([{ path, element }]), { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

function Harness({ Panel, initial, onChange }: { Panel: typeof ComplianceGuardSettings; initial: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void }) {
  const [value, setValue] = useState(initial);
  return (
    <Panel
      value={value}
      readOnly={false}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

const ids = (text: string, channel: Parameters<typeof checkContent>[1] = {}) => checkContent(text, channel).map((f) => f.ruleId);
const last = (fn: ReturnType<typeof vi.fn>) => (fn.mock.lastCall ?? [])[0] as Record<string, unknown>;

beforeEach(() => clearQueryCache());

describe('compliance rules engine', () => {
  it('finds banned claims, brand, Meta policy, PII and style problems like the server', () => {
    expect(ids('Guaranteed income, no risk!')).toEqual(expect.arrayContaining(['claim_guaranteed_income', 'claim_no_risk']));
    expect(ids('100% guaranteed')).toContain('claim_100_guaranteed');
    expect(ids('We are SBI official')).toContain('brand_sbi_impersonation');
    expect(ids('Kya aap berozgar hain?')).toContain('meta_personal_attributes');
    expect(ids('Call 98765 43210')).toContain('pii_phone');
    expect(ids('Aadhaar 2345 6789 0123')).toContain('pii_aadhaar');
    expect(ids('Apply now!!!')).toContain('style_punctuation');
    expect(ids('Join SBI', { channel: 'ad' })).toContain('brand_sbi_csp_wording');
    expect(ids('Become an SBI CSP with Eko and earn a commission on each transaction.', { channel: 'ad' })).toEqual([]);
    const phone = checkContent('call +91 98765 43210').find((f) => f.ruleId === 'pii_phone');
    expect(phone?.match).not.toContain('98765');
  });

  it('detects language and audience mismatch', () => {
    expect(detectLanguage('मुझे जानकारी चाहिए')).toBe('hi');
    expect(detectLanguage('Mujhe details chahiye')).toBe('hinglish');
    expect(detectLanguage('Please share details')).toBe('en');
    expect(ids('Please fill the form', { audienceLanguage: 'hi' })).toContain('language_mismatch');
  });

  it('applies workspace edits and custom phrase rules', () => {
    const rules = effectiveRules([{ id: 'claim_no_risk', enabled: false }, { id: 'custom_x', label: 'Loan promise', phrases: ['loan milega'], severity: 'block' }]);
    const found = checkContent('no risk, loan milega', {}, rules);
    expect(found.map((f) => f.ruleId)).toEqual(['custom_x']);
    expect(summarize(found).blocked).toBe(true);
  });

  it('the demo check service returns a summary', async () => {
    const result = await complianceService.check('Sarkari naukri, last chance', 'post');
    expect(result.blocked).toBe(true);
    expect(result.warnings).toBe(1);
  });
});

describe('demo agents and inbox', () => {
  it('both agents are built in the sample, with their settings panels', async () => {
    const byKey = Object.fromEntries((await agentsService.list()).map((a) => [a.key, a]));
    expect(byKey.engagement_responder.implemented && byKey.compliance_guard.implemented).toBe(true);
    expect(byKey.engagement_responder.tools).toContain('reply_instagram_comment');
    expect(AGENT_SETTINGS_PANELS.engagement_responder).toBe(EngagementResponderSettings);
    expect(AGENT_SETTINGS_PANELS.compliance_guard).toBe(ComplianceGuardSettings);
  });

  it('a reply card shows the original comment above the editable reply', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_er_reply');
    const original = within(card).getByTestId('original-comment');
    expect(original.textContent).toContain('Kya main eligible hoon?');
    expect(within(original).getByText('Template eligibility/hinglish')).toBeInTheDocument();
    const reply = within(card).getByLabelText('Reply') as HTMLTextAreaElement;
    expect(reply.tagName).toBe('TEXTAREA');
    expect(original.compareDocumentPosition(reply) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.change(reply, { target: { value: 'Hi Sunita, please fill the form in our bio.' } });
    fireEvent.click(within(card).getByRole('button', { name: /Edit & approve/ }));
    await waitFor(async () => {
      const done = (await agentsService.inbox('all')).find((a) => a.id === 'aga_demo_er_reply');
      expect(done?.finalPayload?.message).toBe('Hi Sunita, please fill the form in our bio.');
    });
  });

  it('a compliance flag shows its findings', async () => {
    renderAt('/agents/inbox', <AgentsInboxPage />);
    const card = await screen.findByTestId('inbox-card-aga_demo_cg_flag');
    expect(within(card).getByTestId('compliance-summary').textContent).toContain('Guaranteed income claim');
  });
});

describe('settings panels', () => {
  it('engagement responder edits templates per intent and language, and the cap', () => {
    const onChange = vi.fn();
    renderAt('/', <Harness Panel={EngagementResponderSettings} initial={{}} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText('Replies per day (max)'), { target: { value: '12' } });
    expect(last(onChange).daily_reply_cap).toBe(12);
    fireEvent.change(screen.getByLabelText('FAQ templates for'), { target: { value: 'location' } });
    fireEvent.change(screen.getByLabelText('Template Location question (Hindi)'), { target: { value: 'नमस्ते {name}' } });
    const templates = mergeResponderTemplates(last(onChange).templates);
    expect(templates.location.hi).toBe('नमस्ते {name}');
    expect(templates.application.en).toContain('SBI CSP');
  });

  it('compliance guard toggles rules, adds a phrase rule and tests a text', () => {
    const onChange = vi.fn();
    renderAt('/', <Harness Panel={ComplianceGuardSettings} initial={{ rules: [] }} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText('Severity of Fake urgency'), { target: { value: 'block' } });
    expect(last(onChange).rules).toEqual([{ id: 'fake_urgency', severity: 'block' }]);
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Laptop promise' } });
    fireEvent.change(screen.getByLabelText('Phrases'), { target: { value: 'free laptop' } });
    fireEvent.click(screen.getByRole('button', { name: /Add rule/ }));
    expect((last(onChange).rules as { label?: string }[]).some((r) => r.label === 'Laptop promise')).toBe(true);
    fireEvent.change(screen.getByLabelText('Text to test'), { target: { value: 'Free laptop! Last chance' } });
    expect(screen.getByRole('list', { name: 'Compliance findings' }).textContent).toContain('Laptop promise');
    fireEvent.change(screen.getByLabelText('Text to test'), { target: { value: 'Become an SBI CSP with Eko.' } });
    expect(screen.getByTestId('compliance-clean')).toBeInTheDocument();
  });
});

describe('inline warning', () => {
  it('shows findings and stays hidden for clean text', () => {
    const { rerender } = renderAt('/', <ComplianceNotice result={summarize(checkContent('Guaranteed income'))} />);
    expect(screen.getByTestId('compliance-notice').textContent).toContain('must be fixed');
    rerender(<div />);
    renderAt('/', <ComplianceNotice result={summarize([])} />);
    expect(screen.queryAllByTestId('compliance-notice')).toHaveLength(0);
  });

  it('says so when the check itself failed instead of showing nothing (P2-10)', () => {
    renderAt('/', <ComplianceNotice result={{ error: 'Network error' }} />);
    const notice = screen.getByTestId('compliance-error');
    expect(notice.textContent).toContain('could not run');
    expect(notice.textContent).toContain('Network error');
    expect(screen.queryAllByTestId('compliance-notice')).toHaveLength(0);
  });

  it('turns a rejected check into a visible failure state (P2-10)', async () => {
    const spy = vi.spyOn(complianceService, 'check').mockRejectedValue(new Error('Server unavailable'));
    function Probe() {
      return <ComplianceNotice result={useComplianceCheck('Some ad words', 'ad', null, 0)} />;
    }
    renderAt('/', <Probe />);
    expect((await screen.findByTestId('compliance-error')).textContent).toContain('Server unavailable');
    spy.mockRestore();
  });
});
