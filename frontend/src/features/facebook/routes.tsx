import { lazy, type ReactNode } from 'react';

const FacebookPage = lazy(() => import('@/pages/facebook/FacebookPage'));
const FacebookPostsPage = lazy(() => import('@/pages/facebook/FacebookPostsPage'));

/**
 * Facebook Page screens, for the integrator to add inside the authenticated app shell in `app/routes.tsx`
 * (the shell already wraps lazy pages in Suspense).
 */
export const facebookRoutes: { path: string; element: ReactNode }[] = [
  { path: '/facebook', element: <FacebookPage /> },
  { path: '/facebook/posts', element: <FacebookPostsPage /> },
];
