import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useWorkspaceMode } from '@/features/live/workspaceMode';
import { useAuth } from '@/app/AuthContext';
import { PageHeader } from '@/components/layout/PageHeader';
import { Badge, DemoBadge, leadStatusLabel } from '@/components/ui/Badge';
import { Button, LinkButton } from '@/components/ui/Button';
import { SearchInput, Select, Tabs } from '@/components/ui/Controls';
import { Notice } from '@/components/ui/Misc';
import { FacebookIcon, InstagramIcon } from '@/components/ui/Platform';
import { EmptyState, ErrorState, QueryState, Skeleton } from '@/components/ui/States';
import { useToast } from '@/components/ui/Toast';
import { QUALIFICATION_ORDER, qualificationLabel } from '@/features/ads/QualificationBadge';
import { LeadPrioritiesPanel } from '@/features/ai/LeadAiPanels';
import { AdLeadDrawer } from '@/features/leads/AdLeadDrawer';
import { AttributionOverview, TagMetaAdsCard } from '@/features/leads/LeadAttribution';
import { LeadDrawer } from '@/features/leads/LeadDrawer';
import { LeadKpis, LeadKpisSkeleton } from '@/features/leads/LeadKpis';
import { contentSourceLabel, downloadTextFile, leadStatuses, type LeadRow } from '@/features/leads/leadUtils';
import { LEAD_ORIGIN_LABEL, UnifiedLeadsTable } from '@/features/leads/UnifiedLeadsTable';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useQuery } from '@/hooks/useQuery';
import { ApiNotFoundError } from '@/lib/api/errors';
import { useT } from '@/i18n/I18nContext';
import { isDemoMode } from '@/lib/config';
import { QUALIFICATION_STATUSES, type QualificationStatus } from '@/lib/qualification';
import { campaignService } from '@/services/campaigns';
import { contentService } from '@/services/content';
import { instagramService } from '@/services/instagram';
import { leadService } from '@/services/leads';
import { unifiedLeadsService } from '@/services/unifiedLeads';
import { Icon } from '@/components/ui/Icon';
import { LEAD_ORIGINS, isLeadsTab, splitUnifiedId, type LeadOrigin, type LeadsTab, type UnifiedLead, type UnifiedLeadsQuery } from '@/types/unifiedLeads';

type Fit = QualificationStatus | 'unchecked' | 'all';
type Origin = Exclude<LeadOrigin, 'other'> | 'all';
const isOrigin = (v: string | null): v is Origin => v === 'all' || (LEAD_ORIGINS as string[]).includes(v ?? '');
const isFit = (v: string | null): v is Fit => v === 'all' || v === 'unchecked' || (QUALIFICATION_STATUSES as readonly string[]).includes(v ?? '');

