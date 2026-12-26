import { useEffect, useId, useRef, useState } from 'react';
import { checkReferences, reopenDrawingSet, saveBlob, saveDrawingSet } from '../lib/api';
import './SheetMatches.css';
import ReferenceGeometry from './ReferenceGeometry';
import './ReferenceCheck.css';

function Decisions({ items, onChange }) {
  return items.map(([recorded, target], index) => <div key={index} className="xref-pair">
    <label>Recorded path
      <input required value={recorded} onChange={e => onChange(items.map((pair, i) =>
        index === i ? [e.target.value, target] : pair))} />
    </label>
    <label>Path in ZIP
      <input required value={target} onChange={e => onChange(items.map((pair, i) =>
        index === i ? [recorded, e.target.value] : pair))} />
    </label>
    <button type="button" className="btn btn--ghost btn--sm"
      onClick={() => onChange(items.filter((_, i) => i !== index))}>Remove</button>
  </div>);
}

function Links({ report, file, onMap, onUnload }) {
  const [gapsOnly, setGapsOnly] = useState(Boolean(report.unresolved));
  const incomplete = report.coverage === 'incomplete';
  const sources = new Map(report.drawings.map(source => [source.path, source]));
  return <section>
    <div className={'xref-summary' + (incomplete ? ' xref-summary--incomplete' : '')} role="status">
      <h3>{incomplete ? 'Incomplete reference coverage' : 'Reference coverage complete'}</h3>
      <p>{report.resolved} resolved · {report.unresolved} unresolved · {report.excluded_overlays} nested overlays excluded</p>
      {incomplete && <p>Quantities are incomplete on {Object.keys(report.quantity_gaps).join(', ')}.</p>}
    </div>
    <div className="xref-actions">
      {file && <button className="btn btn--primary btn--sm"
        onClick={() => saveBlob(file, 'drawing-references.json')}>Download reference report</button>}
      {incomplete && <button className="btn btn--ghost btn--sm"
        onClick={() => setGapsOnly(!gapsOnly)}>{gapsOnly ? 'Show all placements' : 'Show unresolved only'}</button>}
    </div>
    <p>The report includes original reference paths. Check them before sharing.</p>
    {!report.references.length && <p>No external inserts found.</p>}
    <ol className="xref-edges">{report.references.map((edge, index) => {
      const gap = !['resolved', 'nested_overlay'].includes(edge.status);
      if (gapsOnly && !gap) return null;
      const target = sources.get(edge.target);
      return <li key={index}>
        <strong>{edge.block}</strong> · {edge.status.replaceAll('_', ' ')}
        <div>{edge.cycle.length ? edge.cycle.join(' → ') :
          [edge.parent, edge.target || edge.recorded_path || '(no path)'].join(' → ')}</div>
        <details>
          <summary>{edge.host_layout} · {edge.kind} · handle {edge.source.handle}</summary>
          <p>Recorded path <code>{edge.recorded_path || '(empty)'}</code></p>
          <p>Insert path {edge.instance.map(c => c.handle + '[' + c.row + ',' + c.column + ']').join(' → ')}</p>
          <p>Scale {edge.scale.join(', ')} · rotation {edge.rotation_deg}°</p>
          {target && <p>{target.units} · base {target.base_point.join(', ')}<br />SHA-256 <code>{target.sha256}</code></p>}
          {onUnload && edge.status === 'resolved' && <button className="btn btn--secondary btn--sm"
            onClick={() => onUnload(edge.parent, edge.block)}>Mark block unloaded</button>}
          {onMap && gap && edge.recorded_path && <button className="btn btn--secondary btn--sm"
            onClick={() => onMap(edge.recorded_path)}>Map recorded path</button>}
        </details>
      </li>;
    })}</ol>
  </section>;
}

