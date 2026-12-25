import { firstNameOf, readableName } from '@/lib/personName';

describe('person names', () => {
  it('turns an email username into a name', () => {
    expect(readableName('asha.verma.intern')).toBe('Asha Verma Intern');
    expect(readableName('ravi_kumar-singh')).toBe('Ravi Kumar Singh');
    expect(readableName('neha')).toBe('Neha');
    expect(readableName('asha.verma@example.com')).toBe('Asha Verma');
  });

  it('leaves real names alone', () => {
    expect(readableName('Asha Verma')).toBe('Asha Verma');
    expect(readableName('  Asha   Verma ')).toBe('Asha Verma');
    expect(readableName('Asha')).toBe('Asha');
    expect(readableName('McKenzie')).toBe('McKenzie');
    expect(readableName('Anne-Marie')).toBe('Anne-Marie');
  });

  it('gives the first name for greetings', () => {
    expect(firstNameOf('asha.verma.intern')).toBe('Asha');
    expect(firstNameOf('Asha Verma')).toBe('Asha');
    expect(firstNameOf('')).toBe('');
    expect(firstNameOf(undefined)).toBe('');
  });
});