const csvCell = (v: string | null | undefined) => {
  const s = v ?? '';
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

/**
 * Leads (one page for both platforms): All / Facebook / Instagram tabs with counts from GET /leads/unified, search and
 * filters, and one table. A row opens the Instagram lead drawer or the lead-form lead drawer, depending on its kind.
 * `?platform=`, `?qualification=` and `?lead=` are kept in the URL (old `?lead=<id>` links open Instagram leads).
 */
export default function LeadsPage() {
  const t = useT();
  useDocumentTitle(t('Leads'));
  const toast = useToast();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const platformParam = params.get('platform');
  // The Kiosk form tab exists only in the live build (the demo has no Kiosk Application Form applicants).
  const platform: LeadsTab = isLeadsTab(platformParam) && (platformParam !== 'kiosk' || !isDemoMode) ? platformParam : 'all';
  const navigate = useNavigate();
  const fitParam = params.get('qualification');
  const fit: Fit = isFit(fitParam) ? fitParam : 'all';
  const originParam = params.get('origin');
  const origin: Origin = isOrigin(originParam) ? originParam : 'all';
  const selected = params.get('lead');
  const selectedRef = selected ? splitUnifiedId(selected) : null;

  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [status, setStatus] = useState<string>('all');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);

  // Search on the server (debounced), so masked users still find leads by ad name or pincode.
  useEffect(() => {
    const timer = window.setTimeout(() => setQ(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => setPage(1), [platform, q, status, fit, origin, pageSize]);

  const query: UnifiedLeadsQuery = { platform, q, status: status === 'all' ? undefined : status, qualification: fit === 'all' ? undefined : fit, origin: origin === 'all' ? undefined : origin, page, pageSize };
  const leads = useQuery(`leads:unified:${JSON.stringify(query)}`, () => unifiedLeadsService.list(query), { isEmpty: () => false });
  // The Instagram lead KPI strip is built from sample data: a live workspace does not request or show it (the tab
  // counts and the list below are its real leads).
  const sampleViews = useWorkspaceMode() !== 'live';
  const summary = useQuery('leads:summary', leadService.summary, { enabled: platform === 'instagram' && sampleViews });

  // The Instagram drawer works on the Instagram lead record (with campaign and post names), as before.
  const igOpen = selectedRef?.kind === 'instagram';
  const igLeads = useQuery('leads:list', leadService.list, { enabled: igOpen });
  const campaigns = useQuery('campaigns:list', campaignService.list, { enabled: igOpen });
  const content = useQuery('content:list', contentService.list, { enabled: igOpen });
  const igLead = igOpen ? igLeads.data?.find((l) => l.id === selectedRef?.rawId) : undefined;
  const igRow: LeadRow | undefined = igLead
    ? (() => {
        const item = igLead.contentId ? content.data?.find((c) => c.id === igLead.contentId) : undefined;
        return {
          ...igLead,
          campaignName: campaigns.data?.find((c) => c.id === igLead.campaignId)?.name ?? igLead.campaignId,
          contentLabel: item ? contentSourceLabel(item) : null,
        };
      })()
    : undefined;

  const updateParams = (mutate: (p: URLSearchParams) => void) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        mutate(next);
        return next;
      },
      { replace: true },
    );
  const setPlatform = (p: LeadsTab) => updateParams((n) => (p === 'all' ? n.delete('platform') : n.set('platform', p)));
  const setFit = (f: Fit) => updateParams((n) => (f === 'all' ? n.delete('qualification') : n.set('qualification', f)));
  const setOrigin = (o: Origin) => updateParams((n) => (o === 'all' ? n.delete('origin') : n.set('origin', o)));
  // Kiosk applicants have no lead drawer: their full record (with the attribution) is on Ads › Website signups.
  const openLead = (l: UnifiedLead) => (l.kind === 'kiosk' ? navigate('/ads/signups') : updateParams((n) => n.set('lead', l.id)));
  const closeLead = () => updateParams((n) => n.delete('lead'));
  const resetFilters = () => {
    setSearch('');
    setStatus('all');
    setFit('all');
    setOrigin('all');
  };
  const hasFilters = search !== '' || status !== 'all' || fit !== 'all' || origin !== 'all';

  const data = leads.data;
  const counts = data?.counts;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / pageSize)) : 1;

  const exportCsv = () => {
    const rows = data?.items ?? [];
    const header = ['Platform', 'Counted under', 'Attribution', 'Source', 'Name', 'Phone', 'Location', 'PIN', 'Campaign', 'Ad', 'Date', 'Status', 'Fit'];
    const lines = rows.map((l) =>
      [l.platform ?? '', l.attribution?.countedUnder ?? '', l.attribution?.chip ?? '', l.sourceLabel, l.name, l.phoneMasked, l.location, l.pincode, l.campaignName, l.adName, l.createdAt, l.status ?? '', l.qualificationStatus ?? '']
        .map(csvCell)
        .join(','),
    );
    downloadTextFile(isDemoMode ? 'nadia-leads-demo.csv' : 'nadia-leads.csv', [header.join(','), ...lines].join('\r\n'));
    toast({
      tone: isDemoMode ? 'demo' : 'success',
      title: t('Exported leads: {count}', { count: rows.length }),
      description: t('Made in your browser from the leads shown. Not a CRM export.'),
    });
  };

  const tabLabel = (p: LeadsTab) =>
    p === 'kiosk' ? (
      <span className="inline-flex items-center gap-1.5">
        <Icon name="storefront" className="text-[1rem] text-gold" />
        {t('Kiosk form')}
      </span>
    ) : p === 'facebook' ? (
      <span className="inline-flex items-center gap-1.5">
        <FacebookIcon className="h-4 w-4" />
        {t('Facebook leads')}
      </span>
    ) : p === 'instagram' ? (
      <span className="inline-flex items-center gap-1.5">
        <InstagramIcon className="h-4 w-4" />
        {t('Instagram leads')}
      </span>
    ) : (
      t('All leads')
    );

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('Leads')}
        titleAddon={isDemoMode ? <DemoBadge /> : undefined}
        description={isDemoMode ? t('People who want to become agents, from Facebook and Instagram.') : t('People who want to become agents, from Facebook, Instagram and the Kiosk Application Form.')}
        className="md:items-center"
        actions={
          <Button icon="download" onClick={exportCsv} disabled={!data || data.items.length === 0}>
            {t('Export')}
          </Button>
        }
      />

      <Tabs<LeadsTab>
        ariaLabel={t('Leads by platform')}
        value={platform}
        onChange={setPlatform}
        tabs={(isDemoMode ? (['all', 'facebook', 'instagram'] as const) : (['all', 'facebook', 'instagram', 'kiosk'] as const)).map((p) => ({ value: p, label: tabLabel(p), count: counts?.[p] }))}
      />

      {platform === 'kiosk' && data && <KioskBanner configured={data.kioskConfigured === true} count={counts?.kiosk ?? 0} />}

      {data?.attributionCounts && counts && (
        <AttributionOverview counts={counts} breakdown={data.attributionCounts} showKiosk={!isDemoMode} active={platform} onSelect={setPlatform} />
      )}
      {!isDemoMode && <TagMetaAdsCard />}

      {platform === 'instagram' && sampleViews && (
        <QueryState
          query={summary}
          loading={<LeadKpisSkeleton />}
          error={(err, retry) =>
            isNoInstagramAccount(err) ? <InstagramNotConnected /> : <ErrorState title={t('Could not load lead numbers')} error={err} onRetry={retry} />
          }
        >
          {(s) => <LeadKpis summary={s} />}
        </QueryState>
      )}
      {!isDemoMode && platform !== 'facebook' && <LeadPrioritiesPanel />}
      {!can('ads:leads') && platform !== 'instagram' && (
        <Notice icon="lock" title={t('Some names and phone numbers are hidden')}>
          {t('Lead-form names and phone numbers are visible to editors and admins only.')}
        </Notice>
      )}

      <section className="bg-surface-card border border-border-strong rounded-xl shadow-card overflow-hidden" aria-label={t('Leads')}>
        <div className="flex flex-col lg:flex-row lg:items-center gap-2 px-5 pt-5 pb-4">
          <SearchInput
            containerClassName="w-full lg:w-80"
            placeholder={t('Search by name, phone, place, ad or PIN…')}
            aria-label={t('Search leads')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label={t('Filter by origin')} value={origin} onChange={(e) => setOrigin(e.target.value as Origin)}>
              <option value="all">{t('Any origin')}</option>
              {LEAD_ORIGINS.map((o) => (
                <option key={o} value={o}>
                  {t(LEAD_ORIGIN_LABEL[o])}
                </option>
              ))}
            </Select>
            <Select aria-label={t('Filter by status')} value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="all">{t('All statuses')}</option>
              {leadStatuses.map((s) => (
                <option key={s} value={s}>
                  {t(leadStatusLabel(s))}
                </option>
              ))}
            </Select>
            <Select aria-label={t('Filter by fit')} value={fit} onChange={(e) => setFit(e.target.value as Fit)}>
              <option value="all">{t('Any fit')}</option>
              {QUALIFICATION_ORDER.map((s) => (
                <option key={s} value={s}>
                  {t(qualificationLabel(s))}
                </option>
              ))}
              <option value="unchecked">{t('Not checked')}</option>
            </Select>
            {hasFilters && (
              <button type="button" onClick={resetFilters} className="text-label-md font-semibold text-text-secondary hover:text-text-primary px-2">
                {t('Clear filters')}
              </button>
            )}
          </div>
        </div>
        <QueryState
          query={leads}
          loading={
            <div className="p-4 space-y-2" role="status" aria-label={t('Loading…')}>
              {Array.from({ length: 5 }, (_, i) => (
                <Skeleton key={i} className="h-12" />
              ))}
            </div>
          }
          error={(err, retry) => <ErrorState className="m-4" title={t('Could not load leads')} error={err} onRetry={retry} />}
        >
          {(result) =>
            result.items.length === 0 ? (
              hasFilters ? (
                <EmptyState
                  className="m-4"
                  icon="search_off"
                  title={t('No matching leads')}
                  description={t('Try a different search or filter.')}
                  action={
                    <Button variant="primary" onClick={resetFilters}>
                      {t('Clear filters')}
                    </Button>
                  }
                />
              ) : platform === 'kiosk' ? (
                <EmptyState
                  className="m-4"
                  icon="storefront"
                  title={result.kioskConfigured ? t('No Kiosk form applicants yet') : t('Kiosk form is not connected yet')}
                  description={
                    result.kioskConfigured
                      ? t('People who apply on the Kiosk Application Form show up here after the next ads sync.')
                      : t('An admin needs to add the Kiosk Application Form sign-in on the server. Applicants then show up here after each ads sync.')
                  }
                />
              ) : (
                <EmptyState
                  className="m-4"
                  icon="group_off"
                  title={platform === 'facebook' ? t('No Facebook leads yet') : platform === 'instagram' ? t('No Instagram leads yet') : t('No leads yet')}
                  description={
                    platform === 'facebook'
                      ? t('Lead-form leads show up here after a sync with Meta.')
                      : t('Leads show up here when people ask about becoming an agent, or fill a lead form in an ad.')
                  }
                />
              )
            ) : (
              <UnifiedLeadsTable table={{ rows: result.items, page, pageCount, setPage, pageSize, setPageSize, total: result.total }} onOpen={openLead} selectedId={selected} />
            )
          }
        </QueryState>
      </section>

      <LeadDrawer open={igOpen} leadId={selectedRef?.rawId ?? null} lead={igRow} loading={igLeads.status === 'loading'} onClose={closeLead} />
      <AdLeadDrawer open={selectedRef?.kind === 'ad'} leadId={selectedRef?.kind === 'ad' ? selectedRef.rawId : null} onClose={closeLead} />
    </div>
  );
}

