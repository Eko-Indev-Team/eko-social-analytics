import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';

// FE-FLAKE-1: findBy*/waitFor gave up after Testing Library's default 1 s. Under the full parallel suite a lazy
// locale dictionary or a mocked request chain can take longer, so a correct screen failed only under load. The
// assertions are unchanged; they may now wait up to 10 s (well inside the 30 s test timeout).
configure({ asyncUtilTimeout: 10_000 });

// Recharts' ResponsiveContainer needs ResizeObserver; jsdom does not ship one.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;

if (!window.matchMedia) {
  window.matchMedia = (query: string) =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList;
}

window.scrollTo = () => {};
Element.prototype.scrollTo = () => {};
