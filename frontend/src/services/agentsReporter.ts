import { fromSource } from '@/lib/api/source';

/**
 * Reporter agent (Team D): `GET /agents/reporter/preview?kind=daily|weekly` renders the report as it would be emailed now,
 * without sending it. Demo mode returns a clearly-labelled sample ("Sample data"); api mode only shows NADIA's real numbers.
 */

export type ReportKind = 'daily' | 'weekly';

export interface ReportSection {
  key: string;
  title: string;
  columns: string[];
  rows: (string | number)[][];
  note: string | null;
}

export interface ReporterPreview {
  kind: ReportKind;
  subject: string;
  html: string;
  text: string;
  sections: ReportSection[];
  recipients: string[];
  refusedRecipients: string[];
  smtpConfigured: boolean;
  /** Recipients left out because they have not switched on email in their own notification settings (P2-2). */
  notOptedIn?: string[];
  /** False when NOTIFICATIONS_EMAIL_ENABLED is off (absent in demo mode). */
  emailEnabled?: boolean;
  sheet: { configured: boolean; detail: string };
  notes: string[];
  period: { kind: ReportKind; start: string; end: string; label: string; key: string };
  generatedAt: string;
}

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

function demoPreview(kind: ReportKind): ReporterPreview {
  const weekly = kind === 'weekly';
  const now = new Date();
  const sections: ReportSection[] = [
    {
      key: 'leads',
      title: 'Leads',
      columns: weekly ? ['', 'This week', 'Last week', 'Change'] : ['', 'Today'],
      rows: weekly
        ? [['Total', 184, 161, '+23'], ['Facebook', 112, 97, '+15'], ['Instagram', 72, 64, '+8'], ['From: Facebook lead form', 112, 97, '+15'], ['From: Instagram lead form', 58, 55, '+3'], ['From: Instagram comment', 14, 9, '+5']]
        : [['Total', 27], ['Facebook', 16], ['Instagram', 11], ['From: Facebook lead form', 16], ['From: Instagram lead form', 9], ['From: Instagram comment', 2]],
      note: null,
    },
    {
      key: 'qualified',
      title: 'Qualified leads',
      columns: weekly ? ['', 'This week', 'Last week', 'Change'] : ['', 'Today'],
      rows: weekly ? [['Qualified (SBI strong + ESAF strong)', 41, 33, '+8'], ['SBI strong', 29, 24, '+5'], ['ESAF strong', 12, 9, '+3']] : [['Qualified (SBI strong + ESAF strong)', 6], ['SBI strong', 4], ['ESAF strong', 2]],
      note: null,
    },
    {
      key: 'spend',
      title: 'Spend and cost per lead',
      columns: ['', 'Total', 'Facebook', 'Instagram'],
      rows: weekly
        ? [['Spent in this period', '₹38,420.00', '₹22,910.00', '₹15,510.00'], ['Cost per ad lead (period)', '₹225.99', '₹204.55', '₹267.41'], ['Total spent (lifetime)', '₹4,86,420.50', '₹2,91,300.10', '₹1,95,120.40']]
        : [['Spent in this period', '₹5,480.00', '₹3,120.00', '₹2,360.00'], ['Cost per ad lead (period)', '₹218.20', '₹195.00', '₹262.22'], ['Total spent (lifetime)', '₹4,86,420.50', '₹2,91,300.10', '₹1,95,120.40']],
      note: null,
    },
    { key: 'topAds', title: 'Top ads', columns: ['Ad', 'Leads', 'Lifetime spend', 'Lifetime cost per lead'], rows: [['SBI CSP – Gorakhpur – Hindi reel', weekly ? 46 : 8, '₹61,200.00', '₹188.31']], note: null },
    { key: 'agentActions', title: 'Agent actions', columns: ['', 'Count'], rows: [['Approved by the team', weekly ? 22 : 4], ['Done automatically', weekly ? 31 : 6], ['Waiting in the inbox now', 3]], note: null },
    { key: 'issues', title: 'Issues (Ops watchdog)', columns: ['Issue', 'Severity', 'Status'], rows: [['Instagram @ekoindia is missing the comments permission', 'high', 'proposed']], note: null },
  ];
  const table = (s: ReportSection) =>
    `<h3 style="font-size:15px;margin:18px 0 6px">${esc(s.title)}</h3><table style="border-collapse:collapse;width:100%"><thead><tr>${s.columns
      .map((c) => `<th style="text-align:left;padding:6px 8px;background:#e0f2fe;color:#075985;font-size:12px">${esc(String(c))}</th>`)
      .join('')}</tr></thead><tbody>${s.rows
      .map((r) => `<tr>${r.map((v) => `<td style="padding:6px 8px;border-top:1px solid #e2e8f0;font-size:13px">${esc(String(v))}</td>`).join('')}</tr>`)
      .join('')}</tbody></table>`;
  const label = weekly ? 'last 7 days (sample)' : 'today (sample)';
  const win = weekly ? '<p>Friday win: 184 leads this week (+23 vs last week), 41 qualified. Best ad: SBI CSP – Gorakhpur – Hindi reel.</p>' : '';
  return {
    kind,
    subject: `NADIA ${kind} report: ${label}`,
    html: `<div style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937"><p><strong>Sample data</strong></p><p>Hello team,</p><p>Here is the NADIA ${kind} report for ${label}.</p>${sections.map(table).join('')}${win}</div>`,
    text: sections.map((s) => `${s.title.toUpperCase()}\n${s.rows.map((r) => `- ${r.join(' | ')}`).join('\n')}`).join('\n\n'),
    sections,
    recipients: ['mansi@eko.co.in', 'rahul@eko.co.in'],
    refusedRecipients: [],
    smtpConfigured: true,
    sheet: { configured: false, detail: 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON is not set' },
    notes: ['Sample data: nothing is sent in demo mode.'],
    period: { kind, start: now.toISOString(), end: now.toISOString(), label, key: `${kind}:sample` },
    generatedAt: now.toISOString(),
  };
}

export const reporterService = {
  preview: (kind: ReportKind) => fromSource<ReporterPreview>(() => demoPreview(kind), `/agents/reporter/preview?kind=${kind}`),
};