/** The Instagram pipeline numbers need an Instagram account; without one the API answers 404 "Instagram account". */
const isNoInstagramAccount = (err: unknown) => err instanceof ApiNotFoundError && /instagram account/i.test(err.message);

/** Friendly state instead of a red "Instagram account 'primary' was not found" error (real errors still show). */
function InstagramNotConnected() {
  const t = useT();
  const status = useQuery('instagram:status', instagramService.status, { isEmpty: () => false });
  const connected = (status.data?.connectedAccounts ?? 0) > 0;
  return (
    <section className="relative overflow-hidden bg-surface-card border border-border-strong rounded-xl shadow-card p-5 pt-6 flex flex-col md:flex-row md:items-center gap-4" data-testid="instagram-not-connected">
      <span aria-hidden className="ig-gradient pointer-events-none absolute inset-x-0 top-0 h-[3px]" />
      <span className="w-11 h-11 rounded-xl border border-border-strong bg-surface-card flex items-center justify-center shrink-0">
        <InstagramIcon className="h-6 w-6" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-heading text-[1.0625rem] font-semibold text-text-primary">
          {connected ? t('Instagram pipeline numbers are not set up yet') : t('Instagram not connected')}
        </p>
        <p className="text-body-sm text-text-secondary">
          {connected
            ? t('Your Instagram account is connected; comment and DM pipeline numbers appear here once they are set up. The leads below are not affected.')
            : t('Connect it in Settings to see comment and DM pipeline numbers here. The leads below are not affected.')}
        </p>
      </div>
      <LinkButton to="/settings?tab=instagram" icon="settings">
        {connected ? t('Instagram settings') : t('Connect in Settings')}
      </LinkButton>
    </section>
  );
}

