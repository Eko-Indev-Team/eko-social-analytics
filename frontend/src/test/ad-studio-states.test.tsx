/**
 * Ad Studio state targeting: the States picker (all 36 states / UTs, prefilled from the campaign's target regions), the
 * district list filtered to the chosen states, the combination rule shown in plain words, and what the form sends.
 * Synthetic districts only.
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useEffect } from 'react';
import { describe, expect, it } from 'vitest';
import { demoStudioOptions } from '@/data/adStudio';
import { StudioTargetingStep, useStudioForm, type StudioForm } from '@/features/ad-studio/StudioBuilder';
import { districtsInStates, INDIAN_STATES, knownStates, splitStates, STATE_REGIONS } from '@/features/ad-studio/states';
import { I18nProvider } from '@/i18n/I18nContext';
import type { StudioDistrict, StudioOptions } from '@/types/adStudio';

const district = (name: string, state: string | null): StudioDistrict => ({
  name, state, anchorCount: 2, villageCount: 0, sources: ['existing_csp'], excluded: false, excludedReason: null,
});
const DISTRICTS = [district('Alphapur', 'Haryana'), district('Betanagar', 'Haryana'), district('Gammaganj', 'Punjab'), district('Deltabad', 'Uttar Pradesh'), district('Nostate', null)];
const options: StudioOptions = { ...demoStudioOptions, districts: DISTRICTS };

describe('states helpers', () => {
  it('lists all 28 states and 8 union territories once', () => {
    expect(INDIAN_STATES).toHaveLength(36);
    expect(new Set(INDIAN_STATES).size).toBe(36);
  });

  it('groups every state and union territory into exactly one region', () => {
    const grouped = STATE_REGIONS.flatMap((g) => g.states);
    expect(grouped).toHaveLength(36);
    expect(new Set(grouped)).toEqual(new Set(INDIAN_STATES));
  });

  it('keeps only real states from the campaign regions, in official spelling', () => {
    expect(knownStates(['haryana', 'Testpur', 'Jammu & Kashmir', 'Haryana'])).toEqual(['Haryana', 'Jammu and Kashmir']);
  });

  it('filters districts to the chosen states and splits whole vs narrowed states', () => {
    expect(districtsInStates(DISTRICTS, []).map((d) => d.name)).toHaveLength(5);
    expect(districtsInStates(DISTRICTS, ['Haryana']).map((d) => d.name)).toEqual(['Alphapur', 'Betanagar']);
    expect(splitStates(['Haryana', 'Punjab'], ['Alphapur'], DISTRICTS)).toEqual({ whole: ['Punjab'], narrowed: { Haryana: ['Alphapur'] } });
  });
});

describe('States picker in "Where and who"', () => {
  function Harness({ regions, onForm }: { regions: string[]; onForm: (f: StudioForm) => void }) {
    const form = useStudioForm(options);
    const { prefillStates } = form;
    useEffect(() => prefillStates(regions), [regions, prefillStates]);
    onForm(form);
    return <StudioTargetingStep form={form} />;
  }
  const renderStep = (regions: string[]) => {
    let form: StudioForm | null = null;
    render(
      <I18nProvider initial="en">
        <Harness regions={regions} onForm={(f) => (form = f)} />
      </I18nProvider>,
    );
    return () => form!;
  };
  const stateButton = (name: string) => within(screen.getByTestId('states-picker')).getByRole('button', { name: new RegExp(`^${name}$`) });
  const districtNames = () => within(screen.getByTestId('district-list')).queryAllByRole('button').map((b) => b.textContent);

  it('is prefilled from the campaign regions, filters the districts and sends the states', async () => {
    const form = renderStep(['Haryana', 'Punjab', 'Not a state']);
    expect(within(screen.getByTestId('states-picker')).getAllByRole('button', { pressed: false }).length).toBe(34);
    expect(stateButton('Haryana')).toHaveAttribute('aria-pressed', 'true');
    expect(stateButton('Punjab')).toHaveAttribute('aria-pressed', 'true');
    expect(districtNames()).toEqual(['Alphapur', 'Betanagar', 'Gammaganj']);
    expect(screen.getByTestId('district-filter-note')).toHaveTextContent('Showing 3 of 5 districts');
    expect(screen.getByTestId('states-rule')).toHaveTextContent('A state with no district picked is targeted as a whole.');
    expect(screen.getByTestId('states-summary')).toHaveTextContent('Whole state: Haryana, Punjab');
    expect(form().targetingInput.states).toEqual(['Haryana', 'Punjab']);

    // A picked district narrows its own state only.
    fireEvent.click(screen.getByRole('button', { name: 'Alphapur' }));
    expect(screen.getByTestId('states-summary')).toHaveTextContent('Whole state: Punjab');
    expect(screen.getByTestId('states-summary')).toHaveTextContent('Haryana: only Alphapur');

    // Removing a state drops its picked districts and its districts from the list.
    fireEvent.click(stateButton('Haryana'));
    expect(districtNames()).toEqual(['Gammaganj']);
    expect(form().districts).toEqual([]);
    expect(form().targetingInput.states).toEqual(['Punjab']);
  });

  it('a hand-made choice is not overwritten by the campaign regions, and no state shows every district', async () => {
    const form = renderStep([]);
    expect(districtNames()).toHaveLength(5);
    expect(screen.getByText('None picked: the ad can show anywhere in India.')).toBeInTheDocument();
    fireEvent.click(stateButton('Uttar Pradesh'));
    expect(districtNames()).toEqual(['Deltabad']);
    act(() => form().prefillStates(['Haryana']));
    expect(form().states).toEqual(['Uttar Pradesh']);
    fireEvent.click(screen.getByRole('button', { name: 'Clear states' }));
    expect(districtNames()).toHaveLength(5);
  });

  it('searches states, picks a whole region at once and groups districts under their state', async () => {
    const form = renderStep([]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Search states' }), { target: { value: 'pun' } });
    const picker = within(screen.getByTestId('states-picker'));
    expect(picker.getAllByRole('button', { pressed: false }).map((b) => b.textContent)).toEqual(['Punjab']);
    fireEvent.change(screen.getByRole('textbox', { name: 'Search states' }), { target: { value: 'zzz' } });
    expect(screen.getByText('No state matches your search.')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: 'Search states' }), { target: { value: '' } });

    fireEvent.click(picker.getByRole('button', { name: 'North: pick all' }));
    expect(form().states).toHaveLength(10);
    expect(screen.getByTestId('states-count')).toHaveTextContent('Picked: 10');
    const list = within(screen.getByTestId('district-list'));
    expect(list.getByText('Haryana')).toBeInTheDocument();
    expect(list.getAllByText('Whole state')).toHaveLength(3); // Haryana, Punjab, Uttar Pradesh have districts
    fireEvent.click(screen.getByRole('button', { name: 'Gammaganj' }));
    expect(list.getAllByText('Only picked districts')).toHaveLength(1);
    fireEvent.click(picker.getByRole('button', { name: 'Clear' }));
    expect(form().states).toEqual([]);
    expect(form().districts).toEqual(['Gammaganj']);
  });
});
