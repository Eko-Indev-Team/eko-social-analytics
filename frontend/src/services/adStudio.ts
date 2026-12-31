import { APPROVED_CTAS, BANNED_PHRASES, DEFAULT_BULLETS, demoAccountBalance, demoAnchors, demoStudioOptions, demoVillages } from '@/data/adStudio';
import { ApiError, apiClient } from '@/lib/api/client';
import { config } from '@/lib/config';
import { fromSource, mutateSource, mutateSourceAsync, NotFoundError } from '@/lib/api/source';
import { leadFormProblems } from '@/features/ad-studio/leadFormDefaults';
import { linkDemoCampaignDraft } from '@/services/campaigns';
import { matchesPlatform, type PlatformFilter } from '@/types/platform';
import { knownStates, splitStates } from '@/features/ad-studio/states';
import type {
  AdAccountBalance,
  AdCopy,
  AdFormat,
  AdFormatInput,
  CarouselCard,
  ExtraAd,
  MetaPreviewResult,
  StudioMedia,
  AdPreview,
  AudienceEstimate,
  DetailedTargeting,
  InterestSearch,
  AdsOperation,
  CopyRequest,
  Draft,
  DraftCreateInput,
  DraftInsights,
  DraftSummary,
  AdCopyInput,
  Eligibility,
  ExistingAdSet,
  ExistingDraftInput,
  ExistingTargets,
  ExternalControl,
  LiveEdit,
  SpendingPolicy,
  StudioDestination,
  StudioOptions,
  StudioTargeting,
  StudioVillage,
  TargetingInput,
} from '@/types/adStudio';

/* ------------------------------- Demo helpers ------------------------------- */

const ANGLES = ['general_opportunity', 'women_first', 'shop_owner'];
const OBJECTIVE_MAP: Record<string, string> = {
  leads: 'OUTCOME_LEADS',
  sales: 'OUTCOME_SALES',
  traffic: 'OUTCOME_TRAFFIC',
  awareness: 'OUTCOME_AWARENESS',
  engagement: 'OUTCOME_ENGAGEMENT',
};

function lockedCopy(index: number, angle: string): AdCopy {
  const c = demoStudioOptions.lockedCaptions[index - 1] ?? demoStudioOptions.lockedCaptions[0];
  return {
    headlineLine1: c.hook,
    headlineLine2: '',
    subheading: c.body,
    primaryText: `${c.hook} ${c.body}`,
    description: c.body,
    bullets: [...DEFAULT_BULLETS],
    ctaText: c.ctaText,
    cta: c.cta,
    headline: c.hook,
    angle,
    source: 'locked_caption',
    captionIndex: c.index,
    aiModel: null,
    note: null,
    guardrails: { ok: true, violations: [], removedPhrases: [], ctaReplaced: false },
  };
}

/** Same strict check the server runs on copy a person submits (rules.check_copy). */
export function checkCopy(
  copy: Pick<AdCopy, 'headlineLine1' | 'headlineLine2' | 'subheading' | 'primaryText' | 'description' | 'bullets' | 'ctaText'> & { headline?: string | null },
  angle?: string,
): string[] {
  const violations: string[] = [];
  if (!APPROVED_CTAS.some((c) => c.text === copy.ctaText)) violations.push('The call-to-action must be one of the 4 approved phrases.');
  if (angle !== undefined && !ANGLES.includes(angle)) violations.push(`The creative angle must be one of: ${ANGLES.join(', ')}.`);
  const texts = [copy.headlineLine1, copy.headlineLine2, copy.subheading, copy.primaryText, copy.description, copy.headline ?? '', ...copy.bullets];
  const found = BANNED_PHRASES.filter((p) => texts.some((tx) => tx.toLowerCase().includes(p.toLowerCase())));
  for (const p of found) violations.push(`“${p}” wording is not allowed (eligibility-check messaging is banned).`);
  return violations;
}

