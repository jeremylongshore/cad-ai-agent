import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { issueRevisionTable, reviewRevisionTable, saveBlob } from '../lib/api';
import NativeRow from './NativeRow';
import './SheetMatches.css';
import './RevisionTable.css';

const fields = ['Revision', 'Issue date', 'Description', 'Initials'];
const blank = () => ['', '', '', ''];

function download(data, name) {
  saveBlob(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }), name);
}

function CellValue({ cell }) {
  if (cell.kind === 'text') return <span>{cell.value}</span>;
  const { record } = cell;
  return <span>
    <span className="native-table__kind">{cell.kind}{cell.value && ' · ' + cell.value}</span>
    {record && cell.kind !== 'blank' && <span className="native-table__record">
      <span>{record.raw === null ? 'No stored payload' : 'Stored ' + JSON.stringify(record.raw)}</span>
      {record.format_code && <span>Format {record.format_code}</span>}
      {record.empty && <span>Empty flag set</span>}
    </span>}
  </span>;
}

function GraphicsCheck({ graphics, title }) {
  const { layer, locked, block, proxy, linked, warnings } = graphics;
  return <section aria-label={title} className="native-table__check">
    <h4>{title}</h4>
    <p>Layer {layer || '(unknown)'}{locked && ' · locked'}</p>
    {graphics.rotation_degrees != null && <p>Table rotation {graphics.rotation_degrees}°</p>}
    {graphics.plot_issue && <p role="alert">Check plot visibility · {graphics.plot_issue}</p>}
    {warnings.map(note => <p key={note}>{note}</p>)}
    {[['Block', block], ['Proxy', proxy], ['Linked content', linked]].map(([name, check]) => check &&
      <div key={name} className={check.mismatches.length ? 'native-table__differences' : undefined}>
        <p>{name}{check.handle && ` ${check.handle}`} · {check.checked
          ? <>{check.checked} {check.checked === 1 ? 'cell' : 'cells'} checked · {' '}
            {check.mismatches.length} {check.mismatches.length === 1 ? 'difference' : 'differences'}</>
          : 'text unchecked'}</p>
        {check.warnings.map(note => <p key={note}>{note}</p>)}
        {check.mismatches.length > 0 && <ul>{check.mismatches.map((item, i) =>
          <li key={i}><strong>R{item.row}C{item.column}</strong>
            <span>Cell {JSON.stringify(item.expected)} · {name} {item.found.length
              ? item.found.map((value, j) => JSON.stringify(value) + ' (' + item.sources[j] + ')').join(', ')
              : 'has no text'}</span>
          </li>)}</ul>}
      </div>)}
  </section>;
}

