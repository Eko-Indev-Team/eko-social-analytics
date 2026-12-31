import { useCallback, useMemo, useState } from 'react';
import { categoryConflicts, restrictionReason } from './specialCategory';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Checkbox, Field, Select, TextInput } from '@/components/ui/Controls';
import { Icon } from '@/components/ui/Icon';
import { Notice } from '@/components/ui/Misc';
import { useMutation } from '@/hooks/useMutation';
import { useQuery } from '@/hooks/useQuery';
import { msg, useT } from '@/i18n/I18nContext';
import { cn } from '@/lib/format';
import { adStudioService, checkCopy } from '@/services/adStudio';
import type {
  AdCopy,
  DraftCreateInput,
  LeadFormSpec,
  StudioAngle,
  StudioBidStrategy,
  DetailedTargeting,
  StudioBudgetLevel,
  StudioBudgetType,
  StudioDestination,
  StudioGender,
  StudioObjective,
  StudioOptions,
  StudioPlacements,
  StudioTargeting,
  StudioVillage,
  TargetingInput,
} from '@/types/adStudio';
import { FACEBOOK_POSITIONS, INSTAGRAM_POSITIONS } from '@/types/adStudio';
import type { Platform } from '@/types/platform';
import { defaultLeadForm, leadFormProblems } from './leadFormDefaults';
import { LeadFormEditor } from './LeadFormEditor';
import { AudiencePicker } from './AudiencePicker';
import { CopySourceBadge, inr } from './studioUi';
import { districtsInStates, knownStates, splitStates, STATE_REGIONS } from './states';

/**
 * The Ad Studio building blocks, used by the New campaign flow (/campaigns/new):
 * `useStudioForm` keeps the state of every ad step, and each `Studio…Step` renders one step's fields.
 * Building is always a dry run: the exact Meta requests are prepared, nothing is sent.
 */

export const textareaCls =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder:text-text-subtle focus:outline-none focus:ring-0 focus:border-border-focused';

