import { useState } from 'react';
import { measureLibraryPair, saveBlob } from '../lib/api';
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

function Handles({ label, items, missing = [] }) {
  const handles = [...new Set(items.flatMap(item => item.entity_handles))];
  return (
    <div>
      {label} handles · {handles.join(', ') || 'None'}
      {missing.length > 0 && <div>Unmeasured paths · {missing.map(path => path.handle).join(', ')}</div>}
    </div>
  );
}

export default function QuantitySchedule({ review, masterId, revisionId, onBack }) {
  const { schedule } = review;
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const start = page * PAGE_SIZE;

  async function download() {
    setBusy(true);
    setError('');
    try {
      const packet = await measureLibraryPair(masterId, revisionId, schedule.unit, review.schedule_sha256);
      saveBlob(packet, 'quantity-review.zip');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="quantity-schedule" aria-label="Measured quantities">
      <h3>Quantity schedule</h3>
      <p>{schedule.before.filename} → {schedule.after.filename}</p>
      <SourceDetails source={schedule.before} />
      <SourceDetails source={schedule.after} />
      {schedule.rows.length ? (
        <div className="quantity-schedule__scroll">
          <table>
            <caption>Model-space quantities · {schedule.rows.length} rows</caption>
            <thead><tr>{['Scope', 'Unit', 'Before', 'After', 'Change', 'Status'].map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
            <tbody>{schedule.rows.slice(start, start + PAGE_SIZE).map(row => (
              <tr key={row.row_id}>
                <th scope="row"><details>
                  <summary>{row.scope} · {row.category}</summary>
                  <Handles label="Before" items={row.before_items} missing={row.before_unmeasured_paths} />
                  <Handles label="After" items={row.after_items} missing={row.after_unmeasured_paths} />
                </details></th>
                <td>{row.unit}</td><td>{row.before ?? 'Unavailable'}</td><td>{row.after ?? 'Unavailable'}</td>
                <td>{row.delta > 0 ? '+' : ''}{row.delta ?? 'Unavailable'}</td><td>{row.status}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p>No quantity rows were measured. See source coverage for exclusions.</p>}
      {schedule.rows.length > PAGE_SIZE && (
        <nav aria-label="Quantity schedule pages">
          <button className="btn btn--ghost btn--sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <span>{start + 1}–{Math.min(start + PAGE_SIZE, schedule.rows.length)} of {schedule.rows.length}</span>
          <button className="btn btn--ghost btn--sm" disabled={start + PAGE_SIZE >= schedule.rows.length} onClick={() => setPage(page + 1)}>Next</button>
        </nav>
      )}
      <p>The review packet includes the original DXFs, quantities spreadsheet, PDF highlights and review JSON.</p>
      {error && <p role="alert">{error}</p>}
      <footer>
        <button className="btn btn--primary btn--sm" disabled={busy} onClick={download}>{busy ? 'Preparing packet…' : 'Download review packet'}</button>
        <button className="btn btn--ghost btn--sm" disabled={busy} onClick={onBack}>Compare another pair</button>
      </footer>
    </section>
  );
}
