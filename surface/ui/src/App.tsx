import React from 'react';
import { createBrowserRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Shell, TEAM_ROUTES } from './shell';

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1 } } });

const router = createBrowserRouter([
  {
    path: '/',
    element: <Shell />,
    children: [
      {
        index: true,
        // The Team overview is the landing experience.
        lazy: async () => ({ Component: (await import('./pages/team/overview')).Page }),
      },
      // The rest of the Team surface.
      ...TEAM_ROUTES.map((path) => ({
        path,
        lazy: async () => ({ Component: (await import(`./pages/team/${path}.tsx`)).Page }),
      })),
      // Projects: the registry index and one page per project id. Both are
      // second-level routes, so the sticky Team/Projects strip stays visible.
      {
        path: 'projects',
        lazy: async () => ({ Component: (await import('./pages/projects/index')).Page }),
      },
      {
        path: 'projects/:id',
        lazy: async () => ({ Component: (await import('./pages/projects/detail')).Page }),
      },
      {
        path: 'projects/:id/work/:taskId',
        lazy: async () => ({ Component: (await import('./pages/work/item')).Page }),
      },
      {
        path: 'projects/:id/decisions',
        lazy: async () => ({ Component: (await import('./pages/projects/decisions')).Page }),
      },
      {
        path: 'work',
        lazy: async () => ({ Component: (await import('./pages/work/index')).Page }),
      },
    ],
  },
]);

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
