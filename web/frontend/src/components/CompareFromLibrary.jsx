import { useState, useEffect, useCallback } from 'react';
import { compareLibraryDocuments, measureLibraryPair, fetchProfiles, saveBlob } from '../lib/api';

import QuantitySchedule from './QuantitySchedule';

/**
 * CompareFromLibrary — modal to pick two library documents and kick off a comparison.
 *
 * Usage:
 *   <CompareFromLibrary
 *     documents={documents}
 *     onCompare={compareDocuments}   // (masterDocId, revisionDocId, profile) => Promise
 *     onClose={() => setOpen(false)}
 *   />
 */

const physicalUnits = ['mm', 'cm', 'm', 'in', 'ft', 'yd'];

function SourceUnitInput({ label, value, onChange }) {
  return <div className="input-group">
    <label>{label} source unit
      <select className="input-group__field" value={value?.unit || ''}
        onChange={e => onChange(e.target.value ? { unit: e.target.value, basis: '' } : null)}>
        <option value="">Use DXF header</option>
        {physicalUnits.map(unit => <option key={unit}>{unit}</option>)}
      </select>
    </label>
    {value && <label>{label} unit evidence
      <input className="input-group__field" maxLength={500} value={value.basis}
        onChange={e => onChange({ ...value, basis: e.target.value })} />
    </label>}
  </div>;
}

