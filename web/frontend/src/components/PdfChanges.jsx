import { useEffect, useId, useRef, useState } from 'react';
import { comparePdfQuantities, downloadPdfChangePacket, saveBlob } from '../lib/api';
import './SheetMatches.css';

const units = ['ft', 'in', 'yd', 'm', 'cm', 'mm'];
const sides = ['Before', 'After'];

function EvidenceInput({ label, pdf = false, onChange, disabled }) {
  return <label>{label}
    <input type="file" accept={pdf ? '.pdf,application/pdf' : '.json,application/json'}
      disabled={disabled} onChange={event => onChange(event.target.files[0] || null)} />
  </label>;
}

function RecordedTrace({ trace }) {
  const unit = trace.unit.replace(/2$/, '²');
  const quantity = value => `${Number(value.toPrecision(8))} ${unit}`;
  return <details><summary>Recorded measurement</summary>
    {trace.openings ? <>
      <div>{quantity(trace.gross_area)} gross</div>
      {trace.openings.map((opening, index) => <div key={index}>Opening {index + 1} · {quantity(opening.physical_area)}</div>)}
      <div>{quantity(trace.deducted_area)} deducted</div><div>{quantity(trace.physical_area)} net</div>
    </> : <>
      {trace.segment_lengths?.map((leg, index) => <div key={index}>Leg {index + 1} · {quantity(leg)}</div>)}
      <div>{quantity(trace.physical_length)} total</div>
    </>}
  </details>;
}

function SourceLink({ file, frame }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const next = URL.createObjectURL(new Blob([file], { type: 'application/pdf' }));
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [file]);
  return <>
    {url && <a href={url + '#page=' + frame.page} target="_blank" rel="noopener noreferrer">{file.name} · page {frame.page}</a>}
    <details><summary>Source SHA-256</summary><code>{frame.source_sha256}</code></details>
  </>;
}

function ChangeResult({ result, files, onEdit }) {
  const section = useRef(null);
  useEffect(() => { section.current.focus(); }, []);
  const [withManifest, setWithManifest] = useState(false);
  const [packing, setPacking] = useState(false);
  const [packetError, setPacketError] = useState('');
  async function savePacket() {
    setPacking(true);
    setPacketError('');
    try {
      saveBlob(await downloadPdfChangePacket(files, result.change_json, withManifest), 'pdf-change.zip');
    } catch (err) {
      setPacketError(err.message);
    } finally {
      setPacking(false);
    }
  }
  const change = result.report;
  const unit = change.unit.replace(/2$/, '²');
  const delta = String(change.delta);
  const sign = /^0(?:\.0+)?$/.test(delta) || delta.startsWith('-') ? '' : '+';
  return <section ref={section} tabIndex={-1} aria-label="Verified PDF quantity change">
    <h3>{change.scope}</h3>
    <p><strong>Change </strong><output aria-label="Verified quantity difference">{sign}{delta} {unit}</output></p>
    <p role="status">Verified against both original PDFs and calibrations.</p>
    <table className="pdf-change__table" aria-label="Verified quantities and source sheets">
      <thead><tr><th>Revision</th><th>Quantity</th><th>Source sheet</th></tr></thead>
      <tbody>{sides.map(label => {
        const side = label.toLowerCase();
        return <tr key={side}><th scope="row">{label}</th><td><span className="pdf-change__quantity">{change[side + '_quantity']} {unit}</span><RecordedTrace trace={change[side]} /></td>
          <td><SourceLink file={files[side]} frame={change[side].frame} /></td></tr>;
      })}</tbody>
    </table>
    <button className="btn btn--ghost btn--sm" onClick={() => saveBlob(new Blob([result.change_json], { type: 'application/json' }), 'pdf-change.json')}>Save change JSON</button>
    <button className="btn btn--ghost btn--sm" onClick={() => saveBlob(new Blob([result.csv], { type: 'text/csv;charset=utf-8' }), 'pdf-change.csv')}>Save change CSV</button>
    <label><input type="checkbox" disabled={packing} checked={withManifest}
      onChange={event => setWithManifest(event.target.checked)} /> Include a file manifest for integrity checks</label>
    <button className="btn btn--primary btn--sm" disabled={packing} onClick={savePacket}>Download review packet</button>
    {packing && <p role="status">Preparing both marked sheets…</p>}
    {packetError && <p role="alert">{packetError}</p>}
    <button className="btn btn--ghost btn--sm" disabled={packing} onClick={onEdit}>Edit inputs</button>
  </section>;
}

