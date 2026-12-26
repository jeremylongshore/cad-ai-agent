import { useEffect, useId, useRef, useState } from 'react';
import { matchSheetSets, saveBlob } from '../lib/api';
import './SheetMatches.css';

function Source({ label, file, onChange, labels, onLabels, savedReport, busy }) {
  const labelInput = useRef(null);
  function clearLabels() {
    if (labelInput.current) labelInput.current.value = '';
    onLabels([]);
  }
  const [url, setUrl] = useState(null);
  useEffect(() => {
    if (!file || !/\.pdf$/i.test(file.name)) {
      setUrl(null);
      return;
    }
    const preview = URL.createObjectURL(new Blob([file], { type: 'application/pdf' }));
    setUrl(preview);
    return () => URL.revokeObjectURL(preview);
  }, [file]);
  return <div>
    <label>{label} drawing
      <input type="file" accept=".dxf,.pdf" disabled={busy} onChange={e => {
        clearLabels();
        onChange(e.target.files[0] || null);
      }} />
    </label>
    {file && /\.pdf$/i.test(file.name) && !savedReport && <>
      <label>{label} reviewed labels (optional)
        <input type="file" ref={labelInput} multiple accept=".json,application/json" disabled={busy}
          onChange={e => onLabels(Array.from(e.target.files))} />
      </label>
      {labels.length > 0 && <button className="btn btn--ghost btn--sm" disabled={busy}
        onClick={clearLabels}>Clear {label.toLowerCase()} labels</button>}
    </>}
    {url && <a href={url} target="_blank" rel="noopener noreferrer">Open {label.toLowerCase()} PDF</a>}
  </div>;
}

function Unresolved({ label, entries, evidence, opposite }) {
  if (!entries.length) return null;
  return <section>
    <h4>{label} sheets needing review ({entries.length})</h4>
    <ul>{entries.map(entry => {
      const candidates = [...new Set(entry.evidence.flatMap(key => evidence[key]?.[opposite] || []))];
      return <li key={entry.sheet}><strong>{entry.sheet}</strong> · {entry.reason.replaceAll('_', ' ')}
        {candidates.length > 0 && <span> · Candidates: {candidates.join(', ')}</span>}
      </li>;
    })}</ul>
  </section>;
}

function PairSelect({ label, manifest, value, onChange, used }) {
  const id = useId();
  return <div>
    <label htmlFor={id}>{label} sheet</label>
    <select id={id} value={value} onChange={e => onChange(e.target.value)}>
      <option value="">Choose a sheet</option>
      {manifest.sheets.map(sheet => {
        const locator = sheet.kind === 'pdf' ? `page:${sheet.page_number}` : `layout:${sheet.layout_name}`;
        return <option key={locator} value={locator} disabled={used.includes(locator)}>
          {[locator, sheet.sheet_number, sheet.sheet_title].filter(Boolean).join(' · ')}
        </option>;
      })}
    </select>
  </div>;
}

function ReviewDialog({ onClose }) {
  const dialog = useRef(null);
  const [before, setBefore] = useState(null);
  const [after, setAfter] = useState(null);
  const [beforeLabels, setBeforeLabels] = useState([]);
  const [afterLabels, setAfterLabels] = useState([]);
  const [savedReport, setSavedReport] = useState(null);
  const [result, setResult] = useState(null);
  const report = result?.report;
  const [left, setLeft] = useState('');
  const [right, setRight] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  function closeDialog() {
    dialog.current.close();
    onClose();
  }

  function reset(setValue, value) {
    setValue(value);
    setResult(null);
    setLeft('');
    setRight('');
    setError('');
  }

  async function compare(decisions) {
    setBusy(true);
    setError('');
    try {
      setResult(await matchSheetSets(before, after, decisions, savedReport, beforeLabels, afterLabels));
      setLeft('');
      setRight('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const pairs = report?.matches.filter(pair => pair.method === 'reviewer').map(p => [p.before, p.after]) || [];
  return <dialog ref={dialog} className="sheet-review" aria-labelledby="sheet-review-title"
    onCancel={e => { e.preventDefault(); closeDialog(); }}>
    <header><h2 id="sheet-review-title">Match sheet sets</h2>
      <button className="btn btn--ghost btn--sm" onClick={closeDialog}>Close</button></header>
    <p>Choose the issued and revised drawings. Each PDF or DXF can be up to 25 MiB.</p>
    <div className="sheet-review__columns">
      <Source label="Before" file={before} labels={beforeLabels} onLabels={files => reset(setBeforeLabels, files)} savedReport={savedReport}
        onChange={file => reset(setBefore, file)} busy={busy} />
      <Source label="After" file={after} labels={afterLabels} onLabels={files => reset(setAfterLabels, files)} savedReport={savedReport}
        onChange={file => reset(setAfter, file)} busy={busy} />
    </div>
    <div hidden={Boolean(report)}>
      <label>Saved sheet report (optional)
        <input type="file" accept=".json,application/json" disabled={busy}
          onChange={e => {
            setBeforeLabels([]);
            setAfterLabels([]);
            reset(setSavedReport, e.target.files[0] || null);
          }} />
      </label>
    </div>
    {!report && <button className="btn btn--primary" disabled={busy || !before || !after} onClick={() => compare()}>{savedReport ? 'Verify and reopen report' : 'Compare sheets'}</button>}
    {busy && <p role="status">Matching sheets…</p>}
    {error && <p role="alert">{error}</p>}
    {report && <>
      {savedReport && <p role="status">Verified against both original drawings.</p>}
      <h3>Paired sheets ({report.matches.length})</h3>
      <p>{report.before_coverage.paired} of {report.before_coverage.total} before · {report.after_coverage.paired} of {report.after_coverage.total} after</p>
      <ul>{report.matches.map(pair => <li key={pair.before}>
        <strong>{pair.before} → {pair.after}</strong> · {pair.method === 'reviewer' ? 'Reviewer confirmed' : 'Automatic'}
        {pair.evidence.length > 0 && <details><summary>Match evidence</summary>{pair.evidence.join(', ')}</details>}
        {Object.entries(pair.label_changes).map(([field, [old, updated]]) =>
          <div key={field}>{field.replaceAll('_', ' ')}: {old} → {updated}</div>)}
        {pair.method === 'reviewer' && <button className="btn btn--ghost btn--sm" disabled={busy}
          onClick={() => compare(pairs.filter(([sheet]) => sheet !== pair.before))}>Undo pair</button>}
      </li>)}</ul>
      <Unresolved label="Before" entries={report.unresolved_before} evidence={report.shared_evidence} opposite="after" />
      <Unresolved label="After" entries={report.unresolved_after} evidence={report.shared_evidence} opposite="before" />
      <fieldset disabled={busy}><legend>Confirm a pair from the originals</legend>
        <div className="sheet-review__columns">
          <PairSelect label="Before" manifest={report.before} value={left} onChange={setLeft} used={pairs.map(p => p[0])} />
          <PairSelect label="After" manifest={report.after} value={right} onChange={setRight} used={pairs.map(p => p[1])} />
        </div>
        <button className="btn btn--secondary" disabled={!left || !right} onClick={() => compare([...pairs, [left, right]])}>Confirm pair</button>
      </fieldset>
      <button className="btn btn--primary" disabled={busy} onClick={() => saveBlob(result.file, 'sheet-matches.json')}>Download sheet report</button>
    </>}
  </dialog>;
}

export default function SheetMatches() {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Match sheet sets</button>
    {open && <ReviewDialog onClose={() => setOpen(false)} />}
  </>;
}
