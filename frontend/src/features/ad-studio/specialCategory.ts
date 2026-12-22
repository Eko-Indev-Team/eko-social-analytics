import { msg } from '@/i18n/I18nContext';
import type { SpecialCategoryRules } from '@/types/adStudio';

export type CategoryConflict = { rule: 'age' | 'gender' | 'postal_code' | 'radius'; message: string; vars?: Record<string, string | number> };

/** Targeting that a restricted special ad category does not allow (mirrors the server's rules, which stay authoritative). */
export function categoryConflicts(
  rules: SpecialCategoryRules | undefined,
  category: string,
  targeting: { ageMin: number; ageMax: number; gender: string; pincodeCount: number; radiiKm: number[] },
): CategoryConflict[] {
  if (!rules || !rules.restricted.includes(category)) return [];
  const out: CategoryConflict[] = [];
  if (targeting.ageMin !== rules.ageMin || targeting.ageMax !== rules.ageMax)
    out.push({ rule: 'age', message: msg('Ages must be {min}–{max}+ for this category (now {from}–{to}).'), vars: { min: rules.ageMin, max: rules.ageMax, from: targeting.ageMin, to: targeting.ageMax } });
  if (targeting.gender !== rules.gender) out.push({ rule: 'gender', message: msg('This category cannot target one gender.') });
  if (!rules.postalCodes && targeting.pincodeCount > 0)
    out.push({ rule: 'postal_code', message: msg('This category cannot target PIN codes ({count} selected through villages).'), vars: { count: targeting.pincodeCount } });
  const small = targeting.radiiKm.filter((r) => r < rules.minRadiusKm - 1e-6);
  if (small.length)
    out.push({ rule: 'radius', message: msg('{count} map point(s) use a radius under {km} km (15 miles); Meta refuses them for this category.'), vars: { count: small.length, km: rules.minRadiusKm } });
  return out;
}

export const restrictionReason = msg('Locked by the special ad category you selected (Meta restriction).');
