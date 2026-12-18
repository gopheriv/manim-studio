import { Component, type ErrorInfo, type ReactNode } from 'react';
import { setActiveDraftKey } from '../drafts';

export type ErrorBoundaryProps = {
  children: ReactNode;
  inline?: boolean;
  fallbackTitle?: string;
  onReload?: () => void;
  onResetDraftAndReload?: () => void;
};

type ErrorBoundaryState = {
  error: Error | null;
};

export function resetActiveDraftAndReload(
  clearActiveDraft: () => void = () => setActiveDraftKey(null),
  reload: () => void = () => window.location.reload(),
): void {
  clearActiveDraft();
  reload();
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  override componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    console.error('Unhandled Manim Studio UI error:', error, errorInfo);
  }

  private handleReload = (): void => {
    if (this.props.onReload) {
      this.props.onReload();
      return;
    }
    window.location.reload();
  };

  private handleResetDraftAndReload = (): void => {
    if (this.props.onResetDraftAndReload) {
      this.props.onResetDraftAndReload();
      return;
    }
    resetActiveDraftAndReload();
  };

  private handleResetPane = (): void => {
    this.setState({ error: null });
  };

  override render(): ReactNode {
    if (!this.state.error) {
      return this.props.children;
    }
    if (this.props.inline) {
      return (
        <div className="pane-error-fallback" role="alert">
          <strong>{this.props.fallbackTitle ?? 'Panel error'}</strong>
          {this.state.error.message && <p className="error-boundary-detail">{this.state.error.message}</p>}
          <div className="error-boundary-actions">
            <button type="button" className="button button-outline compact" onClick={this.handleResetPane}>
              Retry panel
            </button>
            <button type="button" className="button button-quiet compact" onClick={this.handleReload}>
              Reload page
            </button>
          </div>
        </div>
      );
    }
    return (
      <main className="session-page">
        <section className="error-boundary-card" role="alert">
          <h1>Something went wrong</h1>
          <p className="session-note">
            Manim Studio hit an unexpected interface error. Reload the page to continue, or clear the active workspace draft if a saved draft caused the crash.
          </p>
          {this.state.error.message && (
            <p className="error-boundary-detail">{this.state.error.message}</p>
          )}
          <div className="error-boundary-actions">
            <button type="button" className="button button-outline" onClick={this.handleReload}>
              Reload page
            </button>
            <button type="button" className="button button-save" onClick={this.handleResetDraftAndReload}>
              Clear active draft &amp; reload
            </button>
          </div>
        </section>
      </main>
    );
  }
}
