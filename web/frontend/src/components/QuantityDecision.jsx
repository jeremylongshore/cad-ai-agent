import { useEffect, useRef, useState } from 'react';

const decisions = { accepted: 'Accept measured quantities', corrected: 'Correct quantities', rfi: 'Request information', reopened: 'Reopen row' };

export default function QuantityDecision({ row, history, reviewer, setReviewer, busy, onRecord, onClose, children }) {
  const measured = row.delta !== null && row.status !== 'review';
  const [decision, setDecision] = useState(measured ? 'accepted' : 'rfi');
  const last = history.at(-1);
  const [before, setBefore] = useState(last?.before ?? row.before ?? '');
  const [after, setAfter] = useState(last?.after ?? row.after ?? '');
  const [note, setNote] = useState('');
  const [minutes, setMinutes] = useState('');
  const heading = useRef(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const step = row.unit === 'ea' ? '1' : '0.01';

  function submit(event) {
    event.preventDefault();
    onRecord({
      row_id: row.row_id, decision, reviewer, note,
      ...(minutes !== '' && { minutes: Number(minutes) }),
      ...(decision === 'corrected' && { before: Number(before), after: Number(after) }),
    });
  }

  return (
    <form onSubmit={submit} className="quantity-decision" aria-label="Row decision">
      <h4 ref={heading} tabIndex={-1}>Review {row.scope} · {row.category}</h4>
      <p>Measured {row.before ?? 'Unavailable'} → {row.after ?? 'Unavailable'} {row.unit}</p>
      {children}
      {history.length > 0 && (
        <details><summary>Decision history ({history.length})</summary>
          <ol>{history.map((action, index) => (
            <li key={index}>
              {action.reviewer} · {action.decision} · <time dateTime={action.recorded_at}>{new Date(action.recorded_at).toLocaleString()}</time>
              {action.decision === 'corrected' && <div>{action.before} → {action.after} {row.unit}</div>}
              {action.note && <div>{action.note}</div>}
              {action.minutes != null && <div>{action.minutes} min</div>}
            </li>
          ))}</ol>
        </details>
      )}
      <fieldset disabled={busy}>
        <div className="quantity-decision__field">
          <label htmlFor="quantity-row-decision">Decision</label>
          <select id="quantity-row-decision" value={decision} onChange={e => setDecision(e.target.value)}>
          {Object.entries(decisions).map(([key, label]) => (
            <option key={key} value={key} disabled={(key === 'accepted' && !measured) || (key === 'reopened' && (!last || last.decision === 'reopened'))}>{label}</option>
          ))}
          </select>
        </div>
        <label>Reviewer<input required value={reviewer} onChange={e => setReviewer(e.target.value)} /></label>
        {decision === 'corrected' && <>
          <label>Corrected before ({row.unit})<input type="number" required min="0" step={step} value={before} onChange={e => setBefore(e.target.value)} /></label>
          <label>Corrected after ({row.unit})<input type="number" required min="0" step={step} value={after} onChange={e => setAfter(e.target.value)} /></label>
        </>}
        <label className="quantity-decision__wide">{decision === 'rfi' ? 'Question' : decision === 'corrected' ? 'Reason for correction' : 'Note (optional)'}
          <textarea value={note} required={['corrected', 'rfi'].includes(decision)} onChange={e => setNote(e.target.value)} />
        </label>
        <label>Minutes spent (optional)<input type="number" min="0" step="any" value={minutes} onChange={e => setMinutes(e.target.value)} /></label>
        <div className="quantity-decision__wide">
          <button className="btn btn--primary btn--sm" type="submit">Record decision</button>
          <button className="btn btn--ghost btn--sm" type="button" onClick={onClose}>Cancel</button>
        </div>
      </fieldset>
    </form>
  );
}
