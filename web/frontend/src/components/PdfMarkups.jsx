import { useEffect, useState } from 'react';
import { loadPdfMarkups } from '../lib/api';
import NativeRedline from './NativeRedline';

export default function PdfMarkups({ sessionId, frame, pageUrl, setup, setSetup, selected, onSelect, onSave }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    loadPdfMarkups(sessionId, frame.page).then(data => {
      if (!active) return;
      if (Object.keys(frame).some(key => data.frame[key] !== frame[key])) {
        throw new Error('The source sheet changed. Reopen the PDF to review its markups.');
      }
      setList(data);
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [sessionId, frame, attempt]);

  if (error) return <div><p role="alert">{error}</p><button className="btn btn--ghost btn--sm"
    onClick={() => { setError(''); setAttempt(attempt + 1); }}>Retry markups</button></div>;
  if (!list) return <p role="status">Loading review markups…</p>;
  return <section aria-label="Sheet markups" className="pdf-ruler__markups">
    {list.markups.length ? <ul>{list.markups.map(mark => <li key={mark.slot}>
      <strong>{mark.subtype}{mark.author && ' · ' + mark.author}</strong>
      <p>{mark.contents || 'No text comment'}</p>
      {mark.region ? <button className="btn btn--ghost btn--sm" aria-pressed={selected?.slot === mark.slot}
        onClick={() => onSelect(selected?.slot === mark.slot ? null : mark)}>Show on sheet</button>
        : <span>No visible location on this sheet</span>}
    </li>)}</ul> : <p>No native review markups on this sheet.</p>}
    {selected && <NativeRedline key={selected.slot} sessionId={sessionId} frame={frame} markup={selected} pageUrl={pageUrl} setup={setup} setSetup={setSetup} />}
    <button className="btn btn--ghost btn--sm" onClick={() => onSave(list)}>Save markup list</button>
  </section>;
}
