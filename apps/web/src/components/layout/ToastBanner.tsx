import { AlertCircle, Check, X } from 'lucide-react';
import type { WorkspaceMessage } from '../../workspace/types';

export function ToastBanner({
  message,
  onDismiss,
}: {
  message: WorkspaceMessage | null;
  onDismiss: () => void;
}) {
  if (!message) return null;
  return (
    <div className={`toast toast-${message.kind}`} role={message.kind === 'error' ? 'alert' : 'status'}>
      <span>
        {message.kind === 'success' ? <Check size={15} /> : <AlertCircle size={15} />}
        {message.text}
      </span>
      <button onClick={onDismiss} aria-label="Dismiss"><X size={14} /></button>
    </div>
  );
}
