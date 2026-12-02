import { Component, lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { LOCAL_WORKSPACE } from './lib/authMode';
import Workspace from './components/Workspace';
import Privacy from './components/Privacy';
import Terms from './components/Terms';
import NotFound from './components/NotFound';

const HostedWorkspace = LOCAL_WORKSPACE ? null : lazy(() => import('./components/HostedWorkspace'));
const localUser = { uid: 'dev-user', displayName: 'Local workstation' };

class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    console.error('[IntentCAD] Unhandled error:', error, info.componentStack);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{
          display: 'flex', flexDirection: 'column', alignItems: 'center',
          justifyContent: 'center', height: '100vh', gap: '16px',
          fontFamily: 'system-ui, sans-serif', color: '#ccc', background: '#1a1a2e',
        }}>
          <h1 style={{ fontSize: '1.5rem', margin: 0 }}>Something went wrong</h1>
          <p style={{ color: '#888', maxWidth: 400, textAlign: 'center' }}>
            An unexpected error occurred. Please reload the page to continue.
          </p>
          <button
            onClick={() => window.location.reload()}
            style={{
              padding: '8px 24px', border: '1px solid #444', borderRadius: '6px',
              background: 'transparent', color: '#ccc', cursor: 'pointer',
            }}
          >
            Reload
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function App() {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        <Routes>
          <Route
            path="/"
            element={LOCAL_WORKSPACE ? <Workspace user={localUser} /> : (
              <Suspense fallback={<div role="status">Loading workspace…</div>}>
                <HostedWorkspace />
              </Suspense>
            )}
          />
          <Route path="/app" element={<Navigate to="/" replace />} />
          <Route path="/login" element={<Navigate to="/" replace />} />
          <Route path="/privacy" element={<Privacy />} />
          <Route path="/terms" element={<Terms />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </BrowserRouter>
    </ErrorBoundary>
  );
}
