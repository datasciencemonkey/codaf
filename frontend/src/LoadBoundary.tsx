import { Component, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  /** Tests pass a spy; the app reloads the page. */
  reload?: () => void;
}

/**
 * Every URL waits on the Floor's chunk (S9, #249). When that fetch fails (a network blip, a proxy
 * or sign-in redirect), the page says so and offers a reload instead of staying blank. A reload,
 * because a failed dynamic import stays failed for the life of the page.
 */
export class LoadBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const reload = this.props.reload ?? (() => window.location.reload());
    return (
      <main className="codaf-load-error">
        <p role="alert">PartyFact didn&apos;t load. Check your connection, then reload.</p>
        <button type="button" onClick={reload}>
          Reload
        </button>
      </main>
    );
  }
}
