import { useState } from 'react';
import { useAuth } from '@/app/AuthContext';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { useMutation } from '@/hooks/useMutation';
import { useT } from '@/i18n/I18nContext';
import { adStudioService } from '@/services/adStudio';
import type { AdPreview, Draft, MetaPreviewResult, StudioOptions } from '@/types/adStudio';
import { adViews, mockAdFor } from './draftMedia';
import { AdTabs } from './MediaCard';
import { MockupGallery, PhoneFrame, type MockPlatform } from './PhoneMockup';

/** The preview iframe URL only when it is https and on an origin the server allowed (defence in depth with the CSP). */
export function allowedSrc(src: string | null, origins: string[]): string | null {
  if (!src) return null;
  try {
    const u = new URL(src);
    return u.protocol === 'https:' && origins.includes(u.origin) ? u.toString() : null;
  } catch {
    return null;
  }
}

function MetaFrame({ p }: { p: AdPreview }) {
  const t = useT();
  const src = p.source === 'meta' ? allowedSrc(p.src, p.origins) : null;
  return (
    <PhoneFrame label={p.label} className="snap-start shrink-0">
      {src ? (
        <iframe title={p.label} src={src} sandbox={p.sandbox} referrerPolicy="no-referrer" loading="lazy" className="absolute inset-0 h-full w-full border-0 pt-6" data-testid="meta-gallery-frame" />
      ) : (
        <div className="absolute inset-0 grid place-items-center p-4 text-center text-[0.6875rem] text-slate-500">
          <span>
            <Icon name="visibility_off" className="block mx-auto mb-1 text-[1.25rem]" />
            {t('Meta did not return this preview.')}
          </span>
        </div>
      )}
    </PhoneFrame>
  );
}

/**
 * "See it everywhere": NADIA's drawings of the ad in every placement, and "Preview on Meta", which uploads the media to
 * the ad account (reused at publish) and shows Meta's own previews in sandboxed frames.
 */
export function PlacementsCard({ draft, options }: { draft: Draft; options: StudioOptions }) {
  const t = useT();
  const { can } = useAuth();
  const views = adViews(draft);
  const [position, setPosition] = useState(1);
  const [result, setResult] = useState<{ position: number; data: MetaPreviewResult } | null>(null);
  const view = views.find((v) => v.position === position) ?? views[0];
  const pageName = options.capabilities.facebookPage?.name || options.capabilities.instagramIdentity?.username || 'Eko';
  const platforms: MockPlatform[] = draft.platform === 'facebook' ? ['facebook'] : draft.platform === 'instagram' ? ['instagram'] : ['facebook', 'instagram'];
  const run = useMutation(adStudioService.previewOnMeta, { onSuccess: (data) => setResult({ position, data }) });
  const canPreview = can('ads:manage') && draft.canPreviewOnMeta !== false && draft.mode === 'dry_run';
  const shown = result?.position === position ? result.data : null;

  return (
    <Card className="p-5 space-y-4 relative overflow-hidden" data-testid="placements-card">
      <div className="pointer-events-none absolute -left-20 -bottom-20 h-48 w-48 rounded-full bg-gradient-to-tr from-amber-400/15 via-rose-500/10 to-transparent blur-2xl" aria-hidden />
      <CardHeader
        title={t('See it everywhere')}
        subtitle={t('How the ad looks in Feed, Stories and Reels.')}
        actions={
          canPreview ? (
            <Button size="xs" variant="primary" icon="travel_explore" loading={run.isPending} onClick={() => void run.mutate(draft.id, position)}>
              {t('Preview on Meta')}
            </Button>
          ) : undefined
        }
      />
      <AdTabs count={views.length} value={position} onChange={setPosition} formats={views.map((v) => v.format)} />
      {run.isPending && <p className="text-[0.75rem] text-text-tertiary">{t('Uploading the media to your ad account and asking Meta for previews. Large videos can take a minute.')}</p>}
      {shown ? (
        <div className="space-y-2 nadia-rise">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="active" icon="verified">{t('Meta preview')}</Badge>
            {shown.uploaded.length > 0 && <Badge tone="neutral">{t('{n} uploaded', { n: shown.uploaded.length })}</Badge>}
            {shown.reused.length > 0 && <Badge tone="neutral">{t('{n} reused', { n: shown.reused.length })}</Badge>}
            <button type="button" className="text-[0.75rem] text-text-tertiary underline" onClick={() => setResult(null)}>
              {t('Back to NADIA’s drawings')}
            </button>
          </div>
          <div className="flex gap-4 overflow-x-auto pb-3 snap-x">
            {shown.previews.map((p) => (
              <MetaFrame key={`${p.platform}-${p.format}`} p={p} />
            ))}
          </div>
          <p className="text-[0.6875rem] text-text-tertiary">{shown.note}</p>
        </div>
      ) : (
        <MockupGallery ad={mockAdFor(draft, view, pageName)} platforms={platforms} />
      )}
      {!canPreview && draft.mode === 'dry_run' && (draft.mediaMissing?.length ?? 0) > 0 && (
        <Notice tone="info">{t('Add the missing media first to preview on Meta.')}</Notice>
      )}
    </Card>
  );
}
