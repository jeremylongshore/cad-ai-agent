import { useRef, useState, useEffect, useCallback } from 'react';
import { useSession } from '../hooks/useSession';
import { useDocumentLibrary } from '../hooks/useDocumentLibrary';
import { entitiesNear } from '../lib/api';
import FileUpload from './FileUpload';
import ChatPanel from './ChatPanel';
import PreviewPanel from './PreviewPanel';
import DocumentLibrary from './DocumentLibrary';
import ActiveDrawingBadge from './ActiveDrawingBadge';
import CompareFromLibrary from './CompareFromLibrary';

export default function Workspace({ user, onSignOut }) {
  const session = useSession();
  const { fileInfo, sessionId, messages, operations, selectedOps, previewUrls, dxfUrls, comparisonResult, loading, loadingStartTime, error } = session;
  const replaceInputRef = useRef(null);
  const entityClickTimerRef = useRef(null);
  const pickSequence = useRef(0);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [compareLibraryOpen, setCompareLibraryOpen] = useState(false);
  const [selectedEntities, setSelectedEntities] = useState([]);
  const [pickChoices, setPickChoices] = useState(null);
  const [textToInsert, setTextToInsert] = useState(null);

  const isAuthenticated = !!user;
  const library = useDocumentLibrary(isAuthenticated);
  const [reconnectFailed, setReconnectFailed] = useState(false);
  const reconnectAttemptsRef = useRef(0);

  // Attempt to reconnect a previously active library session on mount
  useEffect(() => {
    if (!isAuthenticated) return;
    library.tryReconnect().then((data) => {
      if (data && data.session_id) {
        const savedDocId = localStorage.getItem('intentcad_active_document_id');
        session.loadFromLibraryData(data, savedDocId);
        setReconnectFailed(false);
      }
    }).catch(() => {
      reconnectAttemptsRef.current += 1;
      if (reconnectAttemptsRef.current >= 3) {
        setReconnectFailed(true);
      }
    });
    // Intentionally omit library and session from deps — run once on auth
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAuthenticated]);

  // Clear entity selection when session changes (new file, reset, library load)
  useEffect(() => {
    setSelectedEntities([]);
    setPickChoices(null);
    return () => {
      clearTimeout(entityClickTimerRef.current);
      pickSequence.current += 1;
    };
  }, [sessionId, dxfUrls.edited]);

  // Auto-collapse sidebar when file is uploaded (compact bar already shows info)
  useEffect(() => {
    if (sessionId) setSidebarCollapsed(true);
  }, [sessionId]);

  // Load a document from the library into the active session
  const handleLibraryLoad = useCallback(async (docId) => {
    try {
      const data = await library.loadFromLibrary(docId);
      await session.loadFromLibraryData(data, docId);
    } catch (err) {
      // error is surfaced via library.libraryError
    }
  }, [library, session]);

  const selectEntity = useCallback((entity, extend) => {
    setPickChoices(null);
    if (extend && selectedEntities.some(item => item.handle === entity.handle)) {
      setSelectedEntities(selectedEntities.filter(item => item.handle !== entity.handle));
      return;
    }
    setSelectedEntities(extend ? [...selectedEntities, entity] : [entity]);
    setTextToInsert({ text: entity.label, ts: Date.now() });
  }, [selectedEntities]);

  // Entity selection via viewer click
  const handleEntityClick = useCallback(async (position, ctrlKey, radius) => {
    if (!sessionId || loading) return;

    // Debounce rapid clicks (150ms) to avoid hammering the API on quick multi-clicks
    const sequence = ++pickSequence.current;
    clearTimeout(entityClickTimerRef.current);
    entityClickTimerRef.current = setTimeout(async () => {
      try {
        const res = await entitiesNear(sessionId, position.x, position.y, radius);
        if (sequence !== pickSequence.current) return;
        const [first] = res.entities;
        if (!first) {
          setPickChoices(null);
          return;
        }
        // Points less than one screen pixel apart need a human choice.
        const tied = res.entities.filter(hit => hit.distance - first.distance <= radius / 8);
        if (tied.length > 1) {
          setPickChoices({ entities: tied, extend: ctrlKey });
        } else {
          selectEntity(first, ctrlKey);
        }
      } catch (err) {
        console.error('Entity pick failed:', err);
      }
    }, 150);
  }, [sessionId, loading, selectEntity]);

  const handleRemoveEntity = useCallback((handle) => {
    setSelectedEntities(prev => prev.filter(e => e.handle !== handle));
  }, []);

  const handleClearSelection = useCallback(() => {
    setSelectedEntities([]);
  }, []);

  return (
    <div className="page" style={{ height: '100vh', overflow: 'hidden' }}>
      <header className="site-header">
        <div className="container--wide site-header__inner" style={{ paddingInline: 'var(--space-4)' }}>
          <div className="site-header__logo">
            <div className="site-header__logo-icon" aria-hidden="true">I</div>
            <span className="hide-mobile">IntentCAD</span>
          </div>
          <div className="flex items-center gap-3">
            {sessionId && (
              <button
                className="btn btn--ghost btn--sm"
                onClick={() => {
                  if (window.confirm('Start a new file? Any unsaved work will be lost.')) {
                    session.reset();
                  }
                }}
              >
                New File
              </button>
            )}
            <span className="text-sm text-secondary hide-mobile">
              {user.email || user.displayName}
            </span>
            {onSignOut && (
              <button className="btn btn--ghost btn--sm" onClick={onSignOut}>
                Sign Out
              </button>
            )}
          </div>
        </div>
      </header>

      {reconnectFailed && (
        <div style={{ background: 'var(--accent-warning-light, #332b00)', padding: 'var(--space-2) var(--space-4)', borderBottom: '1px solid var(--accent-warning, #b38600)' }}>
          <div className="container--wide flex justify-between items-center">
            <span className="text-sm" style={{ color: 'var(--accent-warning, #b38600)' }}>
              Connection lost. Unable to reach the server.
            </span>
            <button
              className="btn btn--ghost btn--sm"
              onClick={() => { setReconnectFailed(false); reconnectAttemptsRef.current = 0; window.location.reload(); }}
            >
              Retry
            </button>
          </div>
        </div>
      )}

      {error && (
        <div style={{ background: 'var(--accent-danger-light)', padding: 'var(--space-2) var(--space-4)', borderBottom: '1px solid var(--accent-danger)' }}>
          <div className="container--wide flex justify-between items-center">
            <span className="text-sm" style={{ color: 'var(--accent-danger)' }}>{error}</span>
            <button className="btn btn--ghost btn--sm" onClick={session.clearError} aria-label="Dismiss error">
              &#10005;
            </button>
          </div>
        </div>
      )}

      {!sessionId ? (
        <div style={{ display: 'flex', flex: 1, overflow: 'hidden', height: 'calc(100vh - 57px)' }}>
          {/* Library sidebar on the empty state too */}
          <aside
            style={{
              width: 240,
              borderRight: '1px solid var(--border-default)',
              background: 'var(--bg-primary)',
              flexShrink: 0,
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
            }}
            aria-label="Document library"
          >
            <DocumentLibrary
              documents={library.documents}
              listLoaded={library.listLoaded}
              onRetryList={library.retryList}
              activeDocumentId={session.documentId}
              storageUsage={library.storageUsage}
              loading={library.libraryLoading}
              error={library.libraryError}
              onUpload={library.uploadToLibrary}
              onLoad={handleLibraryLoad}
              onDelete={library.deleteFromLibrary}
              onClearError={library.clearLibraryError}
              onCompareOpen={library.documents.length >= 2 ? () => setCompareLibraryOpen(true) : null}
            />
          </aside>

          <main className="flex items-center justify-center" style={{ flex: 1 }}>
            <div className="container container--narrow">
              <h2 style={{ textAlign: 'center', marginBottom: 'var(--space-5)' }}>
                Upload a drawing for this session
              </h2>
              <FileUpload onUpload={session.upload} loading={loading} />
              <div style={{ textAlign: 'center' }}>
                <button className="btn btn--secondary" onClick={session.openExample} disabled={loading}>
                  Open example office plan
                </button>
              </div>
              <p className="text-sm text-secondary" style={{ textAlign: 'center' }}>
                To keep a DXF in your library, use Upload under Documents.
              </p>
            </div>
          </main>
        </div>
      ) : (
        <div className={`workspace${sidebarCollapsed ? ' workspace--sidebar-collapsed' : ''}`}>
          <div className={`workspace__upload-bar${fileInfo ? ' workspace__upload-bar--compact' : ''}`}>
            {fileInfo ? (
              <div className="upload-bar-compact">
                <span className="upload-bar-compact__filename">{fileInfo.filename}</span>
                <span className="upload-bar-compact__meta">
                  {fileInfo.entity_count} entities &middot; {fileInfo.layer_count} layers
                </span>
                {/* Show badge when document came from library */}
                {session.documentId && (
                  <ActiveDrawingBadge filename={fileInfo.filename} />
                )}
                <button
                  className="btn btn--ghost btn--sm"
                  onClick={() => setSidebarCollapsed((c) => !c)}
                  title={sidebarCollapsed ? 'Show file info' : 'Hide file info'}
                  style={{ cursor: 'pointer' }}
                >
                  {sidebarCollapsed ? 'Info' : 'Hide Info'}
                </button>
                <button
                  className="btn btn--ghost btn--sm"
                  onClick={() => replaceInputRef.current?.click()}
                  style={{ cursor: 'pointer' }}
                >
                  Replace file
                </button>
                <input
                  ref={replaceInputRef}
                  type="file"
                  accept=".dxf,.dwg,.pdf"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) session.upload(file);
                    e.target.value = '';
                  }}
                  style={{ display: 'none' }}
                  aria-hidden="true"
                />
              </div>
            ) : (
              <FileUpload onUpload={session.upload} loading={loading} />
            )}
          </div>

          <aside className="workspace__sidebar" aria-label="Document library and file information">
            {/* Document library always visible in the sidebar.
                Negative margins cancel the sidebar's padding so the library
                can own its full-bleed layout (header border, scroll area, footer). */}
            <div style={{
              height: fileInfo ? '50%' : '100%',
              minHeight: 0,
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
              margin: 'calc(-1 * var(--space-4)) calc(-1 * var(--space-4)) 0',
              borderBottom: fileInfo ? '1px solid var(--border-default)' : 'none',
            }}>
              <DocumentLibrary
                documents={library.documents}
                listLoaded={library.listLoaded}
                onRetryList={library.retryList}
                activeDocumentId={session.documentId}
                storageUsage={library.storageUsage}
                loading={library.libraryLoading}
                error={library.libraryError}
                onUpload={library.uploadToLibrary}
                onLoad={handleLibraryLoad}
                onDelete={library.deleteFromLibrary}
                onClearError={library.clearLibraryError}
                onCompareOpen={library.documents.length >= 2 ? () => setCompareLibraryOpen(true) : null}
              />
            </div>

            {/* File metadata — shown below the library when a file is active */}
            {fileInfo && (
              <div className="file-info" style={{ marginTop: 'var(--space-4)', paddingTop: 'var(--space-3)' }}>
                <div className="file-info__header">
                  <span className="file-info__name">{fileInfo.filename}</span>
                </div>
                <div className="file-info__stat">
                  <span>Entities</span>
                  <span className="file-info__stat-value">{fileInfo.entity_count}</span>
                </div>
                <div className="file-info__stat">
                  <span>Layers</span>
                  <span className="file-info__stat-value">{fileInfo.layer_count}</span>
                </div>
                {fileInfo.drawing_units && (
                  <div className="file-info__stat">
                    <span>Drawing units</span>
                    <span className="file-info__stat-value">{fileInfo.drawing_units.replaceAll('_', ' ')}</span>
                  </div>
                )}
                {fileInfo.pdf_import_scope && (
                  <p>Whole-drawing takeoff requires a review of the source PDF.</p>
                )}
                {fileInfo.page_classifications && (
                  <div style={{ marginTop: 'var(--space-3)' }}>
                    <p className="text-xs text-tertiary" style={{ marginBottom: 'var(--space-1)' }}>Pages</p>
                    <ul>
                      {fileInfo.page_classifications.map((c) => (
                        <li key={c.page}>
                          <strong>Page {c.page} · {c.type.replaceAll('_', ' ')}</strong>
                          {c.confidence && <span> · {c.confidence} classification confidence</span>}
                          <div>{c.vectors} source vectors{c.imported_geometry != null && ` · ${c.imported_geometry} imported geometry entities`}</div>
                          {c.review?.map((note) => <div key={note}>{note}</div>)}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {fileInfo.layers && (
                  <div style={{ marginTop: 'var(--space-3)' }}>
                    <p className="text-xs text-tertiary" style={{ marginBottom: 'var(--space-1)' }}>Layers</p>
                    <div className="flex gap-1" style={{ flexWrap: 'wrap' }}>
                      {fileInfo.layers.map((layer) => (
                        <span key={layer} className="badge">{layer}</span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </aside>

          <section className="workspace__main" aria-label="Drawing preview">
            <PreviewPanel
              key={sessionId}
              sessionId={sessionId}
              fileInfo={fileInfo}
              isPdf={fileInfo?.filename?.toLowerCase().endsWith('.pdf')}
              previewUrls={previewUrls}
              dxfUrls={dxfUrls}
              operations={operations}
              selectedOps={selectedOps}
              onToggleOp={session.toggleOp}
              onApply={() => session.apply()}
              onDownload={session.download}
              history={session.history}
              onMoveInHistory={session.moveInHistory}
              onCompare={session.compareRevision}
              comparisonResult={comparisonResult}
              loading={loading}
              revisionOps={session.revisionOps}
              revisionFile={session.revisionFile}
              alignmentResult={session.alignmentResult}
              diffSummary={session.diffSummary}
              wizardStep={session.wizardStep}
              revisionApplyResult={session.revisionApplyResult}
              bundleReady={session.bundleReady}
              onRevisionUpload={session.handleRevisionUpload}
              onRevisionApproveOp={session.handleRevisionApproveOp}
              onRevisionBulkApprove={session.handleRevisionBulkApprove}
              onRevisionApply={session.handleRevisionApply}
              onBundleDownload={session.handleBundleDownload}
              onRealign={session.handleRealign}
              onLoadRevisionForPicking={session.loadRevisionForPicking}
              editPreview={session.editPreview}
              editApproval={session.editApproval}
              editApplyResult={session.editApplyResult}
              onPreviewPlan={session.previewPlan}
              onApprovePlan={session.approvePlan}
              onApproveAndApplyPlan={session.approveAndApplyPlan}
              onApplyPlan={session.applyPlan}
              onEntityClick={handleEntityClick}
              selectedEntities={selectedEntities}
            />
          </section>

          <aside className="workspace__chat" aria-label="Chat">
            {pickChoices && (
              <div className="preview__controls" role="group" aria-label="Choose an overlapping entity">
                <strong>Choose an overlapping entity</strong>
                {pickChoices.entities.map(entity => (
                  <button key={entity.handle} className="btn btn--secondary" disabled={loading}
                    onClick={() => selectEntity(entity, pickChoices.extend)}>
                    {entity.label} · {entity.space} · {entity.layer} · {entity.handle}
                  </button>
                ))}
                <button className="btn btn--ghost" onClick={() => setPickChoices(null)}>Cancel</button>
              </div>
            )}
            <ChatPanel
              messages={messages}
              onSend={session.sendPrompt}
              onClear={session.clearConversation}
              onRetry={session.retryLastAi}
              loading={loading}
              loadingStartTime={loadingStartTime}
              disabled={!sessionId}
              hasOperations={operations.length > 0}
              hasEdited={!!previewUrls.edited}
              selectedEntities={selectedEntities}
              onRemoveEntity={handleRemoveEntity}
              onClearSelection={handleClearSelection}
              insertText={textToInsert}
              onInsertConsumed={() => setTextToInsert(null)}
            />
          </aside>
        </div>
      )}

      {/* Compare from Library modal */}
      {compareLibraryOpen && (
        <CompareFromLibrary
          documents={library.documents}
          onCompare={library.compareDocuments}
          onClose={() => setCompareLibraryOpen(false)}
        />
      )}
    </div>
  );
}
