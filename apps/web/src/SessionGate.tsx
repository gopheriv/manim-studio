import { Suspense, useEffect, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { lazyPanel } from './lazyPanel';
import { readAccountLink, type AccountLink } from './accountLinks';
import { api, setBrowserSession, type BrowserSession } from './api';
import { queryKeys, useStudioQuerySession } from './workspace/queries';

const App = lazyPanel(() => import('./App'));
const AccountDialog = lazyPanel(() => import('./components/account/AccountDialog').then((module) => ({ default: module.AccountDialog })));

const sessionChangeKey = 'manim-studio.session-change';

function notifyOtherTabs() {
  try {
    localStorage.setItem(sessionChangeKey, crypto.randomUUID());
  } catch {
    /* Browser storage is optional. */
  }
}

function forgetAccountLink() {
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
}

const studioFallback = (
  <main className="loading-screen" aria-live="polite">
    Preparing Manim Studio workspace…
  </main>
);

export default function SessionGate() {
  const queryClient = useQueryClient();
  const sessionQuery = useStudioQuerySession();
  const session = sessionQuery.data ?? null;
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<AccountLink | null>(() => readAccountLink(window.location.hash));
  const [mode, setMode] = useState<'sign-in' | 'sign-up'>('sign-in');
  const [accountOpen, setAccountOpen] = useState(false);

  function acceptSession(next: BrowserSession) {
    setBrowserSession(next);
    queryClient.setQueryData(queryKeys.session, next);
  }

  useEffect(() => {
    function sessionChanged(event: StorageEvent) {
      if (event.key === sessionChangeKey) window.location.reload();
    }
    window.addEventListener('storage', sessionChanged);
    return () => {
      window.removeEventListener('storage', sessionChanged);
    };
  }, []);

  async function submitCredentials(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setError('');
    setBusy(true);
    try {
      const username = String(data.get('username'));
      const password = String(data.get('password'));
      acceptSession(mode === 'sign-up' ? await api.signup(username, password) : await api.login(username, password));
      notifyOtherTabs();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not sign in.');
      // Keep the username and ask only for the password again.
      const password = form.elements.namedItem('password');
      if (password instanceof HTMLInputElement) {
        password.value = '';
        password.focus();
      }
    } finally {
      setBusy(false);
    }
  }

  async function setPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!link) return;
    const data = new FormData(event.currentTarget);
    const password = String(data.get('password'));
    if (password !== String(data.get('repeatPassword'))) {
      setError('The passwords do not match.');
      return;
    }
    setError('');
    setBusy(true);
    try {
      const next = await api.redeemLink(link.token, password);
      forgetAccountLink();
      setLink(null);
      acceptSession(next);
      notifyOtherTabs();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not set the password.');
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setError('');
    setBusy(true);
    try {
      await api.logout();
      notifyOtherTabs();
      window.location.reload();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not sign out.');
      setBusy(false);
    }
  }

  if (sessionQuery.isError) {
    return (
      <main className="session-page" aria-live="polite">
        Could not connect to Manim Studio. Reload the page to try again.
      </main>
    );
  }
  if (!session) {
    return <main className="session-page" aria-live="polite">{error || 'Connecting to Manim Studio…'}</main>;
  }
  if (!session.hosted) {
    return (
      <Suspense fallback={studioFallback}>
        <App />
      </Suspense>
    );
  }
  if (link) {
    const invited = link.purpose === 'invite';
    return (
      <main className="session-page">
        <form className="session-form" onSubmit={(event) => void setPassword(event)}>
          <h1>{invited ? 'Welcome to Manim Studio' : 'Choose a new password'}</h1>
          <p className="session-note">
            {invited
              ? 'Set a password to finish creating your account. This link works once.'
              : 'Setting a new password signs you out in every other browser. This link works once.'}
          </p>
          <label>
            New password
            <input name="password" type="password" autoComplete="new-password" minLength={12} maxLength={256} required />
          </label>
          <label>
            Repeat password
            <input name="repeatPassword" type="password" autoComplete="new-password" minLength={12} maxLength={256} required />
          </label>
          {error && <p role="alert">{error}</p>}
          <button className="button" disabled={busy} type="submit">
            {busy ? 'Saving…' : invited ? 'Create my account' : 'Set new password'}
          </button>
          <button
            className="text-button"
            type="button"
            disabled={busy}
            onClick={() => {
              forgetAccountLink();
              setLink(null);
              setError('');
            }}
          >
            Go to sign in
          </button>
        </form>
      </main>
    );
  }
  if (session.account) {
    const account = session.account;
    return (
      <>
        <Suspense fallback={studioFallback}>
          <App
            sessionControl={(
              <>
                <button
                  className="button button-quiet compact"
                  type="button"
                  title="Password, sessions, data export and account deletion"
                  disabled={busy}
                  onClick={() => setAccountOpen(true)}
                >
                  Account
                </button>
                <button
                  className="button button-outline compact"
                  type="button"
                  title={account.username}
                  disabled={busy}
                  onClick={() => void logout()}
                >
                  Sign out
                </button>
                {error && <span role="alert">{error}</span>}
              </>
            )}
          />
        </Suspense>
        {accountOpen && (
          <Suspense fallback={null}>
            <AccountDialog
              username={account.username}
              onClose={() => setAccountOpen(false)}
              onSignedOut={() => {
                notifyOtherTabs();
                window.location.reload();
              }}
            />
          </Suspense>
        )}
      </>
    );
  }

  const signingUp = mode === 'sign-up';
  return (
    <main className="session-page">
      <form className="session-form" onSubmit={(event) => void submitCredentials(event)}>
        <h1>{signingUp ? 'Create a Manim Studio account' : 'Sign in to Manim Studio'}</h1>
        <label>
          Username
          <input name="username" autoComplete="username" maxLength={80} required />
        </label>
        <label>
          Password
          <input
            name="password"
            type="password"
            autoComplete={signingUp ? 'new-password' : 'current-password'}
            minLength={signingUp ? 12 : undefined}
            maxLength={256}
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="button" disabled={busy} type="submit">
          {busy ? (signingUp ? 'Creating…' : 'Signing in…') : signingUp ? 'Create account' : 'Sign in'}
        </button>
        {session.signupEnabled && (
          <button
            className="text-button"
            type="button"
            disabled={busy}
            onClick={() => {
              setMode(signingUp ? 'sign-in' : 'sign-up');
              setError('');
            }}
          >
            {signingUp ? 'I already have an account' : 'Create an account'}
          </button>
        )}
        {!signingUp && <p className="session-note">Forgot your password? Ask the person who invited you for a reset link.</p>}
      </form>
    </main>
  );
}