/** Kiosk form tab: what these rows are, and whether the server can read the form at all. */
function KioskBanner({ configured, count }: { configured: boolean; count: number }) {
  const t = useT();
  return (
    <section
      className="relative overflow-hidden rounded-xl border border-border-strong shadow-card p-4 flex flex-col md:flex-row md:items-center gap-3"
      style={{ background: 'radial-gradient(120% 120% at 100% 0%, color-mix(in srgb, var(--eko-gold) 16%, transparent) 0%, var(--app-surface) 60%)' }}
    >
      <span className="w-11 h-11 rounded-xl bg-gold/15 border border-gold/30 flex items-center justify-center shrink-0">
        <Icon name="storefront" className="text-[1.4rem] text-gold" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-text-primary flex items-center gap-2 flex-wrap">
          {t('Kiosk Application Form')}
          <Badge tone={configured ? 'active' : 'paused'} dot>
            {configured ? t('Connected') : t('Not connected')}
          </Badge>
        </p>
        <p className="text-body-sm text-text-secondary">
          {configured
            ? t('{count} people applied on the form. Open a row to see the matched campaign on Website signups.', { count })
            : t('NADIA cannot read the form yet, so no applicants are listed.')}
        </p>
      </div>
      <LinkButton to="/ads/signups" icon="open_in_new">
        {t('Website signups')}
      </LinkButton>
    </section>
  );
}
