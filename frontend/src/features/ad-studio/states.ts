import { msg } from '@/i18n/I18nContext';
import type { StudioDistrict } from '@/types/adStudio';

/**
 * State targeting (Ad Studio "Where and who"): the 28 states and 8 union territories of India, by official name. The
 * same list is in backend/app/services/ads/studio/targeting.py (INDIAN_STATES), which refuses any other name.
 */
export const INDIAN_STATES: readonly string[] = [
  'Andhra Pradesh', 'Arunachal Pradesh', 'Assam', 'Bihar', 'Chhattisgarh', 'Goa', 'Gujarat', 'Haryana', 'Himachal Pradesh',
  'Jharkhand', 'Karnataka', 'Kerala', 'Madhya Pradesh', 'Maharashtra', 'Manipur', 'Meghalaya', 'Mizoram', 'Nagaland', 'Odisha',
  'Punjab', 'Rajasthan', 'Sikkim', 'Tamil Nadu', 'Telangana', 'Tripura', 'Uttar Pradesh', 'Uttarakhand', 'West Bengal',
  'Andaman and Nicobar Islands', 'Chandigarh', 'Dadra and Nagar Haveli and Daman and Diu', 'Delhi', 'Jammu and Kashmir', 'Ladakh',
  'Lakshadweep', 'Puducherry',
];

/** The picker's groups (each state / UT once; a test checks this covers INDIAN_STATES exactly). */
export const STATE_REGIONS: readonly { region: string; icon: string; states: readonly string[] }[] = [
  { region: msg('North'), icon: 'landscape', states: ['Chandigarh', 'Delhi', 'Haryana', 'Himachal Pradesh', 'Jammu and Kashmir', 'Ladakh', 'Punjab', 'Rajasthan', 'Uttar Pradesh', 'Uttarakhand'] },
  { region: msg('West'), icon: 'sailing', states: ['Dadra and Nagar Haveli and Daman and Diu', 'Goa', 'Gujarat', 'Maharashtra'] },
  { region: msg('Central'), icon: 'forest', states: ['Chhattisgarh', 'Madhya Pradesh'] },
  { region: msg('East'), icon: 'wb_twilight', states: ['Bihar', 'Jharkhand', 'Odisha', 'West Bengal'] },
  { region: msg('North-East'), icon: 'filter_hdr', states: ['Arunachal Pradesh', 'Assam', 'Manipur', 'Meghalaya', 'Mizoram', 'Nagaland', 'Sikkim', 'Tripura'] },
  { region: msg('South'), icon: 'beach_access', states: ['Andaman and Nicobar Islands', 'Andhra Pradesh', 'Karnataka', 'Kerala', 'Lakshadweep', 'Puducherry', 'Tamil Nadu', 'Telangana'] },
];

/** The campaign's target regions that are Indian states / UTs (official spelling), in order, without repeats. */
export function knownStates(regions: readonly string[]): string[] {
  const byKey = new Map(INDIAN_STATES.map((s) => [s.toLowerCase(), s]));
  const out: string[] = [];
  for (const r of regions) {
    const s = byKey.get(r.trim().replace(/\s*&\s*/g, ' and ').toLowerCase());
    if (s && !out.includes(s)) out.push(s);
  }
  return out;
}

/** With states chosen, only districts inside them are offered; with none, every district. */
export function districtsInStates<T extends Pick<StudioDistrict, 'state'>>(districts: readonly T[], states: readonly string[]): T[] {
  if (states.length === 0) return [...districts];
  return districts.filter((d) => !!d.state && states.includes(d.state));
}

/**
 * How states and districts combine (Meta ORs location entries, so a state plus a district inside it would reach the
 * whole state): a chosen state with picked districts is narrowed to them; a chosen state with none is targeted whole.
 */
export function splitStates(states: readonly string[], pickedDistricts: readonly string[], districts: readonly Pick<StudioDistrict, 'name' | 'state'>[]) {
  const stateOf = new Map(districts.map((d) => [d.name, d.state]));
  const narrowed: Record<string, string[]> = {};
  for (const name of pickedDistricts) {
    const s = stateOf.get(name);
    if (s && states.includes(s)) (narrowed[s] ??= []).push(name);
  }
  return { whole: states.filter((s) => !narrowed[s]), narrowed };
}
