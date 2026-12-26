import { useEffect, useId, useRef, useState } from 'react';
import { coordinateIfc, saveBlob } from '../lib/api';
import IfcBounds, { coordinates, metric } from './IfcBounds';
import './SheetMatches.css';
import './IfcCoordination.css';

const roles = ['reference', 'moving'];
const label = side => side === 'reference' ? 'Reference' : 'Moving';
const describe = row => [row.name, row.ifc_class, row.source.global_id].filter(Boolean).join(' · ');
const actions = { follow_up: 'Follow up', accept: 'Accept exception', reopen: 'Reopen' };

function Inventory({ result, focus, onClose }) {
  const [query, setQuery] = useState(focus || '');
  const report = result.data;
  const rows = report.elements.filter(item => describe(item).toLowerCase().includes(query.toLowerCase()));
  return <section className="ifc-panel">
    <header><h3>{report.project.name || report.project.global_id} · {report.unit}</h3>
      <button className="btn btn--ghost" onClick={onClose}>Close inventory</button></header>
    <p>{report.element_count} {report.element_count === 1 ? 'element' : 'elements'} · {report.review_count} {report.review_count === 1 ? 'needs' : 'need'} review</p>
    <code>SHA-256 {report.source_sha256}</code>
    <div className="ifc-line">
      <label>Find element
        <input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="Name, class or GlobalId" />
      </label>
      <button className="btn btn--secondary" onClick={() => saveBlob(result.file, 'ifc-inventory.json')}>Download inventory</button>
    </div>
    <p>{rows.length > 100 ? 'First 100 matches. Narrow your search.' : rows.length + (rows.length === 1 ? ' match' : ' matches')}</p>
    <div className="ifc-scroll">{rows.slice(0, 100).map(item =>
      <details key={item.source.global_id} open={item.source.global_id === focus}>
        <summary>#{item.step_id} · {describe(item)}</summary>
        <p>{item.storey?.name || 'Storey unavailable'} · {item.placement
          ? 'Local origin (m) ' + coordinates(item.placement.origin_m) : 'No local placement'}</p>
        {item.review.map(reason => <p key={reason}>{reason}</p>)}
        {item.properties.map((field, index) => <div key={index}>
          {field.set_name} · {field.name} · {String(field.value ?? 'Unknown')}
        </div>)}
      </details>)}</div>
  </section>;
}

function ElementCard({ side, model, element, onInspect }) {
  return <section className="ifc-element">
    <strong>{label(side)} · {model.project.name || 'IFC4'} · {model.unit}</strong>
    <p>{model.bounded} of {model.eligible} elements with bounds</p>
    <details><summary>Source hash</summary><code>{model.source_sha256}</code></details>
    {element && <>
      <p>{element.name} · {element.ifc_class}<br /><code>{element.source.global_id}</code></p>
      {element.bounds_m && <p>Bounds (m)<br />{element.bounds_m.map(coordinates).join(' → ')}</p>}
      {element.exclusion && <p>{element.exclusion}</p>}
      <button className="btn btn--secondary btn--sm" onClick={() => onInspect(side, element.source)}>
        Locate {side} element
      </button>
    </>}
  </section>;
}

function Placement({ matrix }) {
  return <details><summary>Moving to reference · translations in metres</summary>
    <code>{matrix.map(row => row.join('  ')).join('\n')}</code>
  </details>;
}

