import { useEffect, useRef, useState } from 'react';
import { submitPdfEvidence } from '../lib/api';

export default function PdfLabelReview({ sessionId, frame, points, busy, setBusy, save }) {
  const [field, setField] = useState('sheet_number');
  const [text, setText] = useState('');
  const [confirmed, setConfirmed] = useState(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  const [[x1, y1], [x2, y2]] = points;
  const region = [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)];
  async function read(confirm) {
    setBusy(true);
    setError(''); setMessage(''); setConfirmed(null);
    try {
      const body = { session_id: sessionId, frame, region, field };
      if (confirm) body.confirmed_text = text;
      const result = await submitPdfEvidence('label', body);
      if (!live.current) return;
      setText(result.text);
      if (confirm) {
        setConfirmed(result);
        setMessage('Label confirmed.');
      } else {
        setMessage('Check the suggested text against the drawing before confirming.');
      }
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }

  return <>
    <label>Label field <select value={field} disabled={busy} onChange={e => {
      setField(e.target.value); setText(''); setConfirmed(null); setMessage(''); setError('');
    }}>
      <option value="sheet_number">Sheet number</option>
      <option value="sheet_title">Sheet title</option>
    </select></label>
    <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => read(false)}>Suggest text</button>
    <label>Printed text <input type="text" maxLength={512} value={text} disabled={busy} onChange={e => {
      setText(e.target.value); setConfirmed(null); setMessage(''); setError('');
    }} /></label>
    <button className="btn btn--primary btn--sm" disabled={busy || !text.trim() || !!confirmed} onClick={() => read(true)}>Confirm label</button>
    {confirmed && <button className="btn btn--ghost btn--sm" onClick={() => save(confirmed)}>Save reviewed label</button>}
    {message && <span role="status">{message}</span>}
    {error && <span role="alert">{error}</span>}
  </>;
}