function buildTargeting(input: TargetingInput): StudioTargeting {
  if (input.ageMin > input.ageMax) throw new ApiError('Minimum age must not be above maximum age.', 422, 'validation_error');
  const excluded = new Set(demoStudioOptions.districts.filter((d) => d.excluded).map((d) => d.name));
  const states = knownStates(input.states ?? []);
  const stateOf = new Map(demoStudioOptions.districts.map((d) => [d.name, d.state]));
  // Same rule as the server: with states chosen, a district in another state is not used.
  const districts = input.districts.filter((d) => !excluded.has(d) && !(states.length && stateOf.get(d) && !states.includes(stateOf.get(d)!)));
  const removed = input.districts.filter((d) => excluded.has(d));
  const allVillages = Object.values(demoVillages).flat();
  const villages = allVillages.filter((v) => input.villageCodes.includes(v.code));
  const anchors = districts.flatMap((d) => {
    const a = demoAnchors[d];
    return a
      ? Array.from({ length: a.count }, (_, i) => ({
          district: d,
          tehsil: null,
          anchor: `${d} anchor ${i + 1}`,
          state: 'Demo State',
          lat: a.lat + i * 0.1,
          lon: a.lon,
          radiusKm: 15,
          matchPrecision: 'district',
          source: 'existing_csp',
        }))
      : [];
  });
  const unresolvedDistricts = districts.filter((d) => !demoAnchors[d]);
  const pincodes = [...new Set(villages.map((v) => v.pincode).filter((p): p is string => !!p))];
  const metaTargeting: Record<string, unknown> = {
    geo_locations: {
      countries: anchors.length || pincodes.length ? undefined : ['IN'],
      custom_locations: anchors.map((a) => ({ latitude: a.lat, longitude: a.lon, radius: a.radiusKm, distance_unit: 'kilometer' })),
      zips: pincodes.map((p) => ({ key: `IN:${p}` })),
    },
    age_min: input.ageMin,
    age_max: input.ageMax,
    ...(input.gender === 'all' ? {} : { genders: [input.gender === 'male' ? 1 : 2] }),
  };
  const notes: string[] = [];
  if (removed.length) notes.push(`Removed (already saturated): ${removed.join(', ')}.`);
  if (unresolvedDistricts.length) notes.push(`No reference locations for ${unresolvedDistricts.join(', ')}: a live publish would look them up with Meta location search (50 km).`);
  const split = splitStates(states, districts, demoStudioOptions.districts);
  if (split.whole.length) {
    delete (metaTargeting.geo_locations as Record<string, unknown>).countries;
    notes.push(`Whole state: ${split.whole.join(', ')}. A live publish looks up each state on Meta and refuses to publish if one cannot be found.`);
  }
  return { ...input, states, regionStates: split.whole, narrowedStates: split.narrowed, districts, removed, anchors, villages, pincodes, unresolvedDistricts, metaTargeting, notes };
}

const drafts: Draft[] = [];

function toSummary(d: Draft): DraftSummary {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const {
    brief: _b,
    copy: _c,
    targeting: _t,
    destination: _d,
    leadForm: _lf,
    guardrails: _g,
    imageSource: _i,
    payload: _p,
    canPublish: _cp,
    canActivate: _ca,
    publishedAt: _pa,
    activatedAt: _aa,
    publishedWith: _pw,
    notes: _n,
    ...summary
  } = d;
  return summary;
}