function Preview({ frame, onCheck, onInspect }) {
  const [indices, setIndices] = useState({ reference: 0, moving: 0 });
  const [classes, setClasses] = useState({ reference: '', moving: '' });
  const [clearance, setClearance] = useState('0');
  const [contact, setContact] = useState('0.000001');
  const [touch, setTouch] = useState('flag');
  const [confirmed, setConfirmed] = useState(false);
  const selected = roles.map(side => frame[side].elements[indices[side]]);
  const partialFilter = Boolean(classes.reference) !== Boolean(classes.moving);
  return <section>
    <h3>Check placement before measuring</h3>
    <p>Compare known elements in both models. Overlapping bounds alone cannot establish a clash.</p>
    <Placement matrix={frame.moving_to_reference_m} />
    <IfcBounds sources={selected} />
    <div className="sheet-review__columns">{roles.map((side, i) => <div key={side}>
      <label>{label(side)} preview
        <select value={indices[side]} onChange={e => setIndices({ ...indices, [side]: Number(e.target.value) })}>
          {frame[side].elements.map((item, j) => <option key={j} value={j}>{describe(item)}</option>)}
        </select>
      </label>
      <ElementCard side={side} model={frame[side]} element={selected[i]} onInspect={onInspect} />
      <label>{label(side)} class
        <select value={classes[side]} onChange={e => setClasses({ ...classes, [side]: e.target.value })}>
          <option value="">All classes</option>
          {Array.from(new Set(frame[side].elements.map(row => row.ifc_class))).sort().map(name =>
            <option key={name}>{name}</option>)}
        </select>
      </label>
    </div>)}</div>
    <p>{partialFilter ? 'Select both classes or leave both unrestricted.' : 'Class pairs match in either order.'}</p>
    <div className="sheet-review__columns">
      <label>Required gap (m)<input type="number" min="0" step="any" value={clearance} onChange={e => setClearance(e.target.value)} /></label>
      <label>Contact tolerance (m)<input type="number" min="0.0000001" step="any" value={contact} onChange={e => setContact(e.target.value)} /></label>
      <label>Surface contact<select value={touch} onChange={e => setTouch(e.target.value)}>
        <option value="flag">Flag touching</option><option value="allow">Allow if gap is met</option>
      </select></label>
    </div>
    <label className="ifc-confirm"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
      I checked both models in this coordinate frame.
    </label>
    <button className="btn btn--primary" disabled={!confirmed || partialFilter || !clearance || !contact ||
      Number(clearance) < 0 || Number(contact) < 1e-7} onClick={() => onCheck({
        clearance_m: Number(clearance), contact_m: Number(contact), touch_policy: touch,
        classes: classes.reference ? [classes.reference, classes.moving] : null,
      })}>Check solids</button>
  </section>;
}

