import { useRef, useState, type FormEvent } from 'react';
import { ArrowDownToLine, KeyRound, LogOut, Trash2, X } from 'lucide-react';
import { api } from '../../api';
import { useModalFocus } from '../../modalFocus';

type Notice = { kind: 'success' | 'error'; text: string } | null;

const reason = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback;

/** Account settings for a signed-in hosted user: password, sessions, data export and deletion. */
export function AccountDialog({ username, onClose, onSignedOut }: { username: string; onClose: () => void; onSignedOut: () => void }) {
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState<'password' | 'sessions' | 'delete' | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const dialogRef = useRef<HTMLElement>(null);
  useModalFocus(true, dialogRef, onClose, busy === null);

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const next = String(data.get('newPassword'));
    if (next !== String(data.get('repeatPassword'))) {
      setNotice({ kind: 'error', text: 'The new passwords do not match.' });
      return;
    }
    setBusy('password');
    setNotice(null);
    try {
      await api.changePassword(String(data.get('currentPassword')), next);
      form.reset();
      setNotice({ kind: 'success', text: 'Password changed. Other browsers signed in to this account were signed out.' });
    } catch (error) {
      setNotice({ kind: 'error', text: reason(error, 'Could not change the password.') });
    } finally {
      setBusy(null);
    }
  }

  async function signOutEverywhere() {
    if (!window.confirm('Sign out of Manim Studio in every browser, including this one?')) return;
    setBusy('sessions');
    try {
      await api.logoutEverywhere();
      onSignedOut();
    } catch (error) {
      setNotice({ kind: 'error', text: reason(error, 'Could not sign out everywhere.') });
      setBusy(null);
    }
  }

  async function deleteAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy('delete');
    setNotice(null);
    try {
      await api.deleteAccount(String(data.get('password')), String(data.get('confirmUsername')));
      onSignedOut();
    } catch (error) {
      setNotice({ kind: 'error', text: reason(error, 'Could not delete the account.') });
      setBusy(null);
    }
  }

  return <div className="dialog-backdrop account-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <section ref={dialogRef} className="saved-graph-dialog account-dialog" role="dialog" aria-modal="true" aria-labelledby="account-dialog-title">
      <div className="account-dialog-heading">
        <div><div className="dialog-eyebrow">ACCOUNT</div><h2 id="account-dialog-title">{username}</h2></div>
        <button className="icon-button" type="button" aria-label="Close account settings" onClick={onClose} disabled={busy !== null}><X size={14} /></button>
      </div>
      {notice && <p className={`account-notice account-notice-${notice.kind}`} role={notice.kind === 'error' ? 'alert' : 'status'}>{notice.text}</p>}

      <form className="account-section" onSubmit={(event) => void changePassword(event)} aria-labelledby="account-password-heading">
        <h3 id="account-password-heading"><KeyRound size={13} /> Change password</h3>
        <label className="dialog-field"><span>Current password</span><input name="currentPassword" type="password" autoComplete="current-password" required maxLength={256} data-autofocus /></label>
        <label className="dialog-field"><span>New password <small>12 or more characters</small></span><input name="newPassword" type="password" autoComplete="new-password" required minLength={12} maxLength={256} /></label>
        <label className="dialog-field"><span>Repeat new password</span><input name="repeatPassword" type="password" autoComplete="new-password" required minLength={12} maxLength={256} /></label>
        <div className="dialog-actions"><button className="button button-save compact" type="submit" disabled={busy !== null}>{busy === 'password' ? 'Changing' : 'Change password'}</button></div>
      </form>

      <div className="account-section">
        <h3><ArrowDownToLine size={13} /> Your data</h3>
        <p>Download every project, scene, revision, uploaded file, render and MP4 stored for this account as one ZIP file.</p>
        <div className="dialog-actions"><a className="button button-outline compact" href={api.accountExportUrl} download>Download my data</a></div>
      </div>

      <div className="account-section">
        <h3><LogOut size={13} /> Sessions</h3>
        <p>Sign out in every browser, for example after using a shared computer.</p>
        <div className="dialog-actions"><button className="button button-outline compact" type="button" onClick={() => void signOutEverywhere()} disabled={busy !== null}>{busy === 'sessions' ? 'Signing out' : 'Sign out everywhere'}</button></div>
      </div>

      <div className="account-section account-danger">
        <h3><Trash2 size={13} /> Delete account</h3>
        <p>Permanently deletes this account and all of its projects, uploads, renders, MP4s, templates and AI runs. Download your data first if you want to keep it. This cannot be undone.</p>
        {!confirmDelete
          ? <div className="dialog-actions"><button className="button button-outline compact danger-text" type="button" onClick={() => setConfirmDelete(true)} disabled={busy !== null}>Delete account…</button></div>
          : <form onSubmit={(event) => void deleteAccount(event)}>
              <label className="dialog-field"><span>Type your username to confirm</span><input name="confirmUsername" autoComplete="off" required maxLength={80} placeholder={username} autoFocus /></label>
              <label className="dialog-field"><span>Password</span><input name="password" type="password" autoComplete="current-password" required maxLength={256} /></label>
              <div className="dialog-actions">
                <button className="button button-quiet compact" type="button" onClick={() => setConfirmDelete(false)} disabled={busy !== null}>Keep account</button>
                <button className="button button-outline compact danger-text" type="submit" disabled={busy !== null}>{busy === 'delete' ? 'Deleting' : 'Delete permanently'}</button>
              </div>
            </form>}
      </div>
    </section>
  </div>;
}
