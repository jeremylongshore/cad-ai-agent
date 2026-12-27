import { useEffect, useRef, useState } from 'react';
import { reviewNativeRow, reviewedDigest, saveBlob } from '../lib/api';

function RowPlan({ review, original, onReset, clearResult, runCheck, result }) {
  const verified = useRef(null);
  const heading = useRef(null);
  useEffect(() => { heading.current.focus(); }, []);
  useEffect(() => { if (result) verified.current.focus(); }, [result]);
  const [approved, setApproved] = useState('');
  const [returned, setReturned] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const { columns, entry, destination, header_row } = review.data;
  const digest = review.uploaded ? approved.trim() : review.digest;
  const mismatch = digest !== review.digest;

  return <>
    <h4 ref={heading} tabIndex={-1}>Row {destination} · {original.layout} · Table {original.target}</h4>
    <p>Check the history above, then enter these values in a separate copy in CAD.</p>
    <ol className="native-row__cells">
      {columns.map((field, i) => <li key={field}>
        <span>R{destination}C{i + 1} · {original.rows[header_row - 1][i].value}</span>
        <strong>{entry[field]}</strong>
      </li>)}
    </ol>
    <div className="revision-table__actions">
      {!review.uploaded && <button type="button" className="btn btn--secondary"
        onClick={() => saveBlob(review.file, 'native-plan.json')}>Save row plan</button>}
      <button type="button" className="btn btn--ghost" onClick={onReset}>Start over</button>
    </div>
    {!review.uploaded && <>
      <p>Keep the plan SHA-256 with your approval.</p>
      <code>{review.digest}</code>
    </>}
    <form onChange={clearResult} onSubmit={event => {
      event.preventDefault();
      if (!mismatch && returned) runCheck({ approved: digest, returned, checked: receipt });
    }}>
      {review.uploaded && <>
        <label>Recorded plan SHA-256
          <input value={approved} onChange={event => setApproved(event.target.value)} required
            autoComplete="off" spellCheck="false" placeholder="Paste the approved digest" />
        </label>
        {approved && mismatch && <p role="alert">This file differs from the approved plan. Check its SHA-256.</p>}
      </>}
      <label>Returned DXF
        <input type="file" accept=".dxf" required onChange={event => setReturned(event.target.files[0])} />
      </label>
      <label>Saved check to verify (optional)
        <input type="file" accept=".json,application/json" onChange={event => setReceipt(event.target.files[0])} />
      </label>
      <label className="native-row__confirm">
        <input type="checkbox" required />I reviewed these four values and their positions.
      </label>
      <button type="submit" className="btn btn--primary" disabled={!returned || mismatch}>
        {receipt ? 'Verify saved check' : 'Check returned row'}
      </button>
    </form>
    {result && <section className="revision-table__delivery" aria-label="Verified return" ref={verified} tabIndex={-1}>
      <h4>{receipt ? 'Saved check verified' : 'Four values match'} · Row {destination}</h4>
      <p>The other cells are unchanged. Check the full drawing and its plot in CAD before issue.</p>
      <p>{returned.name} · SHA-256</p>
      <code>{result.data.returned.source_sha256}</code>
      <div className="revision-table__actions">
        <button type="button" className="btn btn--secondary" onClick={() => saveBlob(result.file, 'native-check.json')}>Save row check</button>
      </div>
    </section>}
  </>;
}

export default function NativeRow({ sessionId, run, snapshot }) {
  const [review, setReview] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const { layout, target, source_sha256 } = snapshot;

  function clearResult() {
    setError('');
    setResult(null);
  }

  async function submit(options) {
    if (busy) return;
    clearResult();
    setBusy(true);
    try {
      const response = await reviewNativeRow({ session_id: sessionId, run, layout, target, source_sha256 },
        { plan: review?.uploaded || review?.file, ...options });
      if (options.returned) {
        setResult(response);
      } else {
        // Retain uploaded bytes only for approval and replay. Downloads use server JSON.
        const digest = await reviewedDigest(options.plan || response.file);
        setReview({ ...response, uploaded: options.plan, digest });
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return <details className="native-row">
    <summary>Plan or check a revision row</summary>
    <fieldset disabled={busy}>
      <legend>{review ? 'Review the planned cells' : 'Prepare a row for CAD'}</legend>
      {review ? <RowPlan review={review} original={snapshot} clearResult={clearResult} result={result} runCheck={submit}
        onReset={() => { setReview(null); clearResult(); }} />
        : <>
          <p>Plan the next empty row. Neither drawing will be edited.</p>
          <form onSubmit={event => {
            event.preventDefault();
            submit({ entry: Object.fromEntries(new FormData(event.currentTarget)) });
          }}>
            <div className="revision-table__entry">
              <label>Revision<input name="revision" required maxLength={255} /></label>
              <label>Issue date<input name="date" required type="date" /></label>
              <label>Description<input name="description" required maxLength={255} /></label>
              <label>Initials<input name="initials" required maxLength={255} /></label>
            </div>
            <button type="submit" className="btn btn--primary">Plan next row</button>
          </form>
          <label>Reopen a saved row plan
            <input type="file" accept=".json,application/json" onChange={event => {
              const file = event.target.files[0];
              event.target.value = '';
              if (file) submit({ plan: file });
            }} />
          </label>
        </>}
    </fieldset>
    {busy && <p role="status">Checking the native table…</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
