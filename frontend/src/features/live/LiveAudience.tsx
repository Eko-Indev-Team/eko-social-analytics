import { useState } from 'react';
import { LinkButton } from '@/components/ui/Button';
import { Icon } from '@/components/ui/Icon';
import { Select } from '@/components/ui/Controls';
import { Skeleton } from '@/components/ui/States';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useT } from '@/i18n/I18nContext';
import { LiveConnectEmpty, LiveEmpty, LiveHero, LivePill, useLiveConnections } from './LiveCommon';
import { LiveGrowthCard, LiveKpiStrip } from './LiveInstagramOverview';

/** What the live build does not have yet, said plainly (no sample charts in their place). */
function NotSyncedYet() {
  const t = useT();
  const items = [
    { icon: 'wc', title: t('Age and gender') },
    { icon: 'location_city', title: t('Top cities and countries') },
    { icon: 'schedule', title: t('When followers are online') },
  ];
  return (
    <LiveEmpty
      icon="diversity_3"
      title={t('Follower details are not synced yet')}
      description={t('Instagram shares age, gender and city only for accounts with 100+ followers, and NADIA does not fetch them yet. Until then this page shows only the live numbers above, never sample charts.')}
      action={
        <div className="flex flex-wrap justify-center gap-2">
          {items.map((i) => (
            <span key={i.title} className="inline-flex items-center gap-1.5 rounded-full border border-border-strong bg-surface-canvas px-3 py-1 text-label-md text-text-secondary">
              <Icon name={i.icon} className="text-[1rem] text-text-tertiary" />
              {i.title}
            </span>
          ))}
        </div>
      }
    />
  );
}

/** Audience page (live build): follower numbers and growth of the connected Instagram account. */
export function LiveAudience() {
  const t = useT();
  useDocumentTitle(t('Audience'));
  const live = useLiveConnections();
  const [pickedId, setPickedId] = useState<string | null>(null);
  const connection = live.connections.find((c) => c.id === pickedId) ?? live.primary;

  return (
    <div className="space-y-6">
      <LiveHero
        icon="groups"
        eyebrow={<LivePill />}
        title={t('Audience')}
        description={t('Who follows you and how that is changing, from the numbers Instagram returned at the last sync.')}
        actions={
          live.connections.length > 1 ? (
            <Select value={connection?.id ?? ''} onChange={(e) => setPickedId(e.target.value)} aria-label={t('Instagram account')} className="!bg-white/15 !border-white/30 !text-white">
              {live.connections.map((c) => (
                <option key={c.id} value={c.id} className="text-slate-900">
                  @{c.username}
                </option>
              ))}
            </Select>
          ) : connection ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 border border-white/25 px-3 py-1 text-label-md font-semibold">@{connection.username}</span>
          ) : undefined
        }
      />
      {live.loading ? (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-28" />
            ))}
          </div>
          <Skeleton className="h-72" />
        </>
      ) : !connection ? (
        <LiveConnectEmpty enabled={live.enabled} what={t('your audience')} />
      ) : (
        <>
          <LiveKpiStrip connection={connection} />
          <LiveGrowthCard connection={connection} />
          <NotSyncedYet />
        </>
      )}
    </div>
  );
}

/** Reports page (live build): saved reports are built from sample numbers, so point to the live reports instead. */
export function LiveReports() {
  const t = useT();
  useDocumentTitle(t('Reports'));
  const links = [
    { to: '/ads', icon: 'campaign', title: t('Meta ads'), text: t('Spend, results and cost per lead from your ad account.') },
    { to: '/content', icon: 'photo_library', title: t('Content'), text: t('Every post and Reel with its latest numbers.') },
    { to: '/leads', icon: 'contact_page', title: t('Leads'), text: t('Every lead, with an export to CSV.') },
  ];
  return (
    <div className="space-y-6">
      <LiveHero icon="summarize" eyebrow={<LivePill />} title={t('Reports')} description={t('Downloadable reports from live data are coming. Until then, these pages show the live numbers.')} />
      <LiveEmpty
        icon="summarize"
        title={t('No live reports yet')}
        description={t('NADIA does not make reports from sample numbers any more. Open one of the live pages below for the same figures.')}
      />
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {links.map((l) => (
          <div key={l.to} className="bg-surface-card border border-border-strong rounded-xl shadow-card p-5 flex flex-col gap-3">
            <span className="ig-gradient rounded-xl p-[2px] self-start">
              <span className="w-10 h-10 rounded-[10px] bg-surface-card flex items-center justify-center">
                <Icon name={l.icon} className="text-[1.3rem] text-text-primary" />
              </span>
            </span>
            <div>
              <h2 className="font-heading font-semibold text-text-primary">{l.title}</h2>
              <p className="text-body-sm text-text-secondary">{l.text}</p>
            </div>
            <LinkButton to={l.to} size="sm" iconRight="arrow_forward" className="self-start mt-auto">
              {t('Open')}
            </LinkButton>
          </div>
        ))}
      </div>
    </div>
  );
}