export default function CompareFromLibrary({ documents, onCompare, onClose }) {
  const [masterDocId, setMasterDocId] = useState(null);
  const [revisionDocId, setRevisionDocId] = useState(null);
  const [profiles, setProfiles] = useState([]);
  const [selectedProfile, setSelectedProfile] = useState('');
  const [comparing, setComparing] = useState(false);
  const [error, setError] = useState(null);

  const [mode, setMode] = useState('geometry');
  const [unit, setUnit] = useState('ft');
  const [beforeConfirmation, setBeforeConfirmation] = useState(null);
  const [afterConfirmation, setAfterConfirmation] = useState(null);
  const [review, setReview] = useState(null);
  const [dirty, setDirty] = useState(false);
  const canLeave = useCallback(() => !dirty || window.confirm('Discard recorded decisions that have not been downloaded?'), [dirty]);
  const closeDialog = useCallback(() => {
    if (!(review && comparing) && canLeave()) onClose();
  }, [review, comparing, canLeave, onClose]);

  useEffect(() => {
    if (!dirty) return;
    const warn = e => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);
  const [report, setReport] = useState(null);

  // Fetch available comparison profiles
  useEffect(() => {
    fetchProfiles()
      .then((data) => setProfiles(Object.keys(data)))
      .catch(() => { /* profiles optional */ });
  }, []);

  // Close on Escape
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') closeDialog(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [closeDialog]);

  const handleCompare = useCallback(async () => {
    if (!masterDocId || !revisionDocId) return;
    if (masterDocId === revisionDocId) {
      setError('Master and Revision must be different documents.');
      return;
    }
    setError(null);
    setComparing(true);
    try {
      if (mode === 'quantities') {
        setReview(await measureLibraryPair(masterDocId, revisionDocId, unit, '', {
          before_confirmation: beforeConfirmation, after_confirmation: afterConfirmation,
        }));
        return;
      }
      const { data } = await onCompare(masterDocId, revisionDocId, selectedProfile || null);
      setReport({ ...data, changelog: JSON.parse(data.changelog) });
    } catch (err) {
      setError(err.message);
    } finally {
      setComparing(false);
    }
  }, [masterDocId, revisionDocId, selectedProfile, mode, unit, beforeConfirmation, afterConfirmation, onCompare]);

  const canCompare = masterDocId && revisionDocId && masterDocId !== revisionDocId &&
    (mode !== 'quantities' || [beforeConfirmation, afterConfirmation].every(value => !value || value.basis.trim()));

  return (
    /* Backdrop */
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Compare documents from library"
      onClick={(e) => { if (e.target === e.currentTarget) closeDialog(); }}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'var(--surface-overlay)',
        backdropFilter: 'blur(4px)',
        zIndex: 'var(--z-modal)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 'var(--space-4)',
      }}
    >
      {/* Modal panel */}
      <div style={{
        background: 'var(--surface-card)',
        border: '1px solid var(--border-default)',
        borderRadius: 'var(--radius-lg)',
        padding: 'var(--space-5)',
        width: '100%',
        maxWidth: review ? 960 : 480,
        boxShadow: 'var(--shadow-xl)',
        display: 'flex',
        flexDirection: 'column',
        gap: 'var(--space-4)',
        maxHeight: '90vh',
        overflow: 'auto',
      }}>
        {/* Header */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <h2 style={{
            margin: 0,
            fontSize: 'var(--text-base)',
            fontWeight: 700,
            fontFamily: 'var(--font-display)',
            color: 'var(--text-primary)',
          }}>
            Compare from Library
          </h2>
          <button
            className="btn btn--ghost btn--sm"
            onClick={closeDialog}
            aria-label="Close compare dialog"
            style={{ cursor: 'pointer' }}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>

        {review ? (
          <QuantitySchedule serialized={review} onReview={setReview}
            requestReview={(operation, evidence) => measureLibraryPair(masterDocId, revisionDocId, unit, operation, evidence)}
            dirty={dirty} setDirty={setDirty} busy={comparing} setBusy={setComparing} canLeave={canLeave}
            onBack={() => { if (canLeave()) { setReview(null); setDirty(false); } }} />
        ) : report ? (
          <LibraryComparisonResult report={report} onBack={() => setReport(null)} />
        ) : (
          <fieldset disabled={comparing} style={{ display: 'grid', gap: 'var(--space-4)', border: 0, margin: 0, padding: 0, minWidth: 0 }}>
            {/* Instructions */}
            <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
              Choose two original library drawings. Saved edits to either drawing are excluded.
            </p>

            {/* Document selector: Master */}
            <DocumentSelector
              label="Master (baseline)"
              accent="var(--accent-primary)"
              documents={documents}
              selectedId={masterDocId}
              disabledId={revisionDocId}
              onSelect={id => { setMasterDocId(id); setBeforeConfirmation(null); }}
            />

            {/* Document selector: Revision */}
            <DocumentSelector
              label="Revision"
              accent="var(--accent-success)"
              documents={documents}
              selectedId={revisionDocId}
              disabledId={masterDocId}
              onSelect={id => { setRevisionDocId(id); setAfterConfirmation(null); }}
            />

            <label className="input-group">Comparison type
              <select className="input-group__field" value={mode}
                onChange={e => { setMode(e.target.value); setError(null); }}>
                <option value="geometry">Geometry changes</option>
                <option value="quantities">Quantity schedule</option>
              </select>
            </label>
            {mode === 'quantities' && (
              <label className="input-group">Measurement unit
                <select className="input-group__field" value={unit} onChange={e => setUnit(e.target.value)}>
                  {physicalUnits.map(value => <option key={value}>{value}</option>)}
                </select>
              </label>
            )}
            {mode === 'quantities' && <details>
              <summary>Confirm source units</summary>
              <p>For a DXF with missing or zero drawing units, record the physical dimension or drawing note that establishes its unit.</p>
              <SourceUnitInput label="Baseline" value={beforeConfirmation} onChange={setBeforeConfirmation} />
              <SourceUnitInput label="Revision" value={afterConfirmation} onChange={setAfterConfirmation} />
            </details>}
            {mode === 'geometry' && profiles.length > 0 && (
              <div className="input-group">
                <label className="input-group__label" htmlFor="compare-profile">
                  Comparison profile (optional)
                </label>
                <select
                  id="compare-profile"
                  className="input-group__field"
                  value={selectedProfile}
                  onChange={(e) => setSelectedProfile(e.target.value)}
                  style={{ background: 'var(--bg-primary)', color: 'var(--text-primary)', cursor: 'pointer' }}
                >
                  <option value="">Default</option>
                  {profiles.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {/* Error */}
            {error && (
              <p role="alert" style={{
                margin: 0,
                fontSize: 'var(--text-sm)',
                color: 'var(--accent-danger)',
                background: 'var(--accent-danger-light)',
                padding: 'var(--space-2) var(--space-3)',
                borderRadius: 'var(--radius-md)',
                borderLeft: '3px solid var(--accent-danger)',
              }}>
                {error}
              </p>
            )}

            {/* Actions */}
            <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
              <button
                className="btn btn--ghost btn--sm"
                onClick={closeDialog}
                disabled={comparing}
                style={{ cursor: 'pointer' }}
              >
                Cancel
              </button>
              <button
                className="btn btn--primary btn--sm"
                onClick={handleCompare}
                disabled={!canCompare || comparing}
                style={{ cursor: canCompare && !comparing ? 'pointer' : 'not-allowed' }}
              >
                {comparing ? (
                  <><span className="spinner" style={{ width: 12, height: 12 }} aria-hidden="true" /> Comparing...</>
                ) : mode === 'quantities' ? 'Measure quantities' : 'Compare'}
              </button>
            </div>
          </fieldset>
        )}
      </div>
    </div>
  );
}

function LibraryComparisonResult({ report, onBack }) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState('');
  const [page, setPage] = useState(0);
  const { master, revision } = report.sources;
  const entries = report.changelog.entries;
  const pageSize = 25;
  const start = page * pageSize;

  async function downloadOverlay() {
    setDownloading(true);
    setError('');
    try {
      const overlay = await compareLibraryDocuments(master.doc_id, revision.doc_id, report.profile, 'overlay');
      saveBlob(overlay, 'comparison-overlay.dxf');
    } catch (err) {
      setError(err.message);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <>
      <div>
        <h3>{report.total_changes} {report.total_changes === 1 ? 'change' : 'changes'}</h3>
        <p style={{ overflowWrap: 'anywhere' }}>{master.filename} → {revision.filename}</p>
        <p>Original drawings · {report.profile || 'Default'} profile</p>
        <p>{Object.entries(report.summary).map(([category, count]) => `${count} ${category}`).join(' · ')}</p>
      </div>
      {report.warnings?.map((warning, index) => <p key={index}>{warning}</p>)}
      {entries.length > 0 && (
        <ol start={start + 1}>
          {entries.slice(start, start + pageSize).map((entry, index) => (
            <li key={start + index}>
              {entry.description}
              <div className="text-muted">Master handle {entry.master_handle || '—'} · Revision handle {entry.revision_handle || '—'}</div>
            </li>
          ))}
        </ol>
      )}
      {entries.length > pageSize && (
        <nav aria-label="Change list pages">
          <button className="btn btn--ghost btn--sm" disabled={!page} onClick={() => setPage(page - 1)}>Previous</button>
          <span> {start + 1}–{Math.min(start + pageSize, entries.length)} of {entries.length} </span>
          <button className="btn btn--ghost btn--sm" disabled={start + pageSize >= entries.length} onClick={() => setPage(page + 1)}>Next</button>
        </nav>
      )}
      {error && <p role="alert">{error}</p>}
      <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
        <button className="btn btn--primary btn--sm" onClick={() => saveBlob(
          new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }), 'comparison-report.json',
        )}>Download report</button>
        {report.render_available && (
          <button className="btn btn--ghost btn--sm" disabled={downloading} onClick={downloadOverlay}>
            {downloading ? 'Preparing overlay…' : 'Download DXF overlay'}
          </button>
        )}
        <button className="btn btn--ghost btn--sm" disabled={downloading} onClick={onBack}>Compare another pair</button>
      </div>
    </>
  );
}

/** Inner sub-component: scrollable list for picking one document */
function DocumentSelector({ label, accent, documents, selectedId, disabledId, onSelect }) {
  return (
    <div role="group" aria-label={label}>
      <div style={{
        display: 'flex',
        alignItems: 'center',
        gap: 'var(--space-2)',
        marginBottom: 'var(--space-2)',
      }}>
        <span style={{
          width: 8,
          height: 8,
          borderRadius: '50%',
          background: accent,
          flexShrink: 0,
        }} aria-hidden="true" />
        <span style={{
          fontSize: 'var(--text-sm)',
          fontWeight: 600,
          color: 'var(--text-primary)',
        }}>
          {label}
        </span>
        {selectedId && (
          <span style={{
            marginLeft: 'auto',
            fontSize: 'var(--text-xs)',
            color: accent,
          }}>
            selected
          </span>
        )}
      </div>
      <div style={{
        maxHeight: 180,
        overflowY: 'auto',
        border: '1px solid var(--border-default)',
        borderRadius: 'var(--radius-md)',
        display: 'flex',
        flexDirection: 'column',
        gap: 1,
        background: 'var(--bg-secondary)',
      }}>
        {documents.map((doc) => {
          const isSelected = selectedId === doc.doc_id;
          const isDisabled = disabledId === doc.doc_id;
          return (
            <button
              key={doc.doc_id}
              onClick={() => !isDisabled && onSelect(isSelected ? null : doc.doc_id)}
              disabled={isDisabled}
              aria-pressed={isSelected}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                padding: 'var(--space-2) var(--space-3)',
                background: isSelected ? 'var(--accent-primary-light)' : 'var(--bg-primary)',
                borderLeft: isSelected ? `3px solid ${accent}` : '3px solid transparent',
                border: 'none',
                borderBottom: '1px solid var(--border-default)',
                cursor: isDisabled ? 'not-allowed' : 'pointer',
                opacity: isDisabled ? 0.45 : 1,
                textAlign: 'left',
                fontFamily: 'var(--font-body)',
                width: '100%',
                transition: 'background var(--transition-fast)',
              }}
              onMouseEnter={(e) => {
                if (!isSelected && !isDisabled) e.currentTarget.style.background = 'var(--bg-tertiary)';
              }}
              onMouseLeave={(e) => {
                if (!isSelected) e.currentTarget.style.background = 'var(--bg-primary)';
              }}
            >
              {/* Checkmark or blank */}
              <span style={{ width: 14, flexShrink: 0, color: accent }}>
                {isSelected && (
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                    strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                )}
              </span>
              <span style={{
                fontSize: 'var(--text-sm)',
                color: isSelected ? accent : 'var(--text-primary)',
                fontWeight: isSelected ? 500 : 400,
                minWidth: 0,
                overflowWrap: 'anywhere',
                textAlign: 'left',
              }}
                title={doc.filename}
              >
                {doc.filename}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