function Results({ result, ...actions }) {
  const { report, file } = result;
  if (report.kind !== 'xref_geometry') return <Links report={report} file={file} {...actions} />;
  return <>
    <ReferenceGeometry report={report} file={file} />
    <h3>Original links</h3>
    <Links report={report.original.links} {...actions} />
    {report.revision && <>
      <h3>Revision links</h3>
      <Links report={report.revision.links} {...actions} />
    </>}
  </>;
}

function Inventory({ report }) {
  return <>
    <h4>Files in this set ({report.drawings.length})</h4>
    {report.drawings.map(d => <details key={d.path}>
      <summary>{d.path}{d.path === report.host ? ' · host' : ''}</summary>
      <code>SHA-256 {d.sha256}</code>
    </details>)}
    {report.references.some(r => r.remapped) &&
      <p>Original file paths are preserved. Open this ZIP in IntentCAD to apply saved mappings. Other viewers may need manual relinking.</p>}
  </>;
}

function SavedDialog({ doc, close }) {
  const dialog = useRef(null);
  const [original, setOriginal] = useState(false);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  useEffect(() => {
    let cancelled = false;
    setResult(null);
    setBusy(true);
    setError('');
    const timer = setTimeout(() => {
      reopenDrawingSet(doc.doc_id, original).then(value => {
        if (!cancelled) setResult(value);
      }).catch(err => {
        if (!cancelled) setError(err.message);
      }).finally(() => {
        if (!cancelled) setBusy(false);
      });
    }, 0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [doc.doc_id, original, retry]);
  async function download() {
    setBusy(true);
    setError('');
    try {
      const file = await reopenDrawingSet(doc.doc_id, original, result.file);
      saveBlob(file, doc.filename.replace(/\.dxf$/i, '') + '-set.zip');
    } catch (err) {
      setError(err.message);
      setResult(null);
    } finally {
      setBusy(false);
    }
  }
  return <dialog ref={dialog} className="sheet-review" aria-label="Saved drawing set"
    onCancel={e => { e.preventDefault(); close(); }}>
    <header><h2>{doc.filename}</h2>
      <button type="button" className="btn btn--ghost" disabled={busy} onClick={close}>Close</button>
    </header>
    <p>Only saved changes are included. Select the document card to edit the host alone.</p>
    <div className="xref-actions">
      <button className="btn btn--secondary" disabled={busy} aria-pressed={!original}
        onClick={() => setOriginal(false)}>Latest saved</button>
      <button className="btn btn--secondary" disabled={busy} aria-pressed={original}
        onClick={() => setOriginal(true)}>Original set</button>
      <button className="btn btn--ghost" disabled={busy} onClick={() => setRetry(retry + 1)}>Refresh</button>
    </div>
    {busy && <p role="status">Verifying drawing set…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <>
      <h3>{result.revision === 'working' ? 'Saved host revision' : 'Original host'}</h3>
      <Inventory report={result.report} />
      <div className="xref-actions">
        <button className="btn btn--primary" disabled={busy || result.report.coverage !== 'complete'}
          onClick={download}>Download verified ZIP</button>
      </div>
      <Links report={result.report} />
    </>}
  </dialog>;
}

export function SavedSet({ doc }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn btn--secondary btn--sm btn--full"
      onClick={() => setOpen(true)} aria-label={'Review set for ' + doc.filename}>
      Review set · {doc.metadata.drawing_count} drawings
    </button>
    {open && <SavedDialog doc={doc} close={() => setOpen(false)} />}
  </>;
}

function CheckDialog({ onClose, onSetSaved }) {
  const dialog = useRef(null);
  const title = useId();
  const [saved, setSaved] = useState(null);
  const [geometry, setGeometry] = useState(false);
  const [revision, setRevision] = useState(null);
  const [archive, setArchive] = useState(null);
  const [host, setHost] = useState('');
  const [remaps, setRemaps] = useState([]);
  const [unloaded, setUnloaded] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  async function save() {
    setBusy(true);
    setError('');
    try {
      const doc = await saveDrawingSet(archive, host, remaps, result.file);
      setSaved(doc);
      await onSetSaved?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  function reset() {
    setSaved(null);
    setResult(null);
    setError('');
  }
  function updateMaps(items) {
    reset();
    setRemaps(items);
  }
  function changeSet() {
    updateMaps([]);
    setUnloaded([]);
  }
  function addMap(recorded = '') {
    updateMaps([...remaps, [recorded, '']]);
    requestAnimationFrame(() => {
      const fields = dialog.current?.querySelectorAll('.xref-pair input');
      fields?.[fields.length - (recorded ? 1 : 2)]?.focus();
    });
  }
  async function check(event) {
    event.preventDefault();
    reset();
    setBusy(true);
    try {
      setResult(await checkReferences(archive, host, remaps, unloaded, geometry, revision));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return <dialog ref={dialog} className="sheet-review" aria-labelledby={title}
    onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
    <header><h2 id={title}>Check DXF references</h2>
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={onClose}>Close</button>
    </header>
    <p>Keep the original folders in one ZIP. Review links or inspect and compare placed paths. The original files and your library stay unchanged.</p>
    <form onSubmit={check}>
      <fieldset disabled={busy}>
        <legend>Drawing set</legend>
        <div className="sheet-review__columns">
          <label>Drawing ZIP (up to 100 MiB)
            <input type="file" required accept=".zip,application/zip" onChange={event => {
              changeSet();
              setArchive(event.target.files[0] || null);
            }} />
          </label>
          <label>Host path in ZIP
            <input placeholder="Optional for verified ZIPs" maxLength={1024} value={host}
              onChange={e => { changeSet(); setHost(e.target.value); }} />
          </label>
        </div>
        <label className="xref-mode">
          <input type="checkbox" checked={geometry} onChange={event => {
            reset();
            setGeometry(event.target.checked);
            setRevision(null);
          }} />
          View and measure paths
        </label>
        {geometry && <>
          <label>Revision ZIP (optional)
            <input type="file" accept=".zip,application/zip" onChange={event => {
              reset();
              setRevision(event.target.files[0] || null);
            }} />
          </label>
          <p>Use the same host path and drawing units. Remaps and unloads apply to both sets.</p>
        </>}
        {remaps.length > 0 && <p>Each mapping applies to all occurrences of the recorded path in this set.</p>}
        {unloaded.map(([parent, block], index) => <p key={index}>
          Unloaded · {parent} · {block}{' '}
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => {
            reset();
            setUnloaded(unloaded.filter((_, i) => i !== index));
          }}>Include block</button>
        </p>)}
        <Decisions items={remaps} onChange={updateMaps} />
        <div className="xref-actions">
          <button className="btn btn--primary" disabled={!archive}>{revision ? 'Compare paths' : geometry ? 'Measure paths' : 'Check references'}</button>
          <button type="button" className="btn btn--ghost btn--sm" disabled={remaps.length >= 256}
            onClick={() => addMap()}>Add path mapping</button>
        </div>
      </fieldset>
    </form>
    {busy && <p role="status">Checking DXF links…</p>}
    {error && <p role="alert">{error}</p>}
    {result && !geometry && result.report.coverage === 'complete' && <>
      <Inventory report={result.report} />
      <p>Save the host and its required drawings as one library document. Other files stay out of the ZIP.</p>
      {saved ? <p role="status">Saved {saved.filename}. Choose Review set in Documents to reopen or download.</p> :
        <button className="btn btn--primary" disabled={busy} onClick={save}>Save drawing set</button>}
    </>}
    {result && !busy && <Results result={result} onMap={addMap} onUnload={(parent, block) => {
      reset();
      setUnloaded([...unloaded, [parent, block]]);
    }} />}
  </dialog>;
}

export default function ReferenceCheck({ onSetSaved }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Check DXF references</button>
    {open && <CheckDialog onSetSaved={onSetSaved} onClose={() => setOpen(false)} />}
  </>;
}