function NativeTable({ snapshot, sessionId, run }) {
  const [comparison, setComparison] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { rows, layout, target, graphics_block, source_sha256 } = snapshot;
  async function compare(file) {
    if (!file || busy) return;
    setBusy(true);
    setComparison(null);
    setError('');
    try {
      if (file.size > 25 * 1024 * 1024) throw new Error('Choose a snapshot under 25 MB.');
      const baseline = { layout, target, snapshot: await file.text() };
      setComparison(await reviewRevisionTable(sessionId, null, source_sha256, run, baseline));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return <section className="native-table" aria-label="Native table values">
    <h3>Read-only · {rows.length} rows × {rows[0].length} columns</h3>
    <p>Check external links and plotted appearance in CAD.</p>
    <GraphicsCheck graphics={snapshot.graphics} title="Current drawing" />
    <details>
      <summary>Drawing evidence</summary>
      <p>Graphics block {graphics_block || 'unknown'} · Proxy graphics {snapshot.proxy_graphics ? 'present' : 'absent'} · Extension data {snapshot.extension_data ? 'present' : 'absent'}</p>
      <code>{source_sha256}</code>
    </details>
    <div className="native-table__scroll" tabIndex={0} role="region" aria-label="Embedded cell values">
      <table>
        <thead><tr><th scope="col">Row</th>{rows[0].map((_, j) => <th key={j} scope="col">C{j + 1}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => <tr key={i}>
          <th scope="row">R{i + 1}</th>
          {row.map((cell, j) => <td key={j}><CellValue cell={cell} /></td>)}
        </tr>)}</tbody>
      </table>
    </div>
    {rows[0].length === 4 && snapshot.graphics.locked === false && !snapshot.graphics.plot_issue &&
      <NativeRow sessionId={sessionId} run={run} snapshot={snapshot} />}
    <button type="button" className="btn btn--secondary" onClick={() => download(snapshot, 'native-table.json')}>Save table snapshot</button>
    <label>Compare earlier snapshot
      <input type="file" accept=".json,application/json" disabled={busy} onChange={event => {
        compare(event.target.files?.[0]);
        event.target.value = '';
      }} />
    </label>
    {busy && <p role="status">Checking table…</p>}
    {error && <p role="alert">{error}</p>}
    {comparison && <section aria-label="Cell comparison">
      <h3>Cell comparison</h3>
      <p>Verify the saved comparison with both original DXFs before relying on the earlier values.</p>
      {comparison.version === 2 && <p>Version 2 predates typed cell inspection. Save a new snapshot to include formats.</p>}
      {comparison.version < 6 && <p>Save a new snapshot to check layer plot settings.</p>}
      {comparison.version < 4 && <p>Save a new snapshot to compare linked content.</p>}
      {comparison.original_graphics
        ? <GraphicsCheck graphics={comparison.original_graphics} title="Earlier snapshot · unverified" />
        : <p>Version 1 compares embedded values only. Save a new snapshot to include graphics.</p>}
      {comparison.changes.length === 0 ? <p>No embedded cell changes.</p> :
        <ul>{comparison.changes.map(item => <li key={item.row + '-' + item.column}>
          <strong>R{item.row}C{item.column} · {item.action}</strong>
          <span><CellValue cell={item.before} /> → <CellValue cell={item.after} /></span>
        </li>)}</ul>}
      <button type="button" className="btn btn--secondary"
        onClick={() => download(comparison, 'native-comparison.json')}>Save cell comparison</button>
    </section>}
  </section>;
}

function Approval({ preview, sessionId, run, issuing, setIssuing, onIssued }) {
  const [reviewer, setReviewer] = useState('');
  const [error, setError] = useState('');
  async function issue(event) {
    event.preventDefault();
    if (!reviewer.trim() || issuing) return;
    setError('');
    setIssuing(true);
    try {
      const delivery = await issueRevisionTable(sessionId, preview, reviewer.trim(), run);
      onIssued(delivery);
    } catch (err) {
      setError(err.message);
    } finally {
      setIssuing(false);
    }
  }
  return <form onSubmit={issue}>
    <fieldset disabled={issuing}>
      <legend>Approve a separate copy</legend>
      <p>Check the four blank fields above. The ZIP includes the source DXF, issued DXF, preview and receipt.</p>
      {preview.drawing_set && <details open>
        <summary>Verified set · {preview.drawing_set.resolved} resolved · {preview.drawing_set.excluded_overlays} nested overlays excluded</summary>
        <p>The issue ZIP includes both sets. Send the issued drawing set to keep the references with the sheet.</p>
        <ul>{Object.entries(preview.drawing_set.drawings).map(([file, digest]) =>
          <li key={file}>{file}{file === preview.drawing_set.host ? ' (host)' : ''} · <code>{digest.slice(0, 12)}</code></li>)}</ul>
      </details>}
      <label>Reviewer name
        <input required maxLength={255} value={reviewer} onChange={e => setReviewer(e.target.value)} />
      </label>
      <button type="submit" className="btn btn--primary" disabled={!reviewer.trim() || issuing}>
        {issuing ? 'Verifying copy…' : 'Approve and issue copy'}
      </button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  </form>;
}

function Delivery({ delivery }) {
  const { receipt, packet, drawing, run, issuedSet } = delivery;
  const id = receipt.output_sha256.slice(0, 12);
  const name = (run?.outcome === 'partial' ? 'partial-' : '') + 'issue-' + id;
  const heading = useRef(null);
  useEffect(() => { heading.current?.focus(); }, [delivery]);
  return <section className="revision-table__delivery" aria-label="Last issued copy">
    <span className="text-xs text-tertiary">Last issued copy</span>
    <h3 tabIndex={-1} ref={heading}>Issued {receipt.layout} · Row {receipt.row}</h3>
    <p>{receipt.approval.reviewer} · {receipt.dimensions_checked} dimensions checked</p>
    {run && <p>Run {run.run_id} · {run.outcome === 'partial' ? 'Partial drawing' : 'Applied drawing'}</p>}
    <ul>{receipt.changes.map(change => <li key={change.handle}>
      <span><code>{change.handle}</code> · {change.tag}</span>
      <span>{change.before || 'Blank'} → <strong>{change.after}</strong></span>
    </li>)}</ul>
    <details><summary>Drawing hashes</summary>
      <p>Source SHA-256 <code>{receipt.source_sha256}</code></p>
      <p>Issued SHA-256 <code>{receipt.output_sha256}</code></p>
    </details>
    <div className="revision-table__actions">
      <button className="btn btn--primary" onClick={() => saveBlob(packet, name + '.zip')}>Download issue ZIP</button>
      {issuedSet
        ? <button className="btn btn--secondary" onClick={() => saveBlob(issuedSet, name + '-set.zip')}>Download issued drawing set</button>
        : <button className="btn btn--secondary" onClick={() => saveBlob(drawing, name + '.dxf')}>Download issued DXF</button>}
    </div>
  </section>;
}

function RunDetails({ run }) {
  const failed = run.operations.filter(op => !op.success).length;
  return <section>
    <p><strong>{run.outcome === 'partial' ? 'Partial drawing' : 'Applied drawing'}</strong> · Run {run.run_id} · {run.operations.length - failed} applied · {failed} failed</p>
    {failed > 0 && <p>Issuing a row preserves the partial result. Failed edits stay unapplied.</p>}
    <details><summary>Revision operations</summary>
      <ul>{run.operations.map(op => <li key={op.op_id}>
        {op.success ? 'Applied' : 'Failed'} · {op.op_type} · {op.op_id} {op.entity_handle && '· ' + op.entity_handle}
      </li>)}</ul>
    </details>
  </section>;
}

function Mapping({ table, sessionId, digest, run, issuing, setIssuing, onIssued }) {
  const listId = useId();
  const [rows, setRows] = useState(table.suggested_rows.length ? table.suggested_rows : [blank()]);
  const [template, setTemplate] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const framed = table.kind === 'framed';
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
      }, digest, run));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (table.problems.length) return <p role="alert">{table.problems.join(' · ')}</p>;
  const result = preview?.selection.entry;
  return (
    <>
    <form onSubmit={review} onChange={() => setPreview(null)}>
      {framed ? <fieldset>
        <legend>Revision frame {table.target}</legend>
        <p>{rows.length} rows in issue order. Approval adds four text labels to the first empty row.</p>
        <ol className="revision-table__cells">
          {rows.map(row => {
            const texts = row.map(key => byKey.get(key).text);
            return <li key={row[0]}>{texts.some(Boolean) ? texts.map(t => t || 'Missing').join(' · ') : 'Empty'}</li>;
          })}
        </ol>
      </fieldset> : <fieldset disabled={busy || issuing}>
        <legend>Row mapping</legend>
        <p>{template ? 'Saved mapping loaded. Preview checks its identity against this drawing.'
          : isGrid && table.suggested_rows.length ? 'Grid detected. Check the handles and issue order before previewing.'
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
      </fieldset>}
      <fieldset disabled={busy || issuing}>
        <legend>Proposed entry</legend>
        {framed && <p>Use plain ASCII text. Up to 6 characters for revision and initials, 24 for description.</p>}
        <div className="revision-table__entry">
          <label>Revision<input name="revision" required maxLength={255} /></label>
          <label>Issue date<input name="date" type="date" required /></label>
          <label>Description<input name="description" required maxLength={255} /></label>
          <label>Initials<input name="initials" required maxLength={255} /></label>
        </div>
      </fieldset>
      <button className="btn btn--primary" disabled={busy || issuing}>{busy ? 'Checking…' : 'Preview row'}</button>
      {error && <p role="alert">{error}</p>}
      {preview && <section className="revision-table__result" aria-label="Row preview">
        {preview.destination ? <>
          <h3 role="status">{table.layout} · Row {preview.destination}</h3>
          <p>{result.revision} · {result.date} · {result.description} · {result.initials}</p>
          {framed ? <div>
            <strong>New text on {preview.current[preview.destination - 1][0].layer}</strong>
            <ul>{preview.current[preview.destination - 1].map((cell, i) => <li key={cell.key}>
              {fields[i]} · ({cell.position.slice(0, 2).map(n => Number(n.toFixed(4))).join(', ')}) mm
            </li>)}</ul>
          </div> : <p>Blank cells {preview.current[preview.destination - 1].map(c => c.handle).join(', ')}</p>}
        </> : <ul role="alert">{preview.problems.map(message => <li key={message}>{message}</li>)}</ul>}
        <div className="revision-table__actions">
          <button type="button" className="btn btn--secondary" onClick={() => download(preview, 'revision-preview.json')}>Save preview</button>
          {!framed && preview.template && <button type="button" className="btn btn--secondary"
            onClick={() => download(preview.template, 'revision-template.json')}>Save template</button>}
        </div>
      </section>}
    </form>
    {preview?.destination && <Approval sessionId={sessionId} preview={preview} run={run}
      issuing={issuing} setIssuing={setIssuing} onIssued={onIssued} />}
    </>
  );
}

