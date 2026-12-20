import { Component, StrictMode, useEffect, useState, type ErrorInfo, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import App from './App';
import { RasdLogoSvg } from './components/RasdLogoSvg';
import { CadViewerPage } from './features/cad/CadViewerPage';
import { bridge, isTauri } from './lib/bridge';
import type { CadWindowContext } from './lib/types';

// `?cad=<path>` or `#cad=<path>` asks for the standalone CAD viewer window.
// In a plain browser the page shows the honest desktop-only state; in Tauri
// the Rust window context (`cad_window_context`) is primary, with URL query/hash
// as a safe fallback.
function extractUrlCadPath(): string | null {
  if (typeof window === 'undefined') return null;
  const fromQuery = new URLSearchParams(window.location.search).get('cad')?.trim();
  if (fromQuery) return fromQuery;
  const rawHash = window.location.hash.replace(/^#/, '');
  if (rawHash.startsWith('cad=')) {
    try {
      const decoded = decodeURIComponent(rawHash.slice(4)).trim();
      if (decoded) return decoded;
    } catch {
      const plain = rawHash.slice(4).trim();
      if (plain) return plain;
    }
  } else if (rawHash.includes('cad=')) {
    const fromHash = new URLSearchParams(rawHash.replace(/^\?/, '')).get('cad')?.trim();
    if (fromHash) return fromHash;
  }
  return null;
}

interface ErrorBoundaryState {
  error: Error | null;
}

class RootErrorBoundary extends Component<{ children: ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('[rasd] unhandled render error:', error, info.componentStack);
  }

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div
        className="h-screen w-screen flex items-center justify-center p-6"
        style={{ backgroundColor: '#0B0F14', color: '#EEF1F8' }}
      >
        <div
          className="max-w-lg w-full rounded-md border p-6 flex flex-col gap-4"
          style={{ backgroundColor: '#131A24', borderColor: '#334155' }}
        >
          <div className="flex items-center gap-3">
            <RasdLogoSvg className="w-16 h-5 shrink-0" />
            <span className="font-mono text-sm" style={{ color: '#F87171' }}>
              RENDER_ERROR
            </span>
          </div>
          <p className="font-mono text-xs break-words" style={{ color: '#CBD5E1' }} dir="ltr">
            {error.message || String(error)}
          </p>
          <div className="flex items-center gap-2 justify-end">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="px-3 py-1.5 rounded text-xs font-mono cursor-pointer"
              style={{ backgroundColor: '#10B981', color: '#052E16' }}
            >
              Reload
            </button>
            <button
              type="button"
              onClick={() => void bridge.window.close().catch(() => window.close())}
              className="px-3 py-1.5 rounded text-xs font-mono border cursor-pointer"
              style={{ borderColor: '#475569', color: '#EEF1F8' }}
            >
              Close
            </button>
          </div>
        </div>
      </div>
    );
  }
}

function Root() {
  const browserOnly = !isTauri();
  const [context, setContext] = useState<CadWindowContext | null | undefined>(() => {
    if (!browserOnly) return undefined;
    const path = extractUrlCadPath();
    return path ? { label: 'browser', path, sha1: null } : null;
  });

  useEffect(() => {
    if (browserOnly) return;
    let active = true;

    const resolveContext = async () => {
      try {
        const ctx = await bridge.cad.windowContext();
        if (!active) return;
        if (ctx) {
          setContext(ctx);
          return;
        }
        const urlPath = extractUrlCadPath();
        setContext(urlPath ? { label: 'cad', path: urlPath, sha1: null } : null);
      } catch {
        // Retry once after a short delay in case the Tauri IPC bridge was still warming up.
        await new Promise((r) => window.setTimeout(r, 120));
        if (!active) return;
        try {
          const ctx = await bridge.cad.windowContext();
          if (!active) return;
          if (ctx) {
            setContext(ctx);
            return;
          }
        } catch {
          // fall through to URL fallback
        }
        const urlPath = extractUrlCadPath();
        if (active) setContext(urlPath ? { label: 'cad', path: urlPath, sha1: null } : null);
      }
    };

    void resolveContext();
    return () => {
      active = false;
    };
  }, [browserOnly]);

  if (context === undefined) {
    return (
      <div
        className="h-screen w-screen flex items-center justify-center bg-surface"
        style={{ backgroundColor: 'rgb(var(--color-surface, 11 15 20))' }}
      >
        <div className="flex flex-col items-center gap-3" role="status" aria-label="Rasd">
          <RasdLogoSvg className="w-20 h-6" />
          <span
            className="w-5 h-5 rounded-full border-2 border-secondary border-t-transparent animate-spin"
            aria-hidden="true"
          />
        </div>
      </div>
    );
  }

  if (context) {
    return (
      <RootErrorBoundary>
        <CadViewerPage context={context} />
      </RootErrorBoundary>
    );
  }
  return <App />;
}

const container = document.getElementById('root');
if (!container) {
  throw new Error('RASD root element #root was not found');
}

createRoot(container).render(
  <StrictMode>
    <RootErrorBoundary>
      <Root />
    </RootErrorBoundary>
  </StrictMode>,
);
