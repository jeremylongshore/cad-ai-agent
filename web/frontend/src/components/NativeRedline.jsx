import { useEffect, useRef, useState } from 'react';
import { reviewNativeRedline, saveBlob } from '../lib/api';

import RegistrationPoints from './RegistrationPoints';

export default function NativeRedline({ sessionId, frame, markup, pageUrl, setup, setSetup }) {
  const { drawing, manual, controls } = setup;
  const [restores, setRestores] = useState(0);
  const [handle, setHandle] = useState('');
  const [registered, setRegistered] = useState(false);
  const [preview, setPreview] = useState(null);
  const [location, setLocation] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const report = preview?.report;
  const stem = drawing?.name.replace(/\.dxf$/i, '') + '-page-' + frame.page + '-mark-' + markup.slot;
  async function review(action, registration = null) {
    const apply = action === 'apply';
    const locate = action === 'locate';
    if (registration) { selectHandle(''); setLocation(null); }
    setBusy(true);
    setError('');
    try {
      const blob = await reviewNativeRedline(sessionId, drawing, frame.page, markup.slot, locate ? '' : handle.trim(), apply && preview.blob, locate, registered, manual && !registration && (locate || registered) ? controls : [], registration);
      if (!live.current) return;
      if (apply) {
        saveBlob(blob, stem + '-edited.dxf');
      } else {
        const data = JSON.parse(await blob.text());
        if (!live.current) return;
        if (data.frame.source_sha256 !== frame.source_sha256 || data.frame.page !== frame.page || data.markup.slot !== markup.slot) {
          throw new Error('The source markup changed. Reopen the PDF.');
        }
        if (registration) {
          if (data.controls.length > 256) throw new Error('The workstation supports up to 256 point pairs. Use the CLI to reopen this registration.');
          setRestores(n => n + 1);
          setSetup({ drawing, manual: true, controls: data.controls.map(c => ({ page: c.page_xy, model: c.model_xy })) });
        }
        if (locate) setLocation({ blob, report: data });
        else setPreview({ blob, report: data });
      }
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }
  function selectHandle(value, fromLocation = false) { setHandle(value); setRegistered(fromLocation); setPreview(null); setError(''); }
  function changeSetup(next) {
    setSetup(next); selectHandle(''); setLocation(null);
  }
  return <fieldset>
    <legend>Native DXF edit</legend>
    <label>Original DXF <input type="file" accept=".dxf" disabled={busy} onChange={e => {
      changeSetup({ drawing: e.target.files[0] || null, manual: false, controls: [] });
    }} /></label>
    {drawing && <div>
      <p>Native source: {drawing.name}</p>
      <label><input type="checkbox" disabled={busy} checked={manual}
        onChange={e => changeSetup({ ...setup, manual: e.target.checked })} /> Pair sheet and model points manually</label>
      <label>Reopen saved manual location <input type="file" accept=".json,application/json" disabled={busy}
        onChange={e => {
          const file = e.target.files[0];
          e.target.value = '';
          if (file) review('locate', file);
        }} /></label>
      {manual && <RegistrationPoints key={restores} drawing={drawing} frame={frame} pageUrl={pageUrl} controls={controls} busy={busy}
        onChange={next => changeSetup({ ...setup, controls: next })} />}
      <label>Target handle (optional) <input value={handle} disabled={busy} onChange={e => selectHandle(e.target.value)} /></label>
      {registered && <p>Handle {handle} selected from the registered comment.</p>}
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => review('preview')}>Preview edit</button>
      <button className="btn btn--ghost btn--sm" disabled={busy || (manual && !controls.length)} onClick={() => review('locate')}>Locate comment in model</button>
    </div>}
    {location && <section aria-label="Native comment location">
      <p>{location.report.message}</p>
      <p>{location.report.controls.length} {location.report.registration_method === 'reviewer_points' ? 'reviewer control points' : 'shared control labels'}
        {location.report.max_held_out_error_page_units != null && ` · maximum held-out error ${location.report.max_held_out_error_page_units.toFixed(2)} page units`}</p>
      {location.report.controls.length > 0 && <details><summary>Registration controls</summary>
        <ul>{location.report.controls.map((c, index) => <li key={c.handle || index}>{c.handle ? c.label + ' · ' + c.handle : 'Pair ' + (index + 1)} · sheet ({c.page_xy.join(', ')}) · model ({c.model_xy.join(', ')}){c.held_out_error_page_units != null && ` · error ${c.held_out_error_page_units.toFixed(2)}`}</li>)}</ul>
      </details>}
      {location.report.duplicate_labels.length > 0 && <p>Duplicate labels excluded: {location.report.duplicate_labels.join(', ')}</p>}
      {location.report.model_corners && <p>Model corners ({location.report.model_unit}): {location.report.model_corners.map(
        ([x, y]) => `(${x.toFixed(2)}, ${y.toFixed(2)})`).join(' · ')}</p>}
      {location.report.model_corners && location.report.targets && <div>
        <p>{location.report.targets.length ? 'Geometry under this comment' : 'No supported geometry intersects this comment.'}</p>
        {location.report.unreadable_target_handles?.length > 0 && <p>Geometry could not be checked for handles {location.report.unreadable_target_handles.join(', ')}.</p>}
        {location.report.targets.map(target => <p key={target.handle}>
          {target.entity_type} {target.handle} · {target.layer} · {target.matched_by === 'stroke' ? 'stroke' : 'insertion point'}{target.label && ' · ' + target.label}{target.locked_layer && ' · locked layer'}
          <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => selectHandle(target.handle, true)}>Select {target.handle} from comment</button>
        </p>)}
      </div>}
      <button className="btn btn--ghost btn--sm" onClick={() => saveBlob(location.blob, stem + '-location.json')}>Save comment location</button>
    </section>}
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
        onClick={() => review('apply')}>Approve and download DXF</button>}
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
