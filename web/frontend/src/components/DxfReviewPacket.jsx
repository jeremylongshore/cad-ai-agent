import { useEffect, useId, useRef, useState } from 'react';
import { reviewQuantityPacket } from '../lib/api';
import QuantitySchedule from './QuantitySchedule';
import './SheetMatches.css';

function PacketDialog({ onClose }) {
  const dialog = useRef(null);
  const titleId = useId();
  const [packet, setPacket] = useState(null);
  const [review, setReview] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const canLeave = () => !dirty || window.confirm('Discard recorded decisions that have not been downloaded?');

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);
  useEffect(() => {
    if (!dirty) return;
    const warn = event => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  function close() {
    if (busy || !canLeave()) return;
    dialog.current.close();
    onClose();
  }

  async function open(file) {
    setBusy(true);
    setError('');
    try {
      const verified = await reviewQuantityPacket(file, '/review');
      setPacket(file);
      setReview(verified);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="sheet-review" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); close(); }}>
    <header><h2 id={titleId}>DXF review packet</h2>
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={close}>Close</button>
    </header>
    {review ? <QuantitySchedule serialized={review} onReview={setReview} packetMode
      requestReview={(operation, evidence) => reviewQuantityPacket(packet, operation, evidence)}
      dirty={dirty} setDirty={setDirty} busy={busy} setBusy={setBusy} canLeave={canLeave}
      onBack={() => { if (canLeave()) { setReview(null); setPacket(null); setDirty(false); } }} /> :
      <label className="quantity-schedule__file">Quantity review ZIP
        <input type="file" accept=".zip,application/zip" disabled={busy} onChange={event => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (file) open(file);
        }} />
      </label>}
    {busy && !review && <p role="status">Verifying both original DXFs and the spreadsheet…</p>}
    {error && <p role="alert">{error}</p>}
  </dialog>;
}

export default function DxfReviewPacket() {
  const [open, setOpen] = useState(false);
  return <>
    <button className="btn btn--ghost btn--sm" onClick={() => setOpen(true)}>Open DXF review packet</button>
    {open && <PacketDialog onClose={() => setOpen(false)} />}
  </>;
}
