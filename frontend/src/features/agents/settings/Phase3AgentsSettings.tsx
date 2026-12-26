import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { SettingsSection } from './NumberSettings';
import type { AgentSettingsPanelProps } from './types';

/** The four agents added in phase 3 (2026-12-25). They have no settings of their own: everything they follow is in
 *  their own Knowledge base (shown below the panel), so a change there is versioned and can be rolled back. */
interface Fact {
  icon: string;
  label: string;
  value: string;
  tone?: 'sky' | 'emerald' | 'amber' | 'violet';
}

const TONES: Record<NonNullable<Fact['tone']>, string> = {
  sky: 'bg-sky-500/10 text-sky-600 dark:text-sky-300 border-sky-500/25',
  emerald: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-300 border-emerald-500/25',
  amber: 'bg-amber-500/10 text-amber-600 dark:text-amber-300 border-amber-500/25',
  violet: 'bg-violet-500/10 text-violet-600 dark:text-violet-300 border-violet-500/25',
};

function FactGrid({ facts }: { facts: Fact[] }) {
  const t = useT();
  return (
    <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2">
      {facts.map((f) => (
        <div key={f.label} className="flex items-start gap-2.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2">
          <span className={cn('w-8 h-8 rounded-lg border flex items-center justify-center shrink-0', TONES[f.tone ?? 'sky'])}>
            <Icon name={f.icon} className="text-[1.05rem]" />
          </span>
          <div className="min-w-0">
            <dt className="text-[0.6875rem] uppercase tracking-wide text-text-tertiary">{t(f.label)}</dt>
            <dd className="text-body-sm font-semibold text-text-primary">{t(f.value)}</dd>
          </div>
        </div>
      ))}
    </dl>
  );
}

function Panel({ agentKey, title, facts, knowledge, notice }: { agentKey: string; title: string; facts: Fact[]; knowledge: string; notice?: string }) {
  const t = useT();
  return (
    <div className="space-y-3" data-testid={`settings-panel-${agentKey}`}>
      <SettingsSection title={title}>
        <FactGrid facts={facts} />
      </SettingsSection>
      {notice && (
        <Notice tone="warning" title={t('Waits for Meta')}>
          {t(notice)}
        </Notice>
      )}
      <p className="text-[0.75rem] text-text-tertiary">{t(knowledge)}</p>
    </div>
  );
}

export function GoalKeeperSettings(_props: AgentSettingsPanelProps) {
  return (
    <Panel
      agentKey="goal_keeper"
      title={msg('Goal and weekly targets')}
      facts={[
        { icon: 'flag', label: msg('Owns'), value: msg('The revenue goal and its period'), tone: 'violet' },
        { icon: 'event_repeat', label: msg('Publishes'), value: msg('Spend, leads, applications and CSPs needed this week'), tone: 'sky' },
        { icon: 'mail', label: msg('Read by'), value: msg('Funnel ROI (off-track alert), Campaign planner (lead target) and the weekly report'), tone: 'emerald' },
        { icon: 'block', label: msg('Sends'), value: msg('Nothing: numbers only'), tone: 'amber' },
      ]}
      knowledge={msg('Change the goal in this agent’s Knowledge base below (goal.revenue: amount, basis, start, end, value per CSP). It was copied once from Funnel ROI’s old settings.')}
    />
  );
}

export function LinkKeeperSettings(_props: AgentSettingsPanelProps) {
  return (
    <Panel
      agentKey="link_keeper"
      title={msg('Link checks')}
      facts={[
        { icon: 'link', label: msg('Checks'), value: msg('Links in agent messages, ad drafts, scheduled posts and DM replies'), tone: 'sky' },
        { icon: 'sell', label: msg('Tracking'), value: msg('utm_source, utm_medium and utm_campaign on apply links'), tone: 'violet' },
        { icon: 'public', label: msg('Opens'), value: msg('Only allow-listed apply hosts (kiosk.eko.in)'), tone: 'emerald' },
        { icon: 'edit_off', label: msg('Changes'), value: msg('Nothing: it tells the agent that wrote the link'), tone: 'amber' },
      ]}
      knowledge={msg('The allowed hosts (rule.apply_hosts), the required tracking tags (rule.utm) and the check limits (threshold.http_check) are in this agent’s Knowledge base below.')}
    />
  );
}

export function AdLauncherSettings(_props: AgentSettingsPanelProps) {
  return (
    <Panel
      agentKey="ad_launcher"
      title={msg('Launching approved drafts')}
      facts={[
        { icon: 'rocket_launch', label: msg('Launches'), value: msg('Campaign drafts a person approved in Campaign planner'), tone: 'sky' },
        { icon: 'pause_circle', label: msg('On Meta'), value: msg('Created PAUSED: nothing spends until someone starts it'), tone: 'emerald' },
        { icon: 'checklist', label: msg('Checklist'), value: msg('Budget caps, targeting, picture, tracked link, guardrails'), tone: 'violet' },
        { icon: 'verified_user', label: msg('Approval'), value: msg('Every launch waits for a person, at every level'), tone: 'amber' },
      ]}
      notice={msg('Launching needs the ads_management permission on the Meta app. Until Meta grants it, the agent proposes nothing and its card says what it is waiting for.')}
      knowledge={msg('The launch checklist (rule.launch_checklist: budget caps, required tracking tags, look-back days) is in this agent’s Knowledge base below.')}
    />
  );
}

export function DmResponderSettings(_props: AgentSettingsPanelProps) {
  return (
    <Panel
      agentKey="dm_responder"
      title={msg('Instagram and Messenger DMs')}
      facts={[
        { icon: 'forum', label: msg('Answers'), value: msg('New DMs within Meta’s 24-hour window'), tone: 'sky' },
        { icon: 'translate', label: msg('Language'), value: msg('English, Hinglish or Hindi, like the sender'), tone: 'violet' },
        { icon: 'person_search', label: msg('Leaves alone'), value: msg('Threads Lead follow-up or Lead catcher already handle'), tone: 'emerald' },
        { icon: 'verified_user', label: msg('Approval'), value: msg('Every reply waits for a person, at every level'), tone: 'amber' },
      ]}
      notice={msg('Replies need instagram_manage_messages (Instagram) or pages_messaging (Facebook Page) on the Meta app. DMs are stored only while this agent is on, without the sender’s name, and deleted after 30 days.')}
      knowledge={msg('The answers (faq.*), the fallback reply (template.dm_fallback) and the reply window and apply link (rule.dm_window) are in this agent’s Knowledge base below.')}
    />
  );
}