/** All state of the ad part of a new campaign (brief, words, targeting, destination). */
export function useStudioForm(options: StudioOptions) {
  const t = useT();
  const d = options.defaults;

  const [angle, setAngle] = useState<StudioAngle>((d.brief.angle as StudioAngle) ?? 'general_opportunity');
  const [objective, setObjective] = useState<StudioObjective>((d.brief.objective as StudioObjective) ?? 'leads');
  const [language, setLanguage] = useState<'hindi' | 'english'>(d.brief.language === 'english' ? 'english' : 'hindi');
  const [product, setProduct] = useState(d.brief.product ?? '');
  const [description, setDescription] = useState(d.brief.description ?? '');
  const [captionIndex, setCaptionIndex] = useState(1);
  const [copy, setCopy] = useState<AdCopy | null>(null);
  const [edited, setEdited] = useState(false);

  const [states, setStates] = useState<string[]>([]);
  // Once someone changes the States picker, the campaign's target regions no longer overwrite it.
  const [statesTouched, setStatesTouched] = useState(false);
  const [districts, setDistricts] = useState<string[]>([]);
  const [villageCodes, setVillageCodes] = useState<string[]>([]);
  const [ageMin, setAgeMin] = useState(d.targeting.ageMin);
  const [ageMax, setAgeMax] = useState(d.targeting.ageMax);
  const [gender, setGender] = useState<StudioGender>(d.targeting.gender);
  const [dailyBudget, setDailyBudget] = useState(d.targeting.dailyBudget);
  const [scheduleDays, setScheduleDays] = useState(d.targeting.scheduleDays);
  // Batch 6 (P1-7, P1-8, P1-9): run window, budget type, bid and placements.
  const [placements, setPlacements] = useState<StudioPlacements>(d.targeting.placements);
  const [facebookPositions, setFacebookPositions] = useState<string[]>([]);
  const [instagramPositions, setInstagramPositions] = useState<string[]>([]);
  const [startTime, setStartTime] = useState('');
  const [endTime, setEndTime] = useState('');
  const [budgetType, setBudgetType] = useState<StudioBudgetType>('daily');
  const [lifetimeBudget, setLifetimeBudget] = useState(0);
  const [budgetLevel, setBudgetLevel] = useState<StudioBudgetLevel>('ad_set');
  const [bidStrategy, setBidStrategy] = useState<StudioBidStrategy>('LOWEST_COST_WITHOUT_CAP');
  const [bidAmount, setBidAmount] = useState(0);
  const [detailedTargeting, setDetailedTargeting] = useState<DetailedTargeting[]>([]);
  const [preview, setPreview] = useState<StudioTargeting | null>(null);

  const [destination, setDestination] = useState<StudioDestination>('website');
  const [url, setUrl] = useState(d.destinationUrl);
  const [phone, setPhone] = useState('');
  const [targetCpa, setTargetCpa] = useState<number>(d.targetCpa);
  const [adAccountId, setAdAccountId] = useState('');
  const [leadForm, setLeadForm] = useState<LeadFormSpec>(() => defaultLeadForm());
  const [serverViolations, setServerViolations] = useState<string[]>([]);
  // X-13: the category the ad is meant for (adapts the controls only; an Owner/Admin declares it on the ad, D-12).
  const [intendedCategory, setIntendedCategory] = useState<string>('');

  const brief = { product, description, objective, language, angle, tone: d.brief.tone, visualStyle: d.brief.visual_style, destination };
  const iso = (local: string) => (local ? new Date(local).toISOString() : null);
  const targetingInput: TargetingInput = {
    states, districts, villageCodes, ageMin, ageMax, gender, dailyBudget, scheduleDays, placements,
    facebookPositions: placements === 'manual' && facebookPositions.length ? facebookPositions : null,
    instagramPositions: placements === 'manual' && instagramPositions.length ? instagramPositions : null,
    startTime: iso(startTime),
    endTime: iso(endTime),
    budgetType,
    lifetimeBudget: budgetType === 'lifetime' ? lifetimeBudget : null,
    budgetLevel,
    bidStrategy,
    bidAmount: bidStrategy === 'LOWEST_COST_WITHOUT_CAP' ? null : bidAmount,
    detailedTargeting,
  };

  const copyMut = useMutation(adStudioService.copy, {
    onSuccess: (c) => {
      setCopy(c);
      setEdited(false);
      setServerViolations([]);
    },
  });
  const targetingMut = useMutation(adStudioService.targeting, { onSuccess: setPreview });

  const localViolations = useMemo(() => (copy ? checkCopy(copy, angle) : []), [copy, angle]);
  const ageError = ageMin > ageMax ? t('Minimum age must not be above maximum age.') : ageMin < 18 || ageMax > 65 ? t('Ages must be between 18 and 65.') : undefined;
  const budgetError = budgetType === 'daily' && !(dailyBudget > 0) ? t('Enter a daily budget above 0.') : undefined;
  const deliveryError =
    startTime && endTime && new Date(endTime) <= new Date(startTime)
      ? t('The end time must be after the start time (and in the future).')
      : budgetType === 'lifetime' && !endTime
        ? t('A lifetime budget needs an end time.')
        : budgetType === 'lifetime' && !(lifetimeBudget > 0)
          ? t('Enter the lifetime budget.')
          : bidStrategy !== 'LOWEST_COST_WITHOUT_CAP' && !(bidAmount > 0)
            ? t('A bid cap or cost cap needs a bid amount.')
            : placements === 'manual' && !facebookPositions.length && !instagramPositions.length
              ? t('Manual placements need at least one position.')
              : undefined;
  const urlError = destination === 'website' && !/^(https?:\/\/)?[^\s/]+\.[^\s]+/i.test(url.trim()) ? t('Enter a website address, e.g. https://eko.in/csp') : undefined;
  const leadFormErrors = destination === 'lead_form' ? leadFormProblems(leadForm, { serverPrivacyUrl: !!options.capabilities.leadFormPrivacyUrlConfigured }) : [];

  const patchCopy = (patch: Partial<AdCopy>) => {
    if (!copy) return;
    setCopy({ ...copy, ...patch });
    setEdited(true);
    setServerViolations([]);
  };

  const toggleDistrict = (name: string) => {
    setPreview(null);
    setDistricts((cur) => (cur.includes(name) ? cur.filter((x) => x !== name) : [...cur, name]));
  };

  /** With states chosen, a picked district outside them is dropped (the list only offers districts inside them). */
  const applyStates = (next: string[]) => {
    setPreview(null);
    setStates(next);
    if (next.length) {
      const inside = new Set(districtsInStates(options.districts, next).map((x) => x.name));
      setDistricts((cur) => cur.filter((x) => inside.has(x)));
    }
  };
  const toggleState = (name: string) => {
    setStatesTouched(true);
    applyStates(states.includes(name) ? states.filter((x) => x !== name) : [...states, name]);
  };
  const clearStates = () => {
    setStatesTouched(true);
    applyStates([]);
  };
  /** A region header picks all its states, or clears them when all are picked already. */
  const toggleRegion = (names: readonly string[]) => {
    setStatesTouched(true);
    const all = names.every((n) => states.includes(n));
    applyStates(all ? states.filter((x) => !names.includes(x)) : [...states, ...names.filter((n) => !states.includes(n))]);
  };
  /** Prefill from the campaign's target regions (Basics), until the States picker is changed by hand. */
  const prefillStates = useCallback(
    (regions: readonly string[]) => {
      if (statesTouched) return;
      const next = knownStates(regions);
      setStates((cur) => (cur.length === next.length && cur.every((x, i) => x === next[i]) ? cur : next));
    },
    [statesTouched],
  );
  const visibleDistricts = useMemo(() => districtsInStates(options.districts, states), [options.districts, states]);
  const stateSplit = useMemo(() => splitStates(states, districts, options.districts), [states, districts, options.districts]);

  const toggleVillage = (v: StudioVillage) => {
    setPreview(null);
    setVillageCodes((cur) => (cur.includes(v.code) ? cur.filter((x) => x !== v.code) : [...cur, v.code]));
  };

  const copySource = copy ? (edited && copy.source !== 'ai' ? 'custom' : copy.source) : null;

  /** The POST /ads/studio/drafts body (null until the words are picked). */
  const buildInput = (extra: { platform: Platform; campaignId: string | null }): DraftCreateInput | null => {
    if (!copy) return null;
    return {
      brief,
      copy: {
        headlineLine1: copy.headlineLine1,
        headlineLine2: copy.headlineLine2,
        subheading: copy.subheading,
        primaryText: copy.primaryText,
        description: copy.description,
        bullets: copy.bullets.filter((b) => b.trim()),
        ctaText: copy.ctaText,
        headline: null,
        source: copySource ?? copy.source,
        captionIndex: copy.captionIndex,
        aiModel: copy.aiModel,
      },
      targeting: targetingInput,
      destination: { url: destination === 'website' ? url : '', number: phone.trim() || null },
      targetCpa: targetCpa > 0 ? targetCpa : null,
      platform: extra.platform,
      campaignId: extra.campaignId,
      leadForm: destination === 'lead_form' ? { ...leadForm, questions: leadForm.questions.map((q) => ({ ...q, options: q.options?.filter((o) => o.trim()) })) } : null,
      ...(adAccountId ? { adAccountId } : {}),
    };
  };

  return {
    options,
    angle,
    setAngle,
    objective,
    setObjective,
    language,
    setLanguage,
    product,
    setProduct,
    description,
    setDescription,
    captionIndex,
    setCaptionIndex,
    copy,
    copySource,
    patchCopy,
    copyMut,
    brief,
    states,
    toggleState,
    clearStates,
    toggleRegion,
    prefillStates,
    visibleDistricts,
    stateSplit,
    districts,
    toggleDistrict,
    villageCodes,
    toggleVillage,
    ageMin,
    setAgeMin,
    ageMax,
    setAgeMax,
    gender,
    setGender,
    dailyBudget,
    setDailyBudget,
    scheduleDays,
    setScheduleDays,
    placements,
    setPlacements,
    facebookPositions,
    setFacebookPositions,
    instagramPositions,
    setInstagramPositions,
    startTime,
    setStartTime,
    endTime,
    setEndTime,
    budgetType,
    setBudgetType,
    lifetimeBudget,
    setLifetimeBudget,
    budgetLevel,
    setBudgetLevel,
    bidStrategy,
    setBidStrategy,
    bidAmount,
    setBidAmount,
    detailedTargeting,
    setDetailedTargeting,
    deliveryError,
    preview,
    targetingInput,
    targetingMut,
    destination,
    setDestination,
    url,
    setUrl,
    phone,
    setPhone,
    targetCpa,
    setTargetCpa,
    adAccountId,
    setAdAccountId,
    leadForm,
    setLeadForm,
    serverViolations,
    setServerViolations,
    intendedCategory,
    setIntendedCategory,
    restricted: !!options.specialAdCategoryRules?.restricted.includes(intendedCategory),
    categoryConflicts: categoryConflicts(options.specialAdCategoryRules, intendedCategory, {
      ageMin,
      ageMax,
      gender,
      pincodeCount: villageCodes.length,
      radiiKm: (preview?.anchors ?? []).map((a) => a.radiusKm),
    }),
    /** Explicit, person-initiated: bring the targeting within the category's restrictions (never done silently). */
    applyCategoryRestrictions: () => {
      const r = options.specialAdCategoryRules;
      if (!r) return;
      setAgeMin(r.ageMin);
      setAgeMax(r.ageMax);
      setGender('all');
      setVillageCodes([]);
      setPreview(null);
    },
    violations: serverViolations.length ? serverViolations : localViolations,
    localViolations,
    ageError,
    budgetError,
    urlError,
    leadFormErrors,
    buildInput,
  };
}

