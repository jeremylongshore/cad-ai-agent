import { useEffect, useRef, useState } from 'react';
import DxfViewerComponent from './DxfViewerComponent';

export default function RegistrationPoints({ drawing, frame, pageUrl, controls, busy, onChange }) {
  const sheet = useRef(null);
  const [url, setUrl] = useState(null);
  const [zoom, setZoom] = useState(1);
  const [page, setPage] = useState(['', '']);
  const [model, setModel] = useState(['', '']);
  const [error, setError] = useState('');
  useEffect(() => {
    const objectUrl = URL.createObjectURL(drawing);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [drawing]);
  function pickPage(event) {
    if (busy) return;
    const matrix = sheet.current?.getScreenCTM();
    if (!matrix) return;
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    if (x >= 0 && x <= frame.width && y >= 0 && y <= frame.height) setPage([String(x), String(y)]);
  }
  function add() {
    const p = page.map(Number), m = model.map(Number);
    if ([...page, ...model].some(v => !v.trim()) || [...p, ...m].some(v => !Number.isFinite(v))) {
      setError('Enter or pick both sheet and model coordinates.'); return;
    }
    if (p[0] < 0 || p[0] > frame.width || p[1] < 0 || p[1] > frame.height) {
      setError('The sheet point must be inside the displayed PDF crop.'); return;
    }
    onChange([...controls, { page: p, model: m }]);
    setPage(['', '']); setModel(['', '']); setError('');
  }
  function fields(label, pair, setter) {
    return <div className="pdf-ruler__inputs">{['X', 'Y'].map((axis, i) => <label key={axis}>{label} {axis}
      <input type="number" step="any" value={pair[i]} disabled={busy} onChange={e => setter(pair.map((v, j) => i === j ? e.target.value : v))} /></label>)}</div>;
  }
  const markers = controls.map(c => ({ revision: { x: c.model[0], y: c.model[1] } }));
  if (model.every(v => v.trim() && Number.isFinite(Number(v)))) markers.push({ revision: { x: Number(model[0]), y: Number(model[1]) } });
  return <section aria-label="Manual registration">
    <p>Pick the same landmark on the sheet and in the model, or enter its coordinates. Add at least four pairs around the comment.</p>
    <div className="registration-picks">
      <div>
        <div className="registration-sheet">
        <svg style={{ width: (100 * zoom) + '%', height: (100 * zoom) + '%' }} ref={sheet} viewBox={`0 0 ${frame.width} ${frame.height}`} role="img" aria-label="Pick a registration point on the PDF" onClick={pickPage}>
          <image href={pageUrl} width={frame.width} height={frame.height} />
          {[...controls.map(c => c.page), ...(page.every(v => v.trim() && Number.isFinite(Number(v))) ? [page.map(Number)] : [])].map(([x,y], i) =>
            <circle key={i} cx={x} cy={y} r={Math.max(frame.width, frame.height) / 120} className="pdf-ruler__point"><title>Pair {i + 1}</title></circle>)}
        </svg>
        </div>
        <label>Sheet zoom <select value={zoom} onChange={e => setZoom(Number(e.target.value))}>
          <option value={1}>Fit</option><option value={2}>2×</option><option value={4}>4×</option>
        </select></label>
        {fields('Sheet', page, setPage)}
      </div>
      <div>
        {url && <DxfViewerComponent dxfUrl={url} pickingMode={!busy} controlPoints={markers} controlSide="revision"
          onPointClick={({ x, y }) => setModel([String(x), String(y)])} />}
        {fields('Model', model, setModel)}
      </div>
    </div>
    <button className="btn btn--ghost btn--sm" disabled={busy} onClick={add}>Add point pair</button>
    {error && <p role="alert">{error}</p>}
    {controls.length > 0 && <ol>{controls.map((c, i) => <li key={i}>Sheet ({c.page.join(', ')}) · model ({c.model.join(', ')})
      <button className="btn btn--ghost btn--sm" disabled={busy} aria-label={`Remove pair ${i + 1}`} onClick={() => onChange(controls.filter((_, j) => j !== i))}>Remove</button></li>)}</ol>}
  </section>;
}
