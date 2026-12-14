import { useMemo, useState } from 'react';
import { saveBlob } from '../lib/api';
import QuantityDecision from './QuantityDecision';
import QuantitySourceViews from './QuantitySourceViews';
import './QuantitySchedule.css';

const PAGE_SIZE = 15;

function SourceDetails({ source }) {
  return (
    <details>
      <summary>{source.filename} · source coverage</summary>
      <p>Model space · Drawing unit {source.drawing_unit} · Paper-space entities excluded {source.excluded_paper_entities}</p>
      <p>SHA-256 <code>{source.sha256}</code></p>
      {Object.entries(source.unmeasured_model_entities).map(([type, count]) => (
        <p key={type}>Unmeasured {type} entities · {count}</p>
      ))}
      {source.unsupported_types_in_file.length > 0 && <p>Unsupported types in file · {source.unsupported_types_in_file.join(', ')}</p>}
      {source.room_warnings.map(warning => <p key={warning}>{warning}</p>)}
    </details>
  );
}

function Handles({ label, items, missing = [], boundaries = [] }) {
  const handles = [...new Set(items.flatMap(item => item.entity_handles))];
  return (
    <div>
      {label} handles · {handles.join(', ') || 'None'}
      {items.filter(item => item.category === 'area' && item.notes).map(item => (
        <div key={item.zone_id}>{item.name} · {item.notes}</div>
      ))}
      {boundaries.map(boundary => <div key={boundary.handle}>
        {boundary.entity_type} {boundary.handle} · {boundary.reason} · {boundary.layout}, elevation {boundary.elevation}
      </div>)}
      {missing.length > 0 && <div>Unmeasured paths · {missing.map(path => path.handle).join(', ')}</div>}
    </div>
  );
}

export default function QuantitySchedule({ serialized, onReview, requestReview, packetMode = false, dirty, setDirty, busy, setBusy, canLeave, onBack }) {
  const review = useMemo(() => JSON.parse(serialized), [serialized]);
  const latest = useMemo(() => new Map(review.actions.map(action => [action.row_id, action])), [review]);
  const [rowId, setRowId] = useState(null);
  const [reviewer, setReviewer] = useState('');
  const { schedule } = review;
  const [page, setPage] = useState(0);
  const row = schedule.rows.find(item => item.row_id === rowId);
  const [error, setError] = useState('');
  const start = page * PAGE_SIZE;

  async function apply(operation, { action, file } = {}) {
    if (file && !canLeave()) return;
    setBusy(true);
    setError('');
    try {
      const evidence = file ? await file.text() : serialized;
      const result = await requestReview(operation, {
        schedule_sha256: file ? JSON.parse(evidence).schedule_sha256 : review.schedule_sha256,
        review_json: evidence,
        ...(action && { action }),
      });
      if (operation === '/packet') {
        saveBlob(result, 'quantity-review.zip');
      } else if (operation === '/csv') {
        saveBlob(result, 'quantities.csv');
        return;
      } else {
        onReview(result);
        setRowId(null);
        if (file) setPage(0);
      }
      setDirty(Boolean(action));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function saveReview() {
    saveBlob(new Blob([serialized], { type: 'application/json' }), 'review.json');
    setDirty(false);
  }

  return (
    <section className="quantity-schedule" aria-label="Measured quantities">
      <h3>Quantity schedule</h3>
      <p>{schedule.before.filename} → {schedule.after.filename}</p>
      <p>Measurement version {schedule.version}</p>
      <SourceDetails source={schedule.before} />
      <SourceDetails source={schedule.after} />
      {schedule.rows.length ? (
        <div className="quantity-schedule__scroll">
          <table>
            <caption>Model-space quantities · {schedule.rows.length} rows</caption>
            <thead><tr>{['Scope', 'Unit', 'Before', 'After', 'Change', 'Status', 'Review'].map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
            <tbody>{schedule.rows.slice(start, start + PAGE_SIZE).map(row => (
              <tr key={row.row_id}>
                <th scope="row"><details>
                  <summary>{row.scope} · {row.category}</summary>
                  <Handles label="Before" items={row.before_items} missing={row.before_unmeasured_paths} boundaries={row.category === 'area' ? schedule.before.unresolved_boundaries : undefined} />
                  <Handles label="After" items={row.after_items} missing={row.after_unmeasured_paths} boundaries={row.category === 'area' ? schedule.after.unresolved_boundaries : undefined} />
                </details></th>
                <td>{row.unit}</td><td>{row.before ?? 'Unavailable'}</td><td>{row.after ?? 'Unavailable'}</td>
                <td>{row.delta > 0 ? '+' : ''}{row.delta ?? 'Unavailable'}</td><td>{row.status}</td>
                <td>
                  <button className="btn btn--ghost btn--sm" disabled={busy} aria-label={`Review ${row.scope} · ${row.category}`} onClick={() => { setRowId(row.row_id); setError(''); }}>
                    {latest.get(row.row_id)?.decision || 'Pending'}
                  </button>
                  {latest.get(row.row_id)?.decision === 'corrected' && <div>{latest.get(row.row_id).before} → {latest.get(row.row_id).after} {row.unit}</div>}
                </td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p>No quantity rows were measured. See source coverage for exclusions.</p>}
      {schedule.rows.length > PAGE_SIZE && (
        <nav aria-label="Quantity schedule pages">
          <button className="btn btn--ghost btn--sm" disabled={busy || page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <span>{start + 1}–{Math.min(start + PAGE_SIZE, schedule.rows.length)} of {schedule.rows.length}</span>
          <button className="btn btn--ghost btn--sm" disabled={busy || start + PAGE_SIZE >= schedule.rows.length} onClick={() => setPage(page + 1)}>Next</button>
        </nav>
      )}
      {row && <QuantityDecision key={row.row_id} row={row} history={review.actions.filter(action => action.row_id === rowId)}
        reviewer={reviewer} setReviewer={setReviewer} busy={busy} onRecord={action => apply('/review', { action })}
        onClose={() => setRowId(null)}>
        <QuantitySourceViews row={row} schedule={schedule} load={async () => {
          const result = await requestReview('/source-views', {
            schedule_sha256: review.schedule_sha256, row_id: row.row_id,
            review_json: serialized,
          });
          return JSON.parse(result);
        }} />
      </QuantityDecision>}
      <p role="status">{dirty ? 'Recorded decisions have unsaved changes. Download the review JSON or packet to keep them.' : `${review.actions.length} recorded ${review.actions.length === 1 ? 'decision' : 'decisions'}`}</p>
      <p>The review packet includes the original DXFs, quantities spreadsheet, PDF highlights and review JSON.</p>
      {error && <p role="alert">{error}</p>}
      <footer>
        <button className="btn btn--primary btn--sm" disabled={busy} onClick={() => apply('/packet')}>Download review packet</button>
        {packetMode && <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => apply('/csv')}>Download verified CSV</button>}
        <button className="btn btn--ghost btn--sm" disabled={busy} onClick={saveReview}>Download review JSON</button>
        <label className="quantity-schedule__file">Open review JSON
          <input type="file" accept=".json,application/json" disabled={busy} onChange={e => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) apply('/review', { file });
          }} />
        </label>
        <button className="btn btn--ghost btn--sm" disabled={busy} onClick={onBack}>{packetMode ? 'Open another packet' : 'Compare another pair'}</button>
      </footer>
    </section>
  );
}
