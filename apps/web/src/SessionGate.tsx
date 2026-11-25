import { useEffect, useState, type FormEvent } from 'react';
import { api, setBrowserSession, type BrowserSession } from './api';
import App from './App';

const sessionChangeKey = 'manim-studio.session-change';

function notifyOtherTabs() {
  try { localStorage.setItem(sessionChangeKey, crypto.randomUUID()); } catch { /* Browser storage is optional. */ }
}

export default function SessionGate() {
  const [session, setSession] = useState<BrowserSession | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  function acceptSession(next: BrowserSession) {
    setBrowserSession(next);
    setSession(next);
  }

  useEffect(() => {
    let active = true;
    void api.session().then((next) => { if (active) acceptSession(next); }, () => {
      if (active) setError('Could not connect to Manim Studio. Reload the page to try again.');
    });
    function sessionChanged(event: StorageEvent) {
      if (event.key === sessionChangeKey) window.location.reload();
    }
    window.addEventListener('storage', sessionChanged);
    return () => { active = false; window.removeEventListener('storage', sessionChanged); };
  }, []);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setError('');
    setBusy(true);
    try {
      acceptSession(await api.login(String(data.get('username')), String(data.get('password'))));
      notifyOtherTabs();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not sign in.');
    } finally {
      form.reset();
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

  if (!session) return <main className="session-page" aria-live="polite">{error || 'Connecting to Manim Studio…'}</main>;
  if (!session.hosted) return <App />;
  if (session.account) return <App sessionControl={
    <><button className="button button-outline compact" type="button" title={session.account.username}
      disabled={busy} onClick={() => void logout()}>Sign out</button>{error && <span role="alert">{error}</span>}</>
  } />;
  return <main className="session-page">
    <form className="session-form" onSubmit={(event) => void login(event)}>
      <h1>Sign in to Manim Studio</h1>
      <label>Username<input name="username" autoComplete="username" maxLength={80} required /></label>
      <label>Password<input name="password" type="password" autoComplete="current-password" maxLength={256} required /></label>
      {error && <p role="alert">{error}</p>}
      <button className="button" disabled={busy} type="submit">{busy ? 'Signing in…' : 'Sign in'}</button>
    </form>
  </main>;
}
