import { useEffect, useId, useRef, useState } from 'react';
import { reviewRevisionTable, saveBlob } from '../lib/api';
import './SheetMatches.css';
import './RevisionTable.css';

const fields = ['Revision', 'Issue date', 'Description', 'Initials'];
const blank = () => ['', '', '', ''];

function download(data, name) {
  saveBlob(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }), name);
}

function Mapping({ table, sessionId, digest }) {
  const listId = useId();
  const [rows, setRows] = useState(table.suggested_rows.length ? table.suggested_rows : [blank()]);
  const [template, setTemplate] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const isGrid = table.kind === 'text';
  const byKey = new Map(table.cells.map(cell => [cell.key, cell]));

  function update(next) {
    setPreview(null);
    setError('');
    setRows(next);
  }

  async function importTemplate(file) {
    if (!file) return;
    setBusy(true);
    setPreview(null);
    setError('');
    try {
      if (file.size > 1024 * 1024) throw new Error('Choose a mapping smaller than 1 MB.');
      const data = JSON.parse(await file.text());
      if (data.version !== 1 || data.kind !== table.kind || !/^[a-f0-9]{64}$/.test(data.identity)
          || !Array.isArray(data.rows) || !data.rows.length || data.rows.length > 100
          || !data.rows.every(row => Array.isArray(row) && row.length === 4 && row.every(v => typeof v === 'string'))) {
        throw new Error('Choose a matching revision template.');
      }
      setTemplate(data);
      update(data.rows);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function review(event) {
    event.preventDefault();
    const entry = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true);
    setPreview(null);
    setError('');
    try {
      setPreview(await reviewRevisionTable(sessionId, {
        layout: table.layout, target: table.target, rows, entry, template_identity: template?.identity,
      }, digest));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (table.problems.length) return <p role="alert">{table.problems.join(' · ')}</p>;
  const result = preview?.selection.entry;
  return (
    <form onSubmit={review} onChange={() => setPreview(null)}>
      <fieldset disabled={busy}>
        <legend>Row mapping</legend>
        <p>{template ? 'Saved mapping loaded. Preview checks its identity against this drawing.'
          : table.suggested_rows.length ? 'Check the suggested fields and their issue order before previewing.'
            : isGrid ? 'Use the text handles on this sheet. List every row in issue order.'
              : 'No complete numbered rows detected. Map the attribute tags in issue order.'}</p>
        <details>
          <summary>Available cells ({table.cells.length})</summary>
          <ul className="revision-table__cells">
            {table.cells.map(cell => <li key={cell.handle}>
              <code>{cell.key}</code> · {cell.entity} {cell.handle} · {cell.text || 'Blank'} · {cell.layer}
              {' · '}({cell.position.slice(0, 2).join(', ')}) {cell.problems.join(' · ')}
            </li>)}
          </ul>
        </details>
        <datalist id={listId}>
          {table.cells.map(c => <option key={c.handle} value={c.key}>
            {c.text || 'Blank'} · {c.handle} · ({c.position.slice(0, 2).join(', ')})
          </option>)}
        </datalist>
        {rows.map((row, i) => (
          <div className="revision-table__row" key={i}>
            <strong>Row {i + 1}</strong>
            {row.map((key, j) => <label key={j}>
              {fields[j]}
              <input aria-label={`Row ${i + 1} ${fields[j]}`} required list={listId} value={key}
                readOnly={!!template} onChange={event => update(rows.map((r, n) => n === i
                  ? r.map((v, k) => k === j ? event.target.value : v) : r))} />
              <span>{byKey.get(key)?.text || (byKey.has(key) ? 'Blank' : '—')}</span>
            </label>)}
          </div>
        ))}
        <div className="revision-table__actions">
          {template ? <button type="button" className="btn btn--secondary btn--sm"
            onClick={() => { setTemplate(null); update(table.suggested_rows.length ? table.suggested_rows : [blank()]); }}>
            Clear template
          </button> : <>
            <button type="button" className="btn btn--secondary btn--sm" disabled={rows.length >= 100}
              onClick={() => update([...rows, blank()])}>Add row</button>
            {rows.length > 1 && <>
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => update(rows.slice(0, -1))}>Remove last row</button>
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => update([...rows].reverse())}>Reverse order</button>
            </>}
          </>}
        </div>
        <label>Load template
          <input type="file" accept=".json,application/json" onChange={event => {
            importTemplate(event.target.files?.[0]);
            event.target.value = '';
          }} />
        </label>
      </fieldset>
      <fieldset disabled={busy}>
        <legend>Proposed entry</legend>
        <div className="revision-table__entry">
          <label>Revision<input name="revision" required maxLength={255} /></label>
          <label>Issue date<input name="date" type="date" required /></label>
          <label>Description<input name="description" required maxLength={255} /></label>
          <label>Initials<input name="initials" required maxLength={255} /></label>
        </div>
      </fieldset>
      <button className="btn btn--primary" disabled={busy}>{busy ? 'Checking…' : 'Preview row'}</button>
      {error && <p role="alert">{error}</p>}
      {preview && <section className="revision-table__result" aria-label="Row preview">
        {preview.destination ? <>
          <h3 role="status">{table.layout} · Row {preview.destination}</h3>
          <p>{result.revision} · {result.date} · {result.description} · {result.initials}</p>
          <p>Blank cells {preview.current[preview.destination - 1].map(c => c.handle).join(', ')}</p>
        </> : <ul role="alert">{preview.problems.map(message => <li key={message}>{message}</li>)}</ul>}
        <div className="revision-table__actions">
          <button type="button" className="btn btn--secondary" onClick={() => download(preview, 'revision-preview.json')}>Save preview</button>
          {preview.template && <button type="button" className="btn btn--secondary"
            onClick={() => download(preview.template, 'revision-template.json')}>Save template</button>}
        </div>
      </section>}
    </form>
  );
}

function TableDialog({ sessionId, close }) {
  const dialog = useRef(null);
  const title = useId();
  const [inventory, setInventory] = useState(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const node = dialog.current;
    node.showModal();
    reviewRevisionTable(sessionId).then(data => {
      if (live) setInventory(data);
    }).catch(err => { if (live) setError(err.message); });
    return () => { live = false; node.close(); };
  }, [sessionId]);
  const table = inventory?.tables[selected];
  return (
    <dialog ref={dialog} className="sheet-review revision-table" aria-labelledby={title}
      onCancel={event => { event.preventDefault(); close(); }}>
      <header><h2 id={title}>Revision table</h2>
        <button className="btn btn--ghost" onClick={close}>Close</button>
      </header>
      <p>Preview only. Saving a mapping or entry leaves the drawing unchanged.</p>
      {error ? <p role="alert">{error}</p> : !inventory ? <p role="status">Reading layouts…</p>
        : !inventory.tables.length ? <p>No attributed blocks, tables or sheet text found.</p>
          : <label>Sheet and revision source
            <select value={selected} onChange={event => setSelected(event.target.value)}>
              <option value="">Choose a layout and source</option>
              {inventory.tables.map((t, i) => <option key={i} value={i}>
                {t.layout} · {t.block || (t.kind === 'text' ? 'Sheet text' : 'Native table')} · {t.target}
              </option>)}
            </select>
          </label>}
      {table && <Mapping key={selected} table={table} sessionId={sessionId} digest={inventory.source_sha256} />}
    </dialog>
  );
}

export default function RevisionTable({ sessionId }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  return <>
    <button ref={trigger} className="btn btn--secondary btn--sm" onClick={() => setOpen(true)}>Revision table</button>
    {open && <TableDialog sessionId={sessionId} close={() => {
      setOpen(false);
      requestAnimationFrame(() => trigger.current?.focus());
    }} />}
  </>;
}