function TableDialog({ sessionId, close, result, delivery, onIssued }) {
  const [published, setPublished] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const run = useMemo(() => published
    ? { run_id: result.run_id, bundle_sha256: result.bundle_sha256 } : undefined,
  [published, result]);
  const dialog = useRef(null);
  const title = useId();
  const [inventory, setInventory] = useState(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    reviewRevisionTable(sessionId, undefined, undefined, run).then(data => {
      if (live) setInventory(data);
    }).catch(err => { if (live) setError(err.message); });
    return () => { live = false; };
  }, [sessionId, run]);
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  const table = inventory?.tables[selected];
  return (
    <dialog ref={dialog} className="sheet-review revision-table" aria-labelledby={title}
      onCancel={event => { event.preventDefault(); if (!issuing) close(); }}>
      <header><h2 id={title}>Revision table</h2>
        <button className="btn btn--ghost" disabled={issuing} onClick={close}>Close</button>
      </header>
      {table?.kind === 'native'
        ? <p>Inspect a native table without changing the drawing.</p>
        : <p>Issue one row in a new DXF. The open drawing and its edit history stay unchanged.</p>}
      {result?.bundle_sha256 && result.success_count > 0 && <label>Drawing to issue
        <select disabled={issuing} value={published ? 'run' : 'working'} onChange={event => {
          setSelected(''); setError(''); setInventory(null); setPublished(event.target.value === 'run');
        }}>
          <option value="working">Current working drawing</option>
          <option value="run">Run {result.run_id} · {result.failure_count ? 'Partial drawing' : 'Applied drawing'}</option>
        </select>
      </label>}
      {inventory?.run && <RunDetails run={inventory.run} />}
      {error ? <p role="alert">{error}</p> : !inventory ? <p role="status">Reading layouts…</p>
        : !inventory.tables.length ? <p>No attributed blocks, tables or sheet text found.</p>
          : <label>Sheet and revision source
            <select disabled={issuing} value={selected} onChange={event => setSelected(event.target.value)}>
              <option value="">Choose a layout and source</option>
              {inventory.tables.map((t, i) => <option key={i} value={i}>
                {t.layout} · {t.block || (t.kind === 'text' ? 'Sheet text' : t.kind === 'framed' ? 'Revision frame' : 'Native table')} · {t.target}
              </option>)}
            </select>
          </label>}
      {table?.native ? <NativeTable key={selected} snapshot={table.native} sessionId={sessionId} run={run} />
        : table && <Mapping key={selected} table={table} sessionId={sessionId} digest={inventory.source_sha256}
        run={run} issuing={issuing} setIssuing={setIssuing}
        onIssued={files => onIssued({ ...files, run: inventory.run })} />}
      {delivery && <Delivery delivery={delivery} />}
    </dialog>
  );
}

export default function RevisionTable({ sessionId, result }) {
  const [delivery, setDelivery] = useState(null);
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  return <>
    <button ref={trigger} className="btn btn--secondary btn--sm" onClick={() => setOpen(true)}>Revision table</button>
    {open && <TableDialog key={result?.run_id} sessionId={sessionId} result={result} delivery={delivery} onIssued={setDelivery} close={() => {
      setOpen(false);
      requestAnimationFrame(() => trigger.current?.focus());
    }} />}
  </>;
}
