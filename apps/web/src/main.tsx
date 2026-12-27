import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ErrorBoundary } from './components/ErrorBoundary';
import SessionGate from './SessionGate';
import './styles.css';

const queryClient = new QueryClient({
  // The studio usually runs on this computer, so requests must not wait for an internet connection.
  defaultOptions: { queries: { staleTime: 30_000, retry: 1, networkMode: 'always' }, mutations: { networkMode: 'always' } },
});

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <SessionGate />
      </QueryClientProvider>
    </ErrorBoundary>
  </React.StrictMode>,
);
