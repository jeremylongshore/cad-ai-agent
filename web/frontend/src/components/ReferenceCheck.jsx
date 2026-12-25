import { useEffect, useId, useRef, useState } from 'react';
import { checkReferences, saveBlob } from '../lib/api';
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
          {edge.status === 'resolved' && <button className="btn btn--secondary btn--sm"
            onClick={() => onUnload(edge.parent, edge.block)}>Mark block unloaded</button>}
          {gap && edge.recorded_path && <button className="btn btn--secondary btn--sm"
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

function CheckDialog({ onClose }) {
  const dialog = useRef(null);
  const title = useId();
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
  function reset() {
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
            <input placeholder="plans/site.dxf" required maxLength={1024} value={host}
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
          <button className="btn btn--primary" disabled={!archive || !host.trim()}>{revision ? 'Compare paths' : geometry ? 'Measure paths' : 'Check references'}</button>
          <button type="button" className="btn btn--ghost btn--sm" disabled={remaps.length >= 256}
            onClick={() => addMap()}>Add path mapping</button>
        </div>
      </fieldset>
    </form>
    {busy && <p role="status">Checking DXF links…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <Results result={result} onMap={addMap} onUnload={(parent, block) => {
      reset();
      setUnloaded([...unloaded, [parent, block]]);
    }} />}
  </dialog>;
}

export default function ReferenceCheck() {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Check DXF references</button>
    {open && <CheckDialog onClose={() => setOpen(false)} />}
  </>;
}