export type StudioForm = ReturnType<typeof useStudioForm>;

function VillagePicker({ district, selected, onToggle }: { district: string; selected: string[]; onToggle: (v: StudioVillage) => void }) {
  const t = useT();
  const q = useQuery(`ads:studio:villages:${district}`, () => adStudioService.villages(district), { isEmpty: () => false });
  if (q.status === 'loading') return <p className="text-[0.75rem] text-text-tertiary">{t('Loading villages…')}</p>;
  const list = q.data ?? [];
  if (list.length === 0) return <p className="text-[0.75rem] text-text-tertiary">{t('{district}: no village list, the whole district is used.', { district })}</p>;
  return (
    <fieldset className="space-y-1">
      <legend className="text-[0.75rem] font-semibold text-text-secondary">{t('{district}: villages (optional)', { district })}</legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {list.map((v) => (
          <label key={v.code} className="flex items-center gap-1.5 text-body-sm text-text-primary cursor-pointer">
            <Checkbox checked={selected.includes(v.code)} onChange={() => onToggle(v)} label={v.village ?? v.code} />
            {v.village ?? v.code}
            {v.pincode && <span className="text-text-tertiary text-[0.6875rem]">{v.pincode}</span>}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Step "What is the ad for": angle, goal, language, product and the short description for AI copy. */
export function StudioBriefStep({ form }: { form: StudioForm }) {
  const t = useT();
  const { options } = form;
  return (
    <div className="space-y-4">
      <div role="radiogroup" aria-label={t('Angle')} className="grid gap-2 md:grid-cols-3">
        {options.angles.map((a) => (
          <button
            key={a.id}
            type="button"
            role="radio"
            aria-checked={form.angle === a.id}
            onClick={() => form.setAngle(a.id as StudioAngle)}
            className={cn(
              'text-left rounded-lg border p-3 transition-colors',
              form.angle === a.id ? 'border-primary-container bg-status-completed-subtle' : 'border-border-strong hover:border-slate-600',
            )}
          >
            <span className="block text-label-md font-semibold text-text-primary">{a.label}</span>
            {a.description && <span className="block text-[0.75rem] text-text-secondary mt-0.5">{a.description}</span>}
          </button>
        ))}
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label={t('Ad goal')} htmlFor="studio-objective">
          <Select id="studio-objective" value={form.objective} onChange={(e) => form.setObjective(e.target.value as StudioObjective)}>
            {options.objectives.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('Language')} htmlFor="studio-language">
          <Select id="studio-language" value={form.language} onChange={(e) => form.setLanguage(e.target.value as 'hindi' | 'english')}>
            <option value="hindi">{t('Hindi')}</option>
            <option value="english">{t('English')}</option>
          </Select>
        </Field>
        <Field label={t('Product')} htmlFor="studio-product">
          <TextInput id="studio-product" value={form.product} maxLength={200} onChange={(e) => form.setProduct(e.target.value)} />
        </Field>
      </div>
      <Field label={t('Short description (for AI copy)')} htmlFor="studio-description">
        <TextInput id="studio-description" value={form.description} maxLength={600} onChange={(e) => form.setDescription(e.target.value)} />
      </Field>
    </div>
  );
}

/** Step "The words": approved caption or AI copy, editable, checked against the locked rules. */
export function StudioCopyStep({ form }: { form: StudioForm }) {
  const t = useT();
  const { options, copy } = form;
  const caps = options.capabilities;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-2">
        <Field label={t('Approved caption')} htmlFor="studio-caption">
          <Select id="studio-caption" value={form.captionIndex} onChange={(e) => form.setCaptionIndex(Number(e.target.value))} className="max-w-xs">
            {options.lockedCaptions.map((c) => (
              <option key={c.index} value={c.index}>
                {c.index}. {c.hook}
              </option>
            ))}
          </Select>
        </Field>
        <Button icon="verified" loading={form.copyMut.isPending} onClick={() => void form.copyMut.mutate({ mode: 'locked', captionIndex: form.captionIndex, brief: form.brief })}>
          {t('Use this caption')}
        </Button>
        <Button
          variant="ai"
          icon="auto_awesome"
          disabled={!caps.aiCopy}
          title={caps.aiCopy ? undefined : t('AI copy is not set up. Approved captions only.')}
          onClick={() => void form.copyMut.mutate({ mode: 'generate', captionIndex: form.captionIndex, brief: form.brief })}
        >
          {t('Write with AI')}
        </Button>
      </div>
      {!caps.aiCopy && <p className="text-[0.75rem] text-text-tertiary">{t('AI copy is not set up on this server, so only approved captions are available.')}</p>}
      {copy && (
        <div className="space-y-3 rounded-lg border border-border-strong p-4">
          <div className="flex flex-wrap items-center gap-2">
            <CopySourceBadge source={form.copySource ?? copy.source} />
            {copy.aiModel && <span className="text-[0.75rem] text-text-tertiary">{copy.aiModel}</span>}
            {copy.guardrails.ctaReplaced && <Badge tone="amber">{t('Button text was replaced with an approved one')}</Badge>}
            {copy.guardrails.removedPhrases.length > 0 && <Badge tone="amber">{t('Removed: {phrases}', { phrases: copy.guardrails.removedPhrases.join(', ') })}</Badge>}
          </div>
          {copy.note && <Notice tone={copy.source === 'ai' ? 'ai' : 'warning'}>{copy.note}</Notice>}
          <div className="grid gap-3 md:grid-cols-2">
            <Field label={t('Headline line 1')} htmlFor="copy-h1">
              <TextInput id="copy-h1" value={copy.headlineLine1} maxLength={120} onChange={(e) => form.patchCopy({ headlineLine1: e.target.value })} />
            </Field>
            <Field label={t('Headline line 2')} htmlFor="copy-h2">
              <TextInput id="copy-h2" value={copy.headlineLine2} maxLength={120} onChange={(e) => form.patchCopy({ headlineLine2: e.target.value })} />
            </Field>
          </div>
          <Field label={t('Main text')} htmlFor="copy-primary">
            <textarea
              id="copy-primary"
              rows={3}
              className={textareaCls}
              value={copy.primaryText}
              maxLength={500}
              onChange={(e) => form.patchCopy({ primaryText: e.target.value })}
            />
          </Field>
          <div className="grid gap-3 md:grid-cols-2">
            <Field label={t('Subheading')} htmlFor="copy-sub">
              <TextInput id="copy-sub" value={copy.subheading} maxLength={200} onChange={(e) => form.patchCopy({ subheading: e.target.value })} />
            </Field>
            <Field label={t('Description')} htmlFor="copy-desc">
              <TextInput id="copy-desc" value={copy.description} maxLength={200} onChange={(e) => form.patchCopy({ description: e.target.value })} />
            </Field>
          </div>
          <Field label={t('Bullets (one per line, up to 4)')} htmlFor="copy-bullets">
            <textarea
              id="copy-bullets"
              rows={4}
              className={textareaCls}
              value={copy.bullets.join('\n')}
              onChange={(e) => form.patchCopy({ bullets: e.target.value.split('\n').slice(0, 4) })}
            />
          </Field>
          <Field label={t('Button text')} htmlFor="copy-cta">
            <Select id="copy-cta" value={copy.ctaText} onChange={(e) => form.patchCopy({ ctaText: e.target.value })}>
              {!options.ctas.some((c) => c.text === copy.ctaText) && <option value={copy.ctaText}>{copy.ctaText}</option>}
              {options.ctas.map((c) => (
                <option key={c.text} value={c.text}>
                  {c.text} ({c.metaType})
                </option>
              ))}
            </Select>
          </Field>
        </div>
      )}
      <ViolationList violations={form.violations} />
      <p className="text-[0.75rem] text-text-tertiary">{t('Not allowed anywhere: {phrases}.', { phrases: options.bannedPhrases.join(' · ') })}</p>
    </div>
  );
}

/** Guardrail problems (local check or the server's 422 `details.violations`). */
export function ViolationList({ violations }: { violations: string[] }) {
  const t = useT();
  if (violations.length === 0) return null;
  return (
    <div role="alert" className="rounded-lg border border-error/30 bg-error-container/50 px-3 py-2">
      <p className="text-body-sm font-semibold text-text-primary flex items-center gap-1.5">
        <Icon name="gpp_bad" className="text-[1.125rem] text-error" />
        {t('Fix these before building:')}
      </p>
      <ul className="list-disc pl-6 mt-1 text-body-sm text-text-secondary">
        {violations.map((v) => (
          <li key={v}>{v}</li>
        ))}
      </ul>
    </div>
  );
}

/** X-13: pick the category the ad is meant for; restricted ones lock the controls Meta does not allow. */
function SpecialCategoryPicker({ form }: { form: StudioForm }) {
  const t = useT();
  const rules = form.options.specialAdCategoryRules;
  const categories = form.options.specialAdCategories ?? [];
  if (!rules || categories.length === 0) return null;
  return (
    <div className="space-y-2">
      <Field
        label={t('Special ad category (intended)')}
        htmlFor="t-sac"
        hint={t('Adapts the targeting controls only. An Owner or Admin still declares the category on the ad; Eko’s classification (D-12) is pending.')}
      >
        <Select id="t-sac" value={form.intendedCategory} onChange={(e) => form.setIntendedCategory(e.target.value)} className="w-full sm:w-auto">
          <option value="">{t('Not decided yet')}</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </Select>
      </Field>
      {form.restricted && (
        <Notice tone="warning" title={t('Restricted category: Meta limits the targeting')}>
          <p>{t('Age is fixed to 18–65+, gender to everyone, and PIN-code (village) targeting is not allowed. Location radius must be at least 15 miles.')}</p>
          {form.categoryConflicts.length > 0 && (
            <div className="mt-2 space-y-1" role="alert">
              <p className="font-semibold">{t('Your current choices conflict with these restrictions:')}</p>
              <ul className="list-disc pl-5">
                {form.categoryConflicts.map((c) => (
                  <li key={c.rule}>{t(c.message, c.vars)}</li>
                ))}
              </ul>
              {form.categoryConflicts.some((c) => c.rule !== 'radius') && (
                <Button size="xs" icon="rule" onClick={form.applyCategoryRestrictions}>
                  {t('Apply restrictions to my choices')}
                </Button>
              )}
            </div>
          )}
        </Notice>
      )}
    </div>
  );
}

/** Step "Where and who": districts (and villages), ages, gender, daily budget and planning days. */
const POSITION_LABELS: Record<string, string> = {
  feed: msg('Feed'), story: msg('Stories'), facebook_reels: msg('Reels'), marketplace: msg('Marketplace'), video_feeds: msg('Video feeds'),
  search: msg('Search results'), right_hand_column: msg('Right column'), instream_video: msg('In-stream videos'), stream: msg('Feed'),
  reels: msg('Reels'), explore: msg('Explore'), explore_home: msg('Explore home'), profile_feed: msg('Profile feed'),
};

/** Batch 6: when the ad set runs, how its budget and bid work, and where it is shown (P1-7, P1-8, P1-9). */
function DeliverySettings({ form }: { form: StudioForm }) {
  const t = useT();
  const toggle = (list: string[], set: (v: string[]) => void, value: string) => set(list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
  const positions = (label: string, all: readonly string[], list: string[], set: (v: string[]) => void, id: string) => (
    <fieldset className="space-y-1" data-testid={id}>
      <legend className="text-body-sm font-medium">{label}</legend>
      <div className="flex flex-wrap gap-3">
        {all.map((p) => (
          <label key={p} className="flex items-center gap-1 text-body-sm">
            <input type="checkbox" checked={list.includes(p)} onChange={() => toggle(list, set, p)} />
            {t(POSITION_LABELS[p] ?? p)}
          </label>
        ))}
      </div>
    </fieldset>
  );
  return (
    <div className="space-y-3" data-testid="delivery-settings">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label={t('Start (optional)')} htmlFor="t-start">
          <TextInput id="t-start" type="datetime-local" value={form.startTime} onChange={(e) => form.setStartTime(e.target.value)} />
        </Field>
        <Field label={t('End (optional)')} htmlFor="t-end">
          <TextInput id="t-end" type="datetime-local" value={form.endTime} onChange={(e) => form.setEndTime(e.target.value)} />
        </Field>
        <Field label={t('Budget type')} htmlFor="t-budget-type">
          <Select id="t-budget-type" value={form.budgetType} onChange={(e) => form.setBudgetType(e.target.value as StudioBudgetType)}>
            <option value="daily">{t('Daily budget')}</option>
            <option value="lifetime">{t('Lifetime budget')}</option>
          </Select>
        </Field>
        {form.budgetType === 'lifetime' && (
          <Field label={t('Lifetime budget (₹)')} htmlFor="t-lifetime">
            <TextInput id="t-lifetime" type="number" min={1} value={form.lifetimeBudget} onChange={(e) => form.setLifetimeBudget(Number(e.target.value))} />
          </Field>
        )}
        <Field label={t('Budget set on')} htmlFor="t-budget-level">
          <Select id="t-budget-level" value={form.budgetLevel} onChange={(e) => form.setBudgetLevel(e.target.value as StudioBudgetLevel)}>
            <option value="ad_set">{t('Ad set')}</option>
            <option value="campaign">{t('Campaign (Advantage campaign budget)')}</option>
          </Select>
        </Field>
        <Field label={t('Bid strategy')} htmlFor="t-bid">
          <Select id="t-bid" value={form.bidStrategy} onChange={(e) => form.setBidStrategy(e.target.value as StudioBidStrategy)}>
            <option value="LOWEST_COST_WITHOUT_CAP">{t('Lowest cost (no cap)')}</option>
            <option value="LOWEST_COST_WITH_BID_CAP">{t('Bid cap')}</option>
            <option value="COST_CAP">{t('Cost per result cap')}</option>
          </Select>
        </Field>
        {form.bidStrategy !== 'LOWEST_COST_WITHOUT_CAP' && (
          <Field label={t('Bid amount (₹)')} htmlFor="t-bid-amount">
            <TextInput id="t-bid-amount" type="number" min={1} value={form.bidAmount} onChange={(e) => form.setBidAmount(Number(e.target.value))} />
          </Field>
        )}
        <Field label={t('Placements')} htmlFor="t-placements">
          <Select id="t-placements" value={form.placements} onChange={(e) => form.setPlacements(e.target.value as StudioPlacements)}>
            <option value="advantage">{t('Advantage+ placements (Meta chooses)')}</option>
            <option value="manual">{t('Manual placements')}</option>
          </Select>
        </Field>
      </div>
      {form.budgetLevel === 'campaign' && (
        <p className="text-body-sm text-text-secondary" data-testid="budget-level-note">
          {t('The budget and bid strategy are sent on the campaign and Meta shares the budget across its ad sets; a bid or cost cap stays on the ad set.')}
        </p>
      )}
      {form.budgetType === 'lifetime' && (
        <p className="text-body-sm text-text-secondary">{t('A lifetime budget is checked against the daily spending limit as an average per day over the run.')}</p>
      )}
      {form.placements === 'manual' && (
        <div className="space-y-2">
          {positions(t('Facebook positions'), FACEBOOK_POSITIONS, form.facebookPositions, form.setFacebookPositions, 'positions-facebook')}
          {positions(t('Instagram positions'), INSTAGRAM_POSITIONS, form.instagramPositions, form.setInstagramPositions, 'positions-instagram')}
        </div>
      )}
      {form.deliveryError && (
        <p role="alert" className="text-body-sm text-danger" data-testid="delivery-error">
          {form.deliveryError}
        </p>
      )}
    </div>
  );
}

/** With states chosen, the district chips are grouped under each chosen state (in picking order); otherwise one group. */
function districtGroups(form: StudioForm): { state: string | null; items: StudioForm['visibleDistricts'] }[] {
  if (form.states.length === 0) return form.visibleDistricts.length ? [{ state: null, items: form.visibleDistricts }] : [];
  return form.states
    .map((state) => ({ state, items: form.visibleDistricts.filter((d) => d.state === state) }))
    .filter((g) => g.items.length > 0);
}

/** State targeting: whole states, prefilled from the campaign's target regions; filters the district list. */
export function StatesPicker({ form }: { form: StudioForm }) {
  const t = useT();
  const [search, setSearch] = useState('');
  const { whole, narrowed } = form.stateSplit;
  const q = search.trim().toLowerCase();
  const groups = STATE_REGIONS.map((g) => ({ ...g, shown: g.states.filter((st) => !q || st.toLowerCase().includes(q)) })).filter((g) => g.shown.length > 0);
  const count = form.states.length;
  return (
    <Card className="p-4 space-y-3 bg-gradient-to-br from-slate-900 via-slate-900 to-primary-container/10" data-testid="states-picker">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary-container/20 text-primary-container shadow-inner">
            <Icon name="map" filled className="text-[1.125rem]" />
          </span>
          <h4 className="font-heading text-[0.9375rem] font-semibold text-text-primary">{t('States')}</h4>
          <span
            className={cn(
              'rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold tabular-nums transition-colors',
              count ? 'bg-primary-container text-white shadow-sm' : 'bg-slate-800 text-text-tertiary',
            )}
            data-testid="states-count"
          >
            {count ? t('Picked: {count}', { count }) : t('No state picked.')}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Icon name="search" className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-[1rem] text-text-tertiary" />
            <TextInput
              aria-label={t('Search states')}
              placeholder={t('Search states')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-8 w-44 pl-7 text-[0.8125rem]"
            />
          </div>
          {count > 0 && (
            <Button size="xs" variant="ghost" onClick={form.clearStates}>
              {t('Clear states')}
            </Button>
          )}
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 max-h-72 overflow-y-auto custom-scrollbar pr-1" role="group" aria-label={t('States')}>
        {groups.map((g) => {
          const picked = g.states.filter((st) => form.states.includes(st)).length;
          return (
            <div key={g.region} className="rounded-lg border border-slate-800 bg-slate-950/40 p-2.5">
              <div
                className="mb-1.5 flex w-full items-center gap-1.5 text-[0.6875rem] font-semibold uppercase tracking-wide text-text-tertiary"
                data-testid={`states-region-${g.region}`}
              >
                <Icon name={g.icon} className="text-[0.9375rem] text-primary-container" />
                <span>{t(g.region)}</span>
                <span className="ml-auto flex items-center gap-1.5 normal-case tracking-normal">
                  <span className="tabular-nums">{picked}/{g.states.length}</span>
                  <button
                    type="button"
                    onClick={() => form.toggleRegion(g.states)}
                    className="rounded-full border border-slate-700 px-2 py-0.5 text-[0.6875rem] text-text-secondary transition-colors hover:border-primary-container hover:text-text-primary"
                  >
                    {picked === g.states.length ? t('Clear') : t('{region}: pick all', { region: t(g.region) })}
                  </button>
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {g.shown.map((st) => {
                  const on = form.states.includes(st);
                  return (
                    <button
                      key={st}
                      type="button"
                      aria-pressed={on}
                      onClick={() => form.toggleState(st)}
                      className={cn(
                        'rounded-full border px-2.5 py-0.5 text-[0.75rem] transition-all duration-150 active:scale-95',
                        on
                          ? 'border-primary-container bg-primary-container/20 text-text-primary font-semibold shadow-sm ring-1 ring-primary-container/40'
                          : 'border-slate-700 text-text-secondary hover:-translate-y-px hover:border-slate-500 hover:text-text-primary',
                      )}
                    >
                      {on && <Icon name="check" className="text-[0.875rem] mr-0.5 align-[-2px]" />}
                      {st}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
        {groups.length === 0 && <p className="text-body-sm text-text-tertiary">{t('No state matches your search.')}</p>}
      </div>
      <div className="flex gap-2.5 rounded-lg border border-sky-500/30 bg-sky-500/10 p-3" data-testid="states-rule">
        <Icon name="lightbulb" filled className="text-[1.125rem] text-sky-400 shrink-0" />
        <div className="text-[0.8125rem] text-text-secondary">
          <p className="font-semibold text-text-primary">{t('How states and districts work')}</p>
          <p>{t('A state with no district picked is targeted as a whole. Pick districts in a state to show the ad only in those districts of that state.')}</p>
        </div>
      </div>
      {count > 0 && (
        <ul className="flex flex-wrap gap-1.5 text-[0.75rem]" data-testid="states-summary">
          {whole.length > 0 && (
            <li className="flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-1 text-emerald-300">
              <Icon name="public" className="text-[0.875rem]" />
              {t('Whole state: {names}', { names: whole.join(', ') })}
            </li>
          )}
          {Object.entries(narrowed).map(([st, ds]) => (
            <li key={st} className="flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-1 text-amber-300">
              <Icon name="pin_drop" className="text-[0.875rem]" />
              {t('{state}: only {districts}', { state: st, districts: ds.join(', ') })}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function StudioTargetingStep({ form }: { form: StudioForm }) {
  const t = useT();
  const { options, preview } = form;
  return (
    <div className="space-y-4">
      {!options.referenceDataLoaded && <Notice tone="warning">{t('Location reference data is not imported, so districts have no map points yet.')}</Notice>}
      <StatesPicker form={form} />
      <fieldset>
        <legend className="text-label-sm font-semibold text-text-primary mb-1">{t('Districts')}</legend>
        {form.states.length > 0 && (
          <p className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-primary-container/15 px-2.5 py-1 text-[0.75rem] text-text-secondary" data-testid="district-filter-note">
            <Icon name="filter_alt" className="text-[0.875rem] text-primary-container" />
            {t('Showing {shown} of {total} districts: only those in your chosen states.', { shown: form.visibleDistricts.length, total: options.districts.length })}
          </p>
        )}
        <div className="max-h-72 overflow-y-auto custom-scrollbar space-y-2.5 pr-1" data-testid="district-list">
          {districtGroups(form).map(({ state, items }) => {
            const picked = items.filter((d) => form.districts.includes(d.name)).length;
            return (
              <div key={state ?? ''} className={cn(state !== null && 'rounded-lg border border-slate-800 bg-slate-950/30 p-2.5')}>
                {state !== null && (
                  <div className="mb-1.5 flex items-center gap-2 text-[0.75rem]">
                    <Icon name="location_on" filled className="text-[0.9375rem] text-primary-container" />
                    <span className="font-semibold text-text-primary">{state}</span>
                    <span className="tabular-nums text-text-tertiary">{picked}/{items.length}</span>
                    <span
                      className={cn(
                        'ml-auto rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold',
                        picked ? 'bg-amber-500/15 text-amber-300' : 'bg-emerald-500/15 text-emerald-300',
                      )}
                    >
                      {picked ? t('Only picked districts') : t('Whole state')}
                    </span>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {items.map((dist) => {
                    const on = form.districts.includes(dist.name);
                    return (
                      <button
                        key={dist.name}
                        type="button"
                        aria-pressed={on}
                        disabled={dist.excluded}
                        title={dist.excludedReason ?? (dist.state ? dist.state : undefined)}
                        onClick={() => form.toggleDistrict(dist.name)}
                        className={cn(
                          'rounded-full border px-3 py-1 text-[0.75rem] transition-all duration-150 active:scale-95 disabled:opacity-50 disabled:cursor-not-allowed disabled:line-through',
                          on ? 'border-primary-container bg-status-completed-subtle text-text-primary font-semibold shadow-sm' : 'border-border-strong text-text-secondary hover:-translate-y-px hover:text-text-primary',
                        )}
                      >
                        {on && <Icon name="check" className="text-[0.875rem] mr-0.5 align-[-2px]" />}
                        {dist.name}
                        {dist.excluded && dist.excludedReason && <span className="ml-1 no-underline">({dist.excludedReason})</span>}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
        {form.visibleDistricts.length === 0 &&
          (form.states.length > 0 ? (
            <p className="text-body-sm text-text-tertiary">{t('No districts with map points in the chosen states yet: the whole states are used.')}</p>
          ) : (
            <p className="text-body-sm text-text-tertiary">{t('No districts available.')}</p>
          ))}
        {form.districts.length === 0 && form.states.length === 0 && (
          <p className="text-[0.75rem] text-text-tertiary mt-1">{t('None picked: the ad can show anywhere in India.')}</p>
        )}
      </fieldset>
      <SpecialCategoryPicker form={form} />
      {form.restricted ? (
        form.districts.length > 0 && <p className="text-[0.75rem] text-text-tertiary">{t('Village (PIN code) targeting is not available for this category.')}</p>
      ) : (
        form.districts.map((dist) => <VillagePicker key={dist} district={dist} selected={form.villageCodes} onToggle={form.toggleVillage} />)
      )}
      <div className="grid gap-3 grid-cols-2 md:grid-cols-5">
        <Field label={t('Min age')} htmlFor="t-agemin" error={form.ageError}>
          <TextInput id="t-agemin" type="number" min={18} max={65} value={form.ageMin} invalid={!!form.ageError} disabled={form.restricted} title={form.restricted ? t(restrictionReason) : undefined} onChange={(e) => form.setAgeMin(Number(e.target.value))} />
        </Field>
        <Field label={t('Max age')} htmlFor="t-agemax">
          <TextInput id="t-agemax" type="number" min={18} max={65} value={form.ageMax} invalid={!!form.ageError} disabled={form.restricted} title={form.restricted ? t(restrictionReason) : undefined} onChange={(e) => form.setAgeMax(Number(e.target.value))} />
        </Field>
        <Field label={t('Gender')} htmlFor="t-gender">
          <Select id="t-gender" value={form.gender} disabled={form.restricted} title={form.restricted ? t(restrictionReason) : undefined} onChange={(e) => form.setGender(e.target.value as StudioGender)}>
            <option value="all">{t('Everyone')}</option>
            <option value="male">{t('Men')}</option>
            <option value="female">{t('Women')}</option>
          </Select>
        </Field>
        <Field label={t('Daily budget (₹)')} htmlFor="t-budget" error={form.budgetError}>
          <TextInput id="t-budget" type="number" min={1} value={form.dailyBudget} invalid={!!form.budgetError} onChange={(e) => form.setDailyBudget(Number(e.target.value))} />
        </Field>
        <Field label={t('Days (planning only)')} htmlFor="t-days">
          <TextInput id="t-days" type="number" min={1} max={90} value={form.scheduleDays} onChange={(e) => form.setScheduleDays(Number(e.target.value))} />
        </Field>
      </div>
      <DeliverySettings form={form} />
      <AudiencePicker value={form.detailedTargeting} onChange={form.setDetailedTargeting} restricted={form.restricted} />
      <div className="flex flex-wrap items-center gap-2">
        <Button
          icon="map"
          loading={form.targetingMut.isPending}
          disabled={!!form.ageError || !!form.budgetError || !!form.deliveryError}
          onClick={() => void form.targetingMut.mutate(form.targetingInput)}
        >
          {t('Preview targeting')}
        </Button>
        <span className="text-[0.75rem] text-text-tertiary">{t('Placements: automatic (Meta chooses).')}</span>
      </div>
      {preview && (
        <div className="rounded-lg border border-border-strong p-4 space-y-2" data-testid="targeting-preview">
          <dl className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div>
              <dt className="text-[0.75rem] text-text-tertiary">{t('Districts')}</dt>
              <dd className="font-semibold text-text-primary">
                {preview.districts.length ? preview.districts.join(', ') : preview.states?.length ? t('Whole states') : t('All of India')}
              </dd>
            </div>
            <div>
              <dt className="text-[0.75rem] text-text-tertiary">{t('Map points (radius)')}</dt>
              <dd className="font-semibold text-text-primary tnum">{preview.anchors.length}</dd>
            </div>
            <div>
              <dt className="text-[0.75rem] text-text-tertiary">{t('PIN codes')}</dt>
              <dd className="font-semibold text-text-primary tnum">{preview.pincodes.length}</dd>
            </div>
            <div>
              <dt className="text-[0.75rem] text-text-tertiary">{t('People')}</dt>
              <dd className="font-semibold text-text-primary">
                {preview.ageMin}-{preview.ageMax} · {preview.gender === 'all' ? t('Everyone') : preview.gender === 'male' ? t('Men') : t('Women')} · {inr(preview.dailyBudget)}
                {t('/day')}
              </dd>
            </div>
          </dl>
          {(preview.states?.length ?? 0) > 0 && (
            <div className="text-body-sm text-text-secondary space-y-0.5" data-testid="preview-states">
              <p>
                <span className="text-text-tertiary">{t('States')}: </span>
                <span className="font-semibold text-text-primary">{preview.states!.join(', ')}</span>
              </p>
              {(preview.regionStates?.length ?? 0) > 0 && <p>{t('Whole state: {names}', { names: preview.regionStates!.join(', ') })}</p>}
              {Object.entries(preview.narrowedStates ?? {}).map(([st, ds]) => (
                <p key={st}>{t('{state}: only {districts}', { state: st, districts: ds.join(', ') })}</p>
              ))}
            </div>
          )}
          {preview.removed.length > 0 && <p className="text-body-sm text-status-paused">{t('Removed: {names}', { names: preview.removed.join(', ') })}</p>}
          {preview.unresolvedDistricts.length > 0 && (
            <p className="text-body-sm text-text-secondary">
              {t('No map points for: {names}. A live publish looks them up on Meta.', { names: preview.unresolvedDistricts.join(', ') })}
            </p>
          )}
          {preview.notes.map((n) => (
            <p key={n} className="text-[0.75rem] text-text-tertiary">
              {n}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

const DESTINATIONS: Array<{ value: StudioDestination; icon: string; title: string; body: string }> = [
  { value: 'website', icon: 'language', title: msg('Website'), body: msg('The ad opens a web page, e.g. the CSP sign-up page.') },
  {
    value: 'lead_form',
    icon: 'assignment',
    title: msg('Meta lead form'),
    body: msg('A short form opens inside Facebook / Instagram, prefilled from the profile. Leads qualify automatically.'),
  },
];

/** Step "Where people land": website link, or a Meta lead form (Instant Form) with the SBI / ESAF questions. */
export function StudioDestinationStep({ form }: { form: StudioForm }) {
  const t = useT();
  return (
    <div className="space-y-4">
      <div role="radiogroup" aria-label={t('Where people land')} className="grid gap-3 md:grid-cols-2">
        {DESTINATIONS.map((o) => {
          const active = form.destination === o.value;
          return (
            <button
              key={o.value}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => form.setDestination(o.value)}
              className={cn(
                'text-left rounded-xl border-2 p-4 flex gap-3 transition-colors',
                active ? 'border-primary-container bg-status-completed-subtle' : 'border-border-strong hover:border-slate-600',
              )}
            >
              <span
                className={cn(
                  'w-10 h-10 rounded-xl flex items-center justify-center shrink-0',
                  active ? 'bg-primary-container text-on-primary-container' : 'bg-surface-card-subtle text-text-secondary',
                )}
              >
                <Icon name={o.icon} className="text-[1.25rem]" />
              </span>
              <span>
                <span className="block text-label-md font-semibold text-text-primary">{t(o.title)}</span>
                <span className="block text-[0.75rem] text-text-secondary mt-0.5">{t(o.body)}</span>
              </span>
            </button>
          );
        })}
      </div>
      {form.destination === 'website' ? (
        <div className="grid gap-3 md:grid-cols-3">
          <Field label={t('Website link')} htmlFor="dest-url" className="md:col-span-2" error={form.urlError}>
            <TextInput id="dest-url" value={form.url} maxLength={500} invalid={!!form.urlError} onChange={(e) => form.setUrl(e.target.value)} />
          </Field>
          <Field label={t('Call / WhatsApp number (optional)')} htmlFor="dest-phone">
            <TextInput id="dest-phone" value={form.phone} maxLength={30} onChange={(e) => form.setPhone(e.target.value.replace(/[^0-9+()\- ]/g, ''))} />
          </Field>
        </div>
      ) : (
        <LeadFormEditor
          value={form.leadForm}
          onChange={form.setLeadForm}
          problems={form.leadFormErrors}
          serverPrivacyUrl={!!form.options.capabilities.leadFormPrivacyUrlConfigured}
        />
      )}
      <Field label={t('Target cost per lead (₹)')} htmlFor="dest-cpa" hint={t('Used for the advice after the ad runs.')} className="max-w-xs">
        <TextInput id="dest-cpa" type="number" min={1} value={form.targetCpa} onChange={(e) => form.setTargetCpa(Number(e.target.value))} />
      </Field>
      {(form.options.adAccounts?.length ?? 0) > 1 && (
        <Field label={t('Ad account')} htmlFor="dest-ad-account" className="max-w-xs"
          hint={t('The ad is published to this account only. A Meta Pixel is used with the default account only.')}>
          <Select id="dest-ad-account" value={form.adAccountId} onChange={(e) => form.setAdAccountId(e.target.value)}>
            {form.options.adAccounts!.map((a) => (
              <option key={a.id} value={a.isDefault ? '' : a.id}>
                {a.name} · {a.environment === 'production' ? t('Production') : a.environment === 'sandbox' ? t('Sandbox') : t('Unlabelled')}
                {a.isDefault ? ` · ${t('Default')}` : ''}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </div>
  );
}