function demoCreateDraft(input: DraftCreateInput): Draft {
  const violations = checkCopy(input.copy, input.brief.angle);
  const destinationType: StudioDestination = input.brief.destination === 'lead_form' ? 'lead_form' : 'website';
  const platform = input.platform ?? 'both';
  let url = (input.destination.url || demoStudioOptions.defaults.destinationUrl).trim();
  if (!/^[a-z]+:\/\//i.test(url)) url = `https://${url}`;
  if (destinationType === 'website' && !/^https?:\/\/[^\s/]+\.[^\s]+/i.test(url)) violations.push('The destination must be an http(s) website address.');
  if (destinationType === 'lead_form') {
    if (!input.leadForm) violations.push('A lead-form ad needs the form questions.');
    else violations.push(...leadFormProblems(input.leadForm));
  }
  if (violations.length)
    throw new ApiError('The ad copy breaks the locked rules.', 422, 'validation_error', {
      error: { code: 'validation_error', message: 'The ad copy breaks the locked rules.', details: { violations } },
    });
  const targeting = buildTargeting(input.targeting);
  const defaults = demoStudioOptions.defaults.brief;
  const brief = {
    product: input.brief.product || defaults.product || '',
    description: input.brief.description || defaults.description || '',
    objective: input.brief.objective || 'leads',
    tone: input.brief.tone || defaults.tone || '',
    visual_style: input.brief.visualStyle || defaults.visual_style || '',
    language: input.brief.language || 'hindi',
    angle: input.brief.angle || 'general_opportunity',
    destination: destinationType,
  };
  const locked = input.copy.captionIndex ? lockedCopy(input.copy.captionIndex, brief.angle) : null;
  const unchanged =
    locked &&
    locked.primaryText === input.copy.primaryText &&
    locked.headlineLine1 === input.copy.headlineLine1 &&
    locked.subheading === input.copy.subheading &&
    locked.description === input.copy.description;
  const source = input.copy.source === 'ai' ? 'ai' : unchanged ? input.copy.source : 'custom';
  const headline = `${input.copy.headlineLine1} ${input.copy.headlineLine2}`.trim();
  const cta = APPROVED_CTAS.find((c) => c.text === input.copy.ctaText)!.metaType;
  const now = new Date().toISOString();
  const id = `ads_demo${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
  const objective = OBJECTIVE_MAP[brief.objective] ?? 'OUTCOME_TRAFFIC';
  const publisherPlatforms = platform === 'both' ? ['facebook', 'instagram'] : [platform];
  const leadForm = destinationType === 'lead_form' && input.leadForm ? structuredClone(input.leadForm) : null;
  const linkData =
    destinationType === 'lead_form'
      ? {
          message: input.copy.primaryText,
          link: 'http://fb.me/',
          name: headline,
          description: input.copy.description,
          image_hash: null,
          call_to_action: { type: cta, value: { lead_gen_form_id: '<lead form id from Meta>' } },
        }
      : { message: input.copy.primaryText, link: url, name: headline, description: input.copy.description, image_hash: null, call_to_action: { type: cta } };
  const draft: Draft = {
    id,
    platform,
    campaignId: input.campaignId ?? null,
    status: 'built',
    mode: 'dry_run',
    createdAt: now,
    updatedAt: now,
    createdByName: 'Demo User',
    headline,
    angle: brief.angle,
    objective: brief.objective,
    copySource: source,
    districts: targeting.districts,
    pincodeCount: targeting.pincodes.length,
    dailyBudget: targeting.dailyBudget,
    hasImage: false,
    imageUrl: null,
    metaIds: { campaignId: null, adSetId: null, imageHash: null, creativeId: null, adId: null },
    error: null,
    brief,
    copy: { ...input.copy, headline, cta, angle: brief.angle, source, note: null, guardrails: { ok: true, violations: [], removedPhrases: [], ctaReplaced: false } },
    targeting,
    destination: { type: destinationType, url: destinationType === 'lead_form' ? '' : url, number: input.destination.number },
    leadForm,
    guardrails: { maxDailySpend: targeting.dailyBudget, targetCpa: input.targetCpa },
    imageSource: null,
    payload: {
      campaign: { name: `${brief.product} - ${brief.objective}`, objective, status: 'PAUSED', special_ad_categories: [] },
      ad_set: {
        name: `${brief.product} - AdSet 1`,
        campaign_id: '<campaign id from Meta>',
        daily_budget: Math.round(targeting.dailyBudget * 100),
        billing_event: 'IMPRESSIONS',
        optimization_goal: destinationType === 'lead_form' ? 'LEAD_GENERATION' : 'LINK_CLICKS',
        ...(destinationType === 'lead_form' ? { destination_type: 'ON_AD', promoted_object: { page_id: '<META_ADS_PAGE_ID not set>' } } : {}),
        targeting: { ...targeting.metaTargeting, publisher_platforms: publisherPlatforms },
        status: 'PAUSED',
      },
      ad_image: { upload: null },
      ...(leadForm
        ? {
            lead_form: {
              page_id: '<META_ADS_PAGE_ID not set>',
              name: `${brief.product} form`,
              privacy_policy: { url: leadForm.privacyPolicyUrl },
              questions: leadForm.questions.map((q) =>
                q.type === 'custom'
                  ? { type: 'CUSTOM', key: q.key, label: q.label, options: q.options?.map((o) => ({ value: o, key: o.toLowerCase() })) }
                  : { type: q.type.toUpperCase() },
              ),
              context_card: { content: [leadForm.intro] },
              thank_you_page: { body: leadForm.thankYouText },
            },
          }
        : {}),
      ad_creative: { name: `${brief.product} creative`, object_story_spec: { page_id: '<META_ADS_PAGE_ID not set>', link_data: linkData } },
      ad: { name: `${brief.product} - Ad 1`, adset_id: '<ad set id from Meta>', creative: { creative_id: '<creative id from Meta>' }, status: 'PAUSED' },
      review: {
        unresolved_districts: targeting.unresolvedDistricts,
        states: { chosen: targeting.states ?? [], whole_states: targeting.regionStates ?? [], narrowed_to_districts: targeting.narrowedStates ?? {} },
        placements: targeting.placements,
        schedule_days: targeting.scheduleDays,
        schedule_note: 'Run length is for your planning only: no end date is sent to Meta. Pause the ad when you are done.',
        call_whatsapp_number: input.destination.number,
      },
    },
    canPublish: false,
    canActivate: false,
    publishedAt: null,
    activatedAt: null,
    publishedWith: null,
    notes: [
      'Dry run: nothing was sent to Meta. This is exactly what would be sent.',
      'Sample mode: live publishing is not available.',
      'No picture yet: add one before publishing.',
    ],
  };
  drafts.unshift(draft);
  if (draft.campaignId) linkDemoCampaignDraft(draft.campaignId, draft.id);
  return draft;
}

/** A few sample drafts (one per platform) so the Drafts list is not empty in demo mode. */
function seedDemoDrafts() {
  const base = (index: number, angle: 'general_opportunity' | 'women_first' | 'shop_owner'): DraftCreateInput => {
    const c = lockedCopy(index, angle);
    return {
      brief: { product: demoStudioOptions.defaults.brief.product, objective: 'leads', language: 'hindi', angle },
      copy: {
        headlineLine1: c.headlineLine1,
        headlineLine2: '',
        subheading: c.subheading,
        primaryText: c.primaryText,
        description: c.description,
        bullets: c.bullets,
        ctaText: c.ctaText,
        source: 'locked_caption',
        captionIndex: c.captionIndex,
        aiModel: null,
      },
      targeting: { districts: ['Demo District A'], villageCodes: [], ageMin: 21, ageMax: 45, gender: 'all', dailyBudget: 500, scheduleDays: 7, placements: 'advantage' },
      destination: { url: demoStudioOptions.defaults.destinationUrl, number: null },
      targetCpa: 150,
    };
  };
  const fb = base(1, 'general_opportunity');
  const seeds: Array<{ input: DraftCreateInput; daysAgo: number }> = [
    {
      input: {
        ...fb,
        platform: 'facebook',
        brief: { ...fb.brief, destination: 'lead_form' },
        leadForm: {
          intro: 'Become an SBI banking point (CSP) in your village. Share a few details and our team will call you.',
          questions: [
            { key: 'full_name', type: 'full_name', label: 'Full name' },
            { key: 'phone', type: 'phone', label: 'Phone number' },
            { key: 'pincode', type: 'zip', label: 'PIN code' },
            { key: 'education', type: 'custom', label: 'Highest education', options: ['10th', '12th or Intermediate', 'Graduate', 'Post-graduate'] },
          ],
          privacyPolicyUrl: 'https://example.com/demo-privacy',
          thankYouText: 'Thank you! Our team will call you.',
        },
      },
      daysAgo: 3,
    },
    { input: { ...base(2, 'women_first'), platform: 'instagram' }, daysAgo: 6 },
    { input: { ...base(3, 'shop_owner'), platform: 'both' }, daysAgo: 9 },
  ];
  for (const { input, daysAgo } of seeds) {
    const d = demoCreateDraft(input);
    const when = new Date(Date.now() - daysAgo * 86_400_000).toISOString();
    d.createdAt = when;
    d.updatedAt = when;
  }
  drafts.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}
seedDemoDrafts();

/** Sample data: what each ad still needs before publish (the server's rules, in short). */
function demoMediaMissing(d: Draft): string[] {
  const has = new Set((d.media ?? []).filter((m) => m.status === 'ready').map((m) => `${m.position}:${m.slot}`));
  const ads: [number, { format?: AdFormat; cards?: CarouselCard[] }][] = [[1, d.copy], ...(d.extraAds ?? []).map((a) => [a.position, a] as [number, ExtraAd])];
  const out: string[] = [];
  for (const [p, copy] of ads) {
    const label = ads.length > 1 ? `Ad ${p}` : 'The ad';
    if (copy.format === 'video') {
      if (!has.has(`${p}:video`)) out.push(`${label}: upload the video.`);
      if (!has.has(`${p}:thumbnail`)) out.push(`${label}: choose a thumbnail for the video.`);
    } else if (copy.format === 'carousel') {
      (copy.cards ?? []).forEach((c, i) => !has.has(`${p}:card-${c.key}`) && out.push(`${label}: card ${i + 1} needs a picture.`));
    }
  }
  return out;
}

function demoPutMedia(id: string, position: number, slot: string, kind: 'image' | 'video', file: Blob, contentType: string): Draft {
  const d = findDraft(id);
  const row: StudioMedia = {
    id: `med_${Math.random().toString(16).slice(2, 14)}`, position, slot, kind, contentType, sizeBytes: file.size, receivedBytes: file.size,
    status: 'ready', durationMs: null, url: typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null, chunkBytes: 8 * 1024 * 1024,
  };
  d.media = [...(d.media ?? []).filter((m) => !(m.position === position && m.slot === slot)), row];
  d.mediaMissing = demoMediaMissing(d);
  return d;
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function findDraft(id: string): Draft {
  const d = drafts.find((x) => x.id === id);
  if (!d) throw new NotFoundError('Draft', id);
  return d;
}

/* --------------------------------- Service ---------------------------------- */

/** Ad Studio: options, copy, targeting preview, dry-run drafts, picture, live publish/activate (ads:manage) and insights. */
export const adStudioService = {
  options: () => fromSource<StudioOptions>(() => demoStudioOptions, '/ads/studio/options'),

  villages: (district: string) => fromSource<StudioVillage[]>(() => demoVillages[district] ?? [], `/ads/studio/villages?district=${encodeURIComponent(district)}`),

  copy: (body: CopyRequest) =>
    mutateSource<AdCopy>(
      () => {
        const angle = body.brief.angle ?? 'general_opportunity';
        const copy = lockedCopy(body.captionIndex ?? 1, angle);
        if (body.mode === 'generate')
          return { ...copy, source: 'locked_caption_fallback', note: 'Not AI-written: AI copy is not set up in sample mode. An approved locked caption is shown instead.' };
        return copy;
      },
      { method: 'post', path: '/ads/studio/copy', body },
    ),

  targeting: (body: TargetingInput) => mutateSource<StudioTargeting>(() => buildTargeting(body), { method: 'post', path: '/ads/studio/targeting', body }),

  createDraft: (body: DraftCreateInput) => mutateSource<Draft>(() => demoCreateDraft(body), { method: 'post', path: '/ads/studio/drafts', body }),

  /** Recent drafts, optionally one platform only (a Both draft matches Facebook and Instagram). */
  drafts: (platform: PlatformFilter = 'all') =>
    fromSource<DraftSummary[]>(
      () => drafts.filter((d) => matchesPlatform(d.platform, platform)).map(toSummary),
      platform === 'all' ? '/ads/studio/drafts?limit=50' : `/ads/studio/drafts?limit=50&platform=${platform}`,
    ),

  draft: (id: string) => fromSource<Draft>(() => findDraft(id), `/ads/studio/drafts/${encodeURIComponent(id)}`),

  /** P1-6: the drafts behind one NADIA campaign or one Meta ad (campaign detail and the Ads table's controls). */
  draftsFor: (link: { campaignId: string } | { metaAdId: string }) =>
    fromSource<DraftSummary[]>(
      () => drafts.filter((d) => ('campaignId' in link ? d.campaignId === link.campaignId : d.metaIds.adId === link.metaAdId)).map(toSummary),
      'campaignId' in link
        ? `/ads/studio/drafts?limit=50&campaignId=${encodeURIComponent(link.campaignId)}`
        : `/ads/studio/drafts?limit=50&metaAdId=${encodeURIComponent(link.metaAdId)}`,
    ),

  deleteDraft: (id: string) =>
    mutateSource<void>(
      () => {
        findDraft(id);
        drafts.splice(
          drafts.findIndex((d) => d.id === id),
          1,
        );
      },
      { method: 'delete', path: `/ads/studio/drafts/${encodeURIComponent(id)}` },
    ),

  uploadImage: (id: string, file: File) => {
    if (config.dataSource === 'api') return apiClient.putBinary<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/image`, file, file.type);
    return mutateSourceAsync<Draft>(
      async () => {
        const d = findDraft(id);
        if (!demoStudioOptions.capabilities.acceptedImageTypes.includes(file.type)) throw new ApiError('Use a JPEG, PNG or WebP picture.', 422, 'validation_error');
        if (file.size > demoStudioOptions.capabilities.maxImageBytes) throw new ApiError('The picture is too large (max 8 MB).', 413, 'payload_too_large');
        Object.assign(d, { hasImage: true, imageUrl: URL.createObjectURL(file), imageSource: 'upload', notes: d.notes.filter((n) => !n.startsWith('No picture')) });
        d.payload.ad_image = { upload: "the draft's picture" };
        return d;
      },
      { method: 'put', path: '' },
    );
  },

  /** Single image / single video / carousel for ad `position` (1–4). Files of removed cards are dropped by the server. */
  setFormat: (id: string, input: AdFormatInput) =>
    mutateSource<Draft>(
      () => {
        const d = findDraft(id);
        const cards = (input.cards ?? []).map((c) => ({ key: c.key, headline: c.headline, description: c.description ?? '', link: c.link ?? null, hasVideo: false }));
        if (input.format === 'carousel' && (cards.length < 2 || cards.length > 10)) throw new ApiError('A carousel needs 2 to 10 cards.', 422, 'validation_error');
        const fields = { format: input.format, cards: input.format === 'carousel' ? cards : [], multiShareOptimized: input.multiShareOptimized ?? true, endCard: input.endCard ?? true };
        if (input.position === 1) Object.assign(d.copy, fields);
        else Object.assign(d.extraAds?.find((a) => a.position === input.position) ?? {}, fields);
        const keep = new Set(cards.flatMap((c) => [`card-${c.key}`, `card-${c.key}-video`]));
        d.media = (d.media ?? []).filter((m) => m.position !== input.position || (input.format === 'video' ? ['video', 'thumbnail'].includes(m.slot) : keep.has(m.slot)));
        d.mediaMissing = demoMediaMissing(d);
        return d;
      },
      { method: 'put', path: `/ads/studio/drafts/${encodeURIComponent(id)}/format`, body: input },
    ),

  /** A video's thumbnail or a carousel card's picture (JPEG / PNG / WebP, ≤ 8 MB). */
  uploadMediaImage: (id: string, position: number, slot: string, file: Blob, contentType: string) => {
    const path = `/ads/studio/drafts/${encodeURIComponent(id)}/media/${position}/${encodeURIComponent(slot)}/image`;
    if (config.dataSource === 'api') return apiClient.putBinary<Draft>(path, file, contentType);
    return mutateSourceAsync<Draft>(async () => {
      if (!demoStudioOptions.capabilities.acceptedImageTypes.includes(contentType)) throw new ApiError('Use a JPEG, PNG or WebP picture.', 422, 'validation_error');
      return demoPutMedia(id, position, slot, 'image', file, contentType);
    }, { method: 'put', path });
  },

  /**
   * A video (MP4 / MOV) in the server's parts (8 MB each, one request per part, in order; a failed part is retried once),
   * then checked and attached. `onProgress(0…1)` follows the bytes sent.
   */
  uploadVideo: async (id: string, position: number, slot: string, file: File, onProgress?: (fraction: number) => void): Promise<Draft> => {
    const base = `/ads/studio/drafts/${encodeURIComponent(id)}/media`;
    const types = demoStudioOptions.capabilities.acceptedVideoTypes ?? ['video/mp4', 'video/quicktime'];
    const type = file.type || 'video/mp4';
    if (!types.includes(type)) throw new ApiError('Upload an MP4 or MOV video.', 422, 'validation_error');
    if (config.dataSource !== 'api') {
      onProgress?.(1);
      return clone(demoPutMedia(id, position, slot, 'video', file, type));
    }
    const row = await apiClient.post<StudioMedia>(`${base}/${position}/${encodeURIComponent(slot)}/video`, { contentType: type, size: file.size });
    const step = row.chunkBytes;
    for (let seq = 0, start = 0; start < file.size; seq += 1, start += step) {
      const part = file.slice(start, Math.min(start + step, file.size));
      const send = () => apiClient.putBinary<StudioMedia>(`${base}/${row.id}/chunk?seq=${seq}`, part, 'application/octet-stream');
      await send().catch((err) => (err instanceof ApiError && err.status && err.status < 500 ? Promise.reject(err) : send()));
      onProgress?.(Math.min(1, (start + part.size) / file.size));
    }
    return apiClient.post<Draft>(`${base}/${row.id}/complete`);
  },

  deleteMedia: (id: string, mediaId: string) =>
    mutateSource<Draft>(
      () => {
        const d = findDraft(id);
        d.media = (d.media ?? []).filter((m) => m.id !== mediaId);
        d.mediaMissing = demoMediaMissing(d);
        return d;
      },
      { method: 'delete', path: `/ads/studio/drafts/${encodeURIComponent(id)}/media/${encodeURIComponent(mediaId)}` },
    ),

  /** Upload the draft's media to the ad account (reused at publish) and get Meta's own previews; never in sample data. */
  previewOnMeta: (id: string, position = 1) =>
    metaWrite<MetaPreviewResult>(`/ads/studio/drafts/${encodeURIComponent(id)}/meta-preview?position=${position}`),

  removeImage: (id: string) =>
    mutateSource<Draft>(
      () => {
        const d = findDraft(id);
        Object.assign(d, { hasImage: false, imageUrl: null, imageSource: null });
        return d;
      },
      { method: 'delete', path: `/ads/studio/drafts/${encodeURIComponent(id)}/image` },
    ),

  generateImage: (id: string) =>
    mutateSource<Draft>(
      () => {
        throw new ApiError('Picture generation is not set up.', 409, 'not_configured');
      },
      { method: 'post', path: `/ads/studio/drafts/${encodeURIComponent(id)}/image/generate` },
    ),

  /** Omit `instagramAccountId` to publish with the server's Meta token; give one to publish with that account (Instagram placements only).
   *  `idempotencyKey`: one per intent (the same key + request never sends twice). */
  publish: (id: string, instagramAccountId?: string, idempotencyKey?: string) =>
    metaWrite<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/publish`, instagramAccountId ? { instagramAccountId } : undefined, idempotencyKey),

  activate: (id: string, confirmDailyBudget: number, idempotencyKey?: string) =>
    metaWrite<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/activate`, { confirmDailyBudget }, idempotencyKey),

  /** Provider-backed pause (safety action) or resume (spends money: the daily budget is confirmed). */
  delivery: (id: string, status: 'active' | 'paused', confirmDailyBudget?: number, idempotencyKey?: string) =>
    metaWrite<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/delivery`, { status, ...(confirmDailyBudget ? { confirmDailyBudget } : {}) }, idempotencyKey),

  /**
   * P1-6: one change to a published ad on Meta: its campaign name or its daily budget. A budget increase repeats the new
   * amount in `confirmDailyBudget` (the server refuses an unconfirmed increase); a decrease needs no confirmation.
   */
  updateCampaign: (id: string, change: { name: string } | { dailyBudget: number; confirmDailyBudget?: number }, idempotencyKey?: string) => {
    if (config.dataSource !== 'api')
      return Promise.reject(new ApiError('Sample data: nothing is sent to Meta, so nothing was changed.', 409, 'demo_workspace'));
    return apiClient.patch<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/business-campaign`, change,
      idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined);
  },

  /** P1-10: Meta's interest/behaviour search; sample data never searches Meta. */
  interests: (q: string, kind: DetailedTargeting['kind']) =>
    fromSource<InterestSearch>(
      () => ({ q, kind, results: [], available: false, reason: 'demo', note: 'Sample data: detailed targeting search needs a connected Facebook business.' }),
      `/ads/studio/interests?q=${encodeURIComponent(q)}&kind=${kind}`,
    ),

  /** P1-10: Meta's delivery estimate for a draft, or unavailable. */
  estimate: (id: string) =>
    fromSource<AudienceEstimate>(
      () => ({ lower: null, upper: null, ready: null, available: false, reason: 'demo', note: 'Sample data: no estimate from Meta.' }),
      `/ads/studio/drafts/${encodeURIComponent(id)}/estimate`,
    ),

  /** P1-12: Meta's preview of a published ad; a draft not on Meta (or sample data) gets the labelled mock-up. */
  preview: (id: string, platform: AdPreview['platform'], format: AdPreview['format']) =>
    fromSource<AdPreview>(
      () => ({ platform, format, adFormat: '', source: 'mockup', label: 'Not a Meta preview', src: null, sandbox: '', origins: [],
        reason: 'not_on_meta', note: 'Sample data: this is NADIA’s own mock-up.' }),
      `/ads/studio/drafts/${encodeURIComponent(id)}/preview?platform=${platform}&format=${format}`,
    ),

  /** P1-13: one journalled edit of the published ad set or ad (only what `draft.editOptions` lists). */
  editLive: (id: string, change: LiveEdit, idempotencyKey?: string) => {
    if (config.dataSource !== 'api')
      return Promise.reject(new ApiError('Sample data: nothing is sent to Meta, so nothing was changed.', 409, 'demo_workspace'));
    return apiClient.post<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/edits`, change,
      idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined);
  },

  /** P1-13: a deep copy on Meta, always PAUSED; resolves to the new draft (or the source when not confirmed). */
  copyLive: (id: string, idempotencyKey?: string) => {
    if (config.dataSource !== 'api')
      return Promise.reject(new ApiError('Sample data: nothing is sent to Meta, so nothing was copied.', 409, 'demo_workspace'));
    return apiClient.post<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/copies`, undefined,
      idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined);
  },

  /** Read-only: the server reads the ad account from Meta. Unknown is never shown as healthy. */
  eligibility: (id: string, action: 'publish' | 'activate' | 'resume' | 'budget_increase') =>
    fromSource<Eligibility>(
      () => ({
        action,
        eligible: false,
        checks: [{ key: 'workspace_mode', status: 'blocked', message: 'Sample data: nothing is ever sent to Meta.', required: true }],
        account: null,
        evaluatedAt: new Date().toISOString(),
        blocking: ['workspace_mode'],
      }),
      `/ads/studio/drafts/${encodeURIComponent(id)}/eligibility?action=${action}`,
    ),

  /** A local dry-run copy: never a Meta object, no Meta ids. */
  duplicate: (id: string) =>
    mutateSource<Draft>(
      () => {
        const src = findDraft(id);
        const copy: Draft = {
          ...src,
          id: `ads_${Math.random().toString(16).slice(2, 18).padEnd(16, '0')}`,
          mode: 'dry_run',
          status: 'built',
          metaIds: { campaignId: null, adSetId: null, imageHash: null, creativeId: null, adId: null },
          operation: null,
          providerState: null,
          error: null,
          publishedAt: null,
          activatedAt: null,
          publishedWith: null,
          specialAdCategory: { status: 'undeclared' },
          createdAt: new Date().toISOString(),
        };
        drafts.unshift(copy);
        return copy;
      },
      { method: 'post', path: `/ads/studio/drafts/${encodeURIComponent(id)}/duplicate` },
    ),

  declareCategory: (id: string, categories: string[], statement: string) =>
    mutateSource<Draft>(
      () => {
        const d = findDraft(id);
        d.specialAdCategory = { status: 'declared', categories, statement, declared_by: 'You', declared_at: new Date().toISOString() };
        return d;
      },
      { method: 'post', path: `/ads/studio/drafts/${encodeURIComponent(id)}/special-ad-category`, body: { categories, statement, confirm: true } },
    ),

  operations: (draftId: string) =>
    fromSource<AdsOperation[]>(() => [], `/ads/studio/operations?draftId=${encodeURIComponent(draftId)}`),

  /** "Check with Meta": read-only reconciliation; never resends anything. */
  reconcile: (operationId: string) =>
    metaWrite<{ decided: boolean; message: string; operation: AdsOperation }>(`/ads/studio/operations/${encodeURIComponent(operationId)}/reconcile`),

  /** An Owner/Admin records what Meta Ads Manager shows (human evidence, never shown as Meta's). */
  resolve: (operationId: string, outcome: string, statement: string, providerIds: Record<string, string> = {}, external = false) =>
    metaWrite<AdsOperation>(`/ads/studio/operations/${encodeURIComponent(operationId)}/resolve`, {
      outcome,
      statement,
      providerIds,
      external,
      confirm: true,
    }),

  /** Wave 0 B3: may NADIA change campaigns created in Ads Manager? Sample data: always off. */
  externalControl: () =>
    fromSource<ExternalControl>(() => ({ externalAdsControl: 'off', canChange: false }), '/ads/studio/external-control'),

  setExternalControl: (value: ExternalControl['externalAdsControl']) =>
    mutateSource<ExternalControl>(
      () => {
        throw new ApiError('Sample data: this setting is changed in a live workspace.', 409, 'demo_workspace');
      },
      { method: 'put', path: '/ads/studio/external-control', body: { externalAdsControl: value, confirm: true } },
    ),

  /** Several ads, one budget: campaigns and ad sets new ads can be added to (from the last sync; sample data: none). */
  existingTargets: () =>
    fromSource<ExistingTargets>(() => ({ campaigns: [], externalAdsControl: 'off', maxAds: 4, recommendedMax: 4 }), '/ads/studio/existing-targets'),

  /** One ad set read live from Meta (read-only; never in the demonstration workspace). */
  existingTarget: (adSetId: string) =>
    fromSource<ExistingAdSet>(() => {
      throw new ApiError('Sample data: ad sets are read from Meta in a live workspace.', 409, 'demo_workspace');
    }, `/ads/studio/existing-targets/${encodeURIComponent(adSetId)}`),

  /** A dry-run draft adding 1–4 PAUSED ads to an existing ad set (its budget is shared and never changed). */
  createExistingDraft: (body: ExistingDraftInput) =>
    mutateSource<Draft>(
      () => {
        throw new ApiError('Sample data: ads are added to existing campaigns in a live workspace.', 409, 'demo_workspace');
      },
      { method: 'post', path: '/ads/studio/drafts/existing', body },
    ),

  /** Replace ads 2–4 of a dry-run draft (an empty list leaves only ad 1). */
  setExtraAds: (id: string, ads: AdCopyInput[]) =>
    mutateSource<Draft>(
      () => {
        throw new ApiError('Sample data: more ads are added in a live workspace.', 409, 'demo_workspace');
      },
      { method: 'put', path: `/ads/studio/drafts/${encodeURIComponent(id)}/ads`, body: { ads } },
    ),

  /** The picture of ad 2, 3 or 4 (without one, the ad uses ad 1's picture). */
  uploadAdImage: (id: string, position: number, file: File) => {
    if (config.dataSource === 'api') return apiClient.putBinary<Draft>(`/ads/studio/drafts/${encodeURIComponent(id)}/ads/${position}/image`, file, file.type);
    return Promise.reject(new ApiError('Sample data: pictures are added in a live workspace.', 409, 'demo_workspace'));
  },

  removeAdImage: (id: string, position: number) =>
    mutateSource<Draft>(
      () => {
        throw new ApiError('Sample data: pictures are changed in a live workspace.', 409, 'demo_workspace');
      },
      { method: 'delete', path: `/ads/studio/drafts/${encodeURIComponent(id)}/ads/${position}/image` },
    ),

  /** The Meta ad account's amount due with NADIA's GST estimate (read only; demo mode: sample figures). */
  accountBalance: () => fromSource<AdAccountBalance>(demoAccountBalance, '/ads/studio/account-balance'),

  spendingPolicy: () =>
    fromSource<SpendingPolicy>(
      () => ({ maxDailyBudget: null, currency: 'INR', configured: false, note: null, updatedAt: null, updatedBy: null, message: null }),
      '/ads/studio/spending-policy',
    ),

  setSpendingPolicy: (maxDailyBudget: number | null, note?: string) =>
    mutateSource<SpendingPolicy>(
      () => {
        throw new ApiError('Sample data: the spending limit is set in a live workspace.', 409, 'demo_workspace');
      },
      { method: 'put', path: '/ads/studio/spending-policy', body: { maxDailyBudget, note: note || null, confirm: true } },
    ),

  insights: (id: string) =>
    fromSource<DraftInsights>(
      () => {
        const d = findDraft(id);
        return {
          draftId: d.id,
          mode: d.mode,
          available: false,
          source: 'none',
          metrics: null,
          advice: [],
          guardrails: d.guardrails,
          fetchedAt: null,
          note: 'No results: this ad was not published to Meta (dry run), so there are no real numbers. NADIA does not show example numbers.',
        };
      },
      `/ads/studio/drafts/${encodeURIComponent(id)}/insights`,
    ),
};

