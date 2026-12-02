import { Link } from 'react-router-dom';
import Footer from './Footer';

export default function Privacy() {
  return (
    <div className="page">
      <header className="site-header">
        <div className="container site-header__inner">
          <Link to="/" className="site-header__logo">
            <div className="site-header__logo-icon" aria-hidden="true">C</div>
            CAD DXF Agent
          </Link>
        </div>
      </header>

      <main style={{ flex: 1, padding: 'var(--space-7) 0' }}>
        <div className="container container--narrow">
          <h1 style={{ marginBottom: 'var(--space-5)' }}>Privacy Policy</h1>
          <p className="text-sm text-tertiary" style={{ marginBottom: 'var(--space-5)' }}>Last updated: December 1, 2026</p>

          <div className="flex flex-col gap-5" style={{ lineHeight: 1.8, color: 'var(--text-secondary)' }}>
            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Who runs your workspace</h3>
              <p>With the local Docker workstation, your computer runs the browser app and API. For a shared workspace, the operator of the URL you use manages the deployment and its data. For a service operated by intentsolutions.io LLC, contact <a href="mailto:jeremy@intentsolutions.io">jeremy@intentsolutions.io</a>.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Temporary drawing sessions</h3>
              <p>Opening an example or uploading a DXF, DWG or PDF creates files on the API server’s disk. These can include your original, converted DXF, previews and edited copies. Sessions expire two hours after creation. The running API periodically removes expired session files. Closing the browser does not immediately erase those files.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Drawings you save in Documents</h3>
              <p>The local Docker workstation stores your library in a SQLite database in a Docker volume. Saved drawings and work progress survive restarts. In a source-based local setup the library stays in memory unless the operator sets <code>CAD_LOCAL_LIBRARY_DIR</code>. Use Documents to delete a library drawing. The operator manages backups separately.</p>
              <p>In a shared workspace, Firebase Authentication manages sign-in, Firestore holds account and access records, and Google Cloud Storage holds library drawings and saved progress. Your browser remembers the active library document so it can reopen after a refresh.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Model requests and diagnostics</h3>
              <p>The default mock planner works locally. If the operator enables a model provider, edit planning can send your prompt, conversation history and drawing details such as entity handles, labels and layers to the configured endpoint. The operator also controls server logs and any optional OpenTelemetry exporter. Ask your operator which endpoints and retention settings apply to your workspace.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>How we use your information</h3>
              <p>For services we operate, your data is used exclusively to provide the CAD editing service. We do not sell, rent or share your personal information or uploaded files with third parties for marketing purposes.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Your Rights</h3>
              <p>For a workspace someone else hosts, direct account and deletion requests to its operator. For services we operate, you may request to review, delete, or modify your account data at any time by contacting <a href="mailto:jeremy@intentsolutions.io" style={{ color: 'var(--accent-primary)' }}>jeremy@intentsolutions.io</a>. Data will be deleted within 30 days of a valid request.</p>
            </section>

            <section>
              <h3 style={{ marginBottom: 'var(--space-2)' }}>Changes to This Policy</h3>
              <p>We may update this policy and will notify you via email or through the service.</p>
            </section>
          </div>
        </div>
      </main>

      <Footer />
    </div>
  );
}
