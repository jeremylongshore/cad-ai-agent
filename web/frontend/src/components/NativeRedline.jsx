import { useEffect, useRef, useState } from 'react';
import { reviewNativeRedline, saveBlob } from '../lib/api';

export default function NativeRedline({ sessionId, frame, markup }) {
  const [drawing, setDrawing] = useState(null);
  const [handle, setHandle] = useState('');
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const report = preview?.report;
  const stem = drawing?.name.replace(/\.dxf$/i, '') + '-page-' + frame.page + '-mark-' + markup.slot;
  async function review(apply) {
    setBusy(true);
    setError('');
    try {
      const blob = await reviewNativeRedline(sessionId, drawing, frame.page, markup.slot, handle.trim(), apply && preview.blob);
      if (!live.current) return;
      if (apply) {
        saveBlob(blob, stem + '-edited.dxf');
      } else {
        const data = JSON.parse(await blob.text());
        if (!live.current) return;
        if (data.frame.source_sha256 !== frame.source_sha256 || data.frame.page !== frame.page || data.markup.slot !== markup.slot) {
          throw new Error('The source markup changed. Reopen the PDF.');
        }
        setPreview({ blob, report: data });
      }
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }
  function selectHandle(value) { setHandle(value); setPreview(null); setError(''); }
  return <fieldset>
    <legend>Native DXF edit</legend>
    <label>Original DXF <input type="file" accept=".dxf" disabled={busy} onChange={e => {
      setDrawing(e.target.files[0] || null); selectHandle('');
    }} /></label>
    {drawing && <div>
      <label>Target handle (optional) <input value={handle} disabled={busy} onChange={e => selectHandle(e.target.value)} /></label>
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => review(false)}>Preview edit</button>
    </div>}
    {report && <>
      {report.messages.map((message, i) => <p key={i}>{message}</p>)}
      {report.candidates.map(target => <p key={target.handle}>
        {target.entity_type} {target.handle} · {target.layer} · {target.space}{target.text_content && ' · ' + target.text_content}{target.anchor && ` · (${target.anchor.x}, ${target.anchor.y}${target.anchor.z == null ? '' : ', ' + target.anchor.z})`}
        {report.candidates.length > 1 && <button className="btn btn--ghost btn--sm" disabled={busy}
          onClick={() => selectHandle(target.handle)}>Choose {target.handle}</button>}
      </p>)}
      {report.operation && <p>{describe(report.operation, report.model_unit)}</p>}
      <button className="btn btn--ghost btn--sm" onClick={() => saveBlob(preview.blob, stem + '-preview.json')}>Save edit preview</button>
      {report.status === 'ready' && <button className="btn btn--primary btn--sm" disabled={busy}
        onClick={() => review(true)}>Approve and download DXF</button>}
    </>}
    {busy && <p role="status">Checking original drawings…</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

function describe(op, unit) {
  const p = op.params;
  if (op.op_type === 'edit_text') return `Change label to “${p.new_text}”.`;
  const units = op.target_space === 'Model' ? (unit === 'unitless' ? 'drawing units' : unit) : 'layout units';
  if (op.op_type === 'move_entity') return `Move by X ${p.dx}, Y ${p.dy} (${units}).`;
  return `Add line on ${op.target_layer} in ${op.target_space} from (${p.start.x}, ${p.start.y}) to (${p.end.x}, ${p.end.y}) (${units}).`;
}