/** A Meta-changing request. Sample data never changes Meta (and never pretends it did). */
async function metaWrite<T>(path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
  if (config.dataSource === 'api') return apiClient.post<T>(path, body, idempotencyKey ? { headers: { 'Idempotency-Key': idempotencyKey } } : undefined);
  throw new ApiError('Sample data: nothing is sent to Meta, so nothing was published, started or paused.', 409, 'demo_workspace');
}

/** A fresh idempotency key for one user intent (kept until that intent succeeds or fails definitively). */
export function newIdempotencyKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  return c?.randomUUID ? c.randomUUID() : `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

/** The eligibility block from a 409 `not_eligible` error (or null). */
export function eligibilityFromError(err: unknown): Eligibility | null {
  if (!(err instanceof ApiError)) return null;
  const details = (err.body as { error?: { details?: { eligibility?: Eligibility } } } | undefined)?.error?.details;
  return details?.eligibility ?? null;
}

/** `details.violations` from a 422 guardrail error (or []). */
export function guardrailViolations(err: unknown): string[] {
  if (!(err instanceof ApiError)) return [];
  const details = (err.body as { error?: { details?: { violations?: unknown } } } | undefined)?.error?.details;
  return Array.isArray(details?.violations) ? details.violations.filter((v): v is string => typeof v === 'string') : [];
}
