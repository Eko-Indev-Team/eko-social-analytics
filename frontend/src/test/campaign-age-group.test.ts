import { describe, expect, it } from 'vitest';
import { withFirstValidationDetail } from '@/lib/api/client';
import { AGE_GROUP_OPTIONS, ageGroupLabel } from '@/features/campaigns/campaignUtils';

describe('campaign age group', () => {
  it('saves a value the server accepts (at most 20 characters)', () => {
    for (const o of AGE_GROUP_OPTIONS) expect(o.value.length).toBeLessThanOrEqual(20);
  });
  it('shows the explained label for a saved value, and an unknown value as it is', () => {
    expect(ageGroupLabel('25–34')).toBe('25–34 (Highest operator conversion)');
    expect(ageGroupLabel('45+')).toBe('45+');
  });
});

describe('validation error message', () => {
  it('names the field and the reason', () => {
    const details = [{ location: ['body', 'primaryAgeGroup'], message: 'String should have at most 20 characters', type: 'string_too_long' }];
    expect(withFirstValidationDetail('Request validation failed', details)).toBe(
      'Request validation failed: primaryAgeGroup: String should have at most 20 characters',
    );
  });
  it('keeps the message when there are no details', () => {
    expect(withFirstValidationDetail('Request validation failed', undefined)).toBe('Request validation failed');
  });
});

describe('new campaign form default', () => {
  it('starts with a short age group the server accepts', async () => {
    const { emptyCampaignForm } = await import('@/features/campaigns/campaignUtils');
    const v = emptyCampaignForm().primaryAgeGroup;
    expect(v).toBe('25–34');
    expect(v.length).toBeLessThanOrEqual(20);
  });
});