function DecisionForm({ pair, history, onDecide }) {
  const [reviewer, setReviewer] = useState('');
  const [note, setNote] = useState('');
  const [action, setAction] = useState('follow_up');
  return <section className="ifc-panel">
    <h4>Review history</h4>
    {history.length ? <ol>{history.map((entry, i) => <li key={i}>
      <strong>{actions[entry.action]} · {entry.reviewer}</strong> — {entry.note}
    </li>)}</ol> : <p>Awaiting a decision.</p>}
    <div className="sheet-review__columns">
      <label>Decision<select value={action} onChange={e => setAction(e.target.value)}>
        {Object.entries(actions).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select></label>
      <label>Reviewer<input maxLength={128} value={reviewer} onChange={e => setReviewer(e.target.value)} /></label>
    </div>
    <label>Reason or next step<textarea rows={2} maxLength={2000} value={note} onChange={e => setNote(e.target.value)} /></label>
    <button className="btn btn--secondary" disabled={!reviewer.trim() || !note.trim()} onClick={async () => {
      if (await onDecide({ pair_id: pair, reviewer, note, action })) setNote('');
    }}>Record decision</button>
  </section>;
}

function Results({ result, onInspect, onDecide, onBcf, onSave }) {
  const { report, history } = result.data;
  const [filter, setFilter] = useState('all');
  const [selection, setSelection] = useState(null);
  const { policy } = report;
  const decided = new Map(history.map(entry => [entry.pair_id, entry.action]));
  const visible = report.results.filter(item => filter === 'all' ||
    (filter === 'flagged' && item.violation) ||
    (filter === 'pending' && item.violation && [undefined, 'reopen'].includes(decided.get(item.pair_id))) ||
    filter === item.kind);
  const row = visible.find(item => item.pair_id === selection) || visible[0];
  const selected = row && roles.map(side => report[side].elements.find(e => e.source.global_id === row[side].global_id));
  const complete = report.status === 'complete';
  return <section>
    <h3 role="status">{complete ? report.violation_count + (report.violation_count === 1 ? ' violation' : ' violations') + ' in the selected scope' : 'Incomplete check · total withheld'}</h3>
    <p>{report.eligible_pairs} eligible {report.eligible_pairs === 1 ? 'pair' : 'pairs'} · {report.results.length} tested · {report.pruned_pairs ?? 'Unknown'} pruned · {report.filtered_pairs} outside scope</p>
    <p>{policy.classes?.join(' × ') || 'All classes'} · Required gap {policy.clearance_m} m · Contact {policy.contact_m} m ({policy.touch_policy})</p>
    <Placement matrix={report.moving_to_reference_m} />
    <details><summary>Alignment and source hashes</summary>
      <code>{report.alignment_id}</code>
      {roles.map(side => <p key={side}>{label(side)} · {report[side].unit} · <code>{report[side].source_sha256}</code></p>)}
    </details>
    {!complete && <section className="ifc-warning">
      {report.reasons.map(reason => <p key={reason}>{reason}</p>)}
      <div className="ifc-scroll">{report.exclusions.map(({ source, reason }) => {
        const side = source.source_sha256 === report.reference.source_sha256 ? 'reference' : 'moving';
        return <p key={side + source.global_id}>{reason} · {source.global_id}
          <button className="btn btn--ghost btn--sm" onClick={() => onInspect(side, source)}>Locate {side} element</button>
        </p>;
      })}</div>
    </section>}
    {report.results.length > 0 && <div className="sheet-review__columns">
      <label>Show pairs<select value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">All tested pairs</option><option value="flagged">Violations</option>
        <option value="pending">Awaiting decision</option>
        {[...new Set(report.results.map(item => item.kind))].map(kind => <option key={kind}>{kind}</option>)}
      </select></label>
      <label>Measured pair ({visible.length})<select value={row?.pair_id || ''} onChange={e => setSelection(e.target.value)}>
        {visible.map((item, i) => <option key={item.pair_id} value={item.pair_id}>
          {i + 1} · {item.kind} · {item.pair_id.slice(0, 10)} {actions[decided.get(item.pair_id)]}
        </option>)}
      </select></label>
    </div>}
    {row && <>
      <h3>{row.kind} {row.evidence && '· ' + metric(row.evidence.common_m3) + ' m³ common volume · ' + metric(row.evidence.gap_m) + ' m gap'}</h3>
      <code>Pair {row.pair_id}</code>
      <IfcBounds sources={selected} witnesses={row.evidence?.witnesses_m} />
      {row.evidence && <p>Witnesses (m) · {row.evidence.witnesses_m.map(coordinates).join(' → ')}</p>}
      <div className="sheet-review__columns">{roles.map((side, i) =>
        <ElementCard key={side} side={side} model={report[side]} element={selected[i]} onInspect={onInspect} />)}</div>
      {row.violation && <DecisionForm key={row.pair_id} pair={row.pair_id}
        history={history.filter(item => item.pair_id === row.pair_id)} onDecide={onDecide} />}
    </>}
    <p>{history.length} {history.length === 1 ? 'decision' : 'decisions'}. Download the review to keep your work. BCF includes all measured violations, even accepted exceptions.</p>
    <div className="ifc-line">
      <button className="btn btn--primary" onClick={onSave}>Download IFC review</button>
      <button className="btn btn--secondary" disabled={!complete} onClick={onBcf}>Download BCF issues</button>
    </div>
  </section>;
}

function parseFrame(value) {
  if (value === 'shared') return 'shared';
  const parts = value.trim().split(/\s+/).map(Number);
  if (parts.length !== 12 || !parts.every(Number.isFinite)) {
    throw new Error('Supply 12 numbers, with translations in metres.');
  }
  return [parts.slice(0, 4), parts.slice(4, 8), parts.slice(8)];
}

function CoordinationDialog({ onClose }) {
  const dialog = useRef(null);
  const title = useId();
  const [files, setFiles] = useState({});
  const [mode, setMode] = useState('shared');
  const [matrix, setMatrix] = useState('');
  const [saved, setSaved] = useState(null);
  const [preview, setPreview] = useState(null);
  const [result, setResult] = useState(null);
  const [inventory, setInventory] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  const [unsaved, setUnsaved] = useState(false);
  function canLeave() {
    return !unsaved || window.confirm('Discard the decisions made since your last review download?');
  }
  function close() {
    if (!canLeave()) return;
    dialog.current.close();
    onClose();
  }
  function saveReview() {
    saveBlob(result.file, 'ifc-review.json');
    setUnsaved(false);
  }
  function reset() {
    setUnsaved(false);
    setPreview(null);
    setResult(null);
    setError('');
  }
  async function run(message, task) {
    setBusy(message);
    setError('');
    try {
      await task();
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    } finally {
      setBusy('');
    }
  }
  function inspect(side, source) {
    return run('Reading the IFC inventory…', async () => {
      const response = await coordinateIfc('inventory', { reference: files[side] });
      if (source && (response.data.source_sha256 !== source.source_sha256 ||
        !response.data.elements.some(item => item.source.global_id === source.global_id))) {
        throw new Error('This file no longer contains the reviewed source. Reopen both originals.');
      }
      setInventory({ result: response, focus: source?.global_id });
      dialog.current.scrollTop = 0;
    });
  }
  const ready = files.reference && files.moving;
  const transform = () => parseFrame(mode === 'shared' ? 'shared' : matrix);
  function previewFrame() {
    run('Reading both models and transforming bounds…', async () => {
      const { data } = await coordinateIfc('preview', { ...files, options: transform() });
      if (!data.alignment_id) throw new Error(data.reasons.join('. '));
      setPreview(data);
    });
  }
  function check(policy) {
    run('Checking native solids and coverage…', async () => {
      const options = { transform: transform(), confirmation: preview.alignment_id, policy };
      setResult(await coordinateIfc('check', { ...files, options }));
      dialog.current.scrollTop = 0;
    });
  }
  function resume() {
    run('Rechecking the saved measurements against both originals…', async () => {
      setResult(await coordinateIfc('resume', { ...files, saved }));
      dialog.current.scrollTop = 0;
    });
  }
  function decide(options) {
    return run('Replaying the pair and recording your decision…', async () => {
      setResult(await coordinateIfc('decide', { ...files, saved: result.file, options }));
      setUnsaved(true);
    });
  }
  function downloadBcf() {
    run('Verifying the models and building BCF viewpoints…', async () => {
      const { file } = await coordinateIfc('bcf', { ...files, saved: result.file });
      saveBlob(file, 'coordination.bcf');
    });
  }
  return <dialog ref={dialog} aria-labelledby={title} className="sheet-review ifc-review"
    onCancel={e => { e.preventDefault(); if (inventory) setInventory(null); else close(); }}>
    <header>
      <h2 id={title}>IFC coordination</h2>
      <button className="btn btn--ghost btn--sm" onClick={close}>Close</button>
    </header>
    {busy && <p role="status" className="ifc-message">{busy}</p>}
    {error && <p role="alert" className="ifc-message ifc-warning">{error}</p>}
    <fieldset disabled={Boolean(busy)}>
      {inventory && <Inventory {...inventory} onClose={() => setInventory(null)} />}
      <div hidden={Boolean(inventory)}>
        {!result ? <>
          <p>Inspect one IFC4 file or check two models for clashes. Files are read temporarily on this API. Your open drawing stays in place.</p>
          <div className="sheet-review__columns">{roles.map(side => <section className="ifc-element" key={side}>
            <label>{label(side)} IFC
              <input type="file" accept=".ifc" onChange={e => {
                reset();
                setFiles({ ...files, [side]: e.target.files[0] });
              }} />
            </label>
            <button disabled={!files[side]} className="btn btn--secondary btn--sm" onClick={() => inspect(side)}>
              Inspect {side} inventory
            </button>
          </section>)}</div>
          <label>Coordinate frame
            <select value={mode} onChange={e => { reset(); setSaved(null); setMode(e.target.value); }}>
              <option value="shared">Shared local coordinates</option>
              <option value="custom">Rotate and translate moving model</option>
              <option value="resume">Reopen a check or review</option>
            </select>
          </label>
          {mode === 'resume' ? <>
            <label>Saved IFC JSON<input type="file" accept=".json" onChange={e => {
              reset(); setSaved(e.target.files[0]);
            }} /></label>
            <button className="btn btn--primary" disabled={!ready || !saved} onClick={resume}>Verify and reopen</button>
          </> : <>
            {mode === 'custom' && <label>Moving to reference · 3 rows of 4 numbers, translations in metres
              <textarea rows={3} value={matrix} placeholder={'1 0 0 0\n0 1 0 0\n0 0 1 0'}
                onChange={e => { reset(); setMatrix(e.target.value); }} />
            </label>}
            {!preview && <button className="btn btn--primary" disabled={!ready} onClick={previewFrame}>Preview alignment</button>}
          </>}
          {preview && <Preview frame={preview} onCheck={check} onInspect={inspect} />}
        </> : <>
          <header>
            <strong>{files.reference.name} × {files.moving.name}</strong>
            <button className="btn btn--ghost btn--sm" onClick={() => {
              if (!canLeave()) return;
              reset(); setFiles({}); setSaved(null); setMode('shared'); setMatrix('');
            }}>New check</button>
          </header>
          <Results result={result} onInspect={inspect} onDecide={decide} onBcf={downloadBcf} onSave={saveReview} />
        </>}
      </div>
    </fieldset>
  </dialog>;
}

export default function IfcCoordination() {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Review IFC models</button>
    {open && <CoordinationDialog onClose={() => setOpen(false)} />}
  </>;
}