function ChangeDialog({ onClose }) {
  const dialog = useRef(null);
  const titleId = useId();
  const [mode, setMode] = useState('create');
  const [files, setFiles] = useState({});
  const [scope, setScope] = useState('');
  const [unit, setUnit] = useState('ft');
  const [decimals, setDecimals] = useState('2');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const packet = mode === 'packet';
  const reopening = mode !== 'create';
  const common = ['before', 'after', 'before_calibration', 'after_calibration'];
  const required = common.concat(reopening ? ['saved_change'] : ['before_measurement', 'after_measurement']);
  const ready = packet ? !!files.packet : required.every(key => files[key]) && (reopening || !!scope.trim());

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  function close() {
    dialog.current.close();
    onClose();
  }

  function clearResult() { setResult(null); setError(''); }
  function choose(key, file) {
    clearResult();
    setFiles(current => ({ ...current, [key]: file }));
  }
  async function compare(event) {
    event.preventDefault();
    clearResult(); setBusy(true);
    try {
      const packetReader = packet ? await import('../lib/pdfChangePacket') : null;
      const inputs = packet ? await packetReader.readPdfChangePacket(files.packet) : files;
      const data = new FormData();
      for (const key of required) data.append(key, inputs[key]);
      if (!reopening) {
        data.append('scope', scope); data.append('unit', unit); data.append('decimals', decimals);
      }
      const verified = await comparePdfQuantities(data);
      if (packet) await packetReader.reconcileSpreadsheet(inputs.spreadsheet, verified.csv);
      setResult({ ...verified, inputs });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return <dialog ref={dialog} className="sheet-review" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); close(); }}>
    <header><h2 id={titleId}>Compare PDF quantities</h2><button className="btn btn--ghost btn--sm" onClick={close}>Close</button></header>
    <form onSubmit={compare} hidden={!!result}>
      <label>Comparison mode <select aria-label="Comparison mode" value={mode} disabled={busy}
        onChange={event => {
          const next = event.target.value;
          clearResult(); setMode(next);
          setFiles(current => packet || next === 'packet' ? {} : Object.fromEntries(common.map(key => [key, current[key]])));
        }}>
        <option value="create">Create a change</option><option value="packet">Open a review ZIP</option><option value="reopen">Reopen a saved change</option>
      </select></label>
      {packet && <label>PDF change ZIP<input type="file" accept=".zip,application/zip" disabled={busy}
        onChange={event => choose('packet', event.target.files[0] || null)} /></label>}
      {mode === 'reopen' && <EvidenceInput label="Saved change JSON" disabled={busy} onChange={file => choose('saved_change', file)} />}
      {!packet && <div className="sheet-review__columns">{sides.map(label => {
        const side = label.toLowerCase();
        return <fieldset key={side}><legend>{label} revision</legend>
          <EvidenceInput label={label + ' PDF'} pdf disabled={busy} onChange={file => choose(side, file)} />
          <EvidenceInput label={label + ' calibration'} disabled={busy} onChange={file => choose(side + '_calibration', file)} />
          {!reopening && <EvidenceInput label={label + ' measurement'} disabled={busy} onChange={file => choose(side + '_measurement', file)} />}
        </fieldset>;
      })}</div>}
      {!reopening && <>
        <label>Scope measured on both drawings<input value={scope} disabled={busy} maxLength={4096}
          onChange={event => { clearResult(); setScope(event.target.value); }} /></label>
        <div className="sheet-review__columns">
          <label>Output unit (squared for areas)<select aria-label="Output unit" value={unit} disabled={busy}
            onChange={event => { clearResult(); setUnit(event.target.value); }}>{units.map(u => <option key={u}>{u}</option>)}</select></label>
          <label>Decimal places<select aria-label="Decimal places" value={decimals} disabled={busy}
            onChange={event => { clearResult(); setDecimals(event.target.value); }}>{[0,1,2,3,4,5,6].map(n => <option key={n}>{n}</option>)}</select></label>
        </div>
      </>}
      <button className="btn btn--primary" disabled={!ready || busy}>{packet ? 'Verify review ZIP' : reopening ? 'Verify saved change' : 'Calculate change'}</button>
    </form>
    {busy && <p role="status">Verifying both revisions…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <ChangeResult result={result} files={result.inputs} onEdit={clearResult} />}
  </dialog>;
}

export default function PdfChanges() {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Compare PDF quantities</button>
    {open && <ChangeDialog onClose={() => setOpen(false)} />}
  </>;
}
