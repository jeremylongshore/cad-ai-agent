import { useEffect, useRef, useState } from 'react';
import { loadPdfPage, reviewPdfMeasurement, saveBlob, submitPdfEvidence } from '../lib/api';
import { RouteControls, RouteResult, useRouteTrace } from './PdfRoute';
import PdfMarkups from './PdfMarkups';
import PdfLabelReview from './PdfLabelReview';
import './PdfSource.css';

const confirmLabel = { scale: 'Confirm scale', length: 'Calculate length', path: 'Calculate route', area: 'Calculate area' };
const unitLabel = { scale: 'Reference unit', length: 'Length unit', path: 'Route unit', area: 'Area unit' };
const units = ['ft', 'in', 'yd', 'mm', 'cm', 'm'];
const instructions = {
  scale: ['Select one corner of the detail viewport.', 'Select the opposite viewport corner.', 'Select the start of the printed reference dimension.', 'Select the end of the printed reference dimension.'],
  label: ['Select one corner of the printed sheet number or title.', 'Select the opposite corner around the text.'],
  length: ['Select the start of the length.', 'Select the end of the length.'],
};

function saveEvidence(value, filename) {
  saveBlob(new Blob([JSON.stringify(value, null, 2) + '\n'], { type: 'application/json' }), filename);
}

function UnitSelect({ value, onChange, label, disabled }) {
  return <label>{label} <select aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
    {units.map(unit => <option key={unit}>{unit}</option>)}
  </select></label>;
}

function ringName(index) {
  return index === 0 ? 'Perimeter' : `Opening ${index}`;
}

function areaLabel(value, unit) {
  return `${Number(value.toPrecision(8))} ${unit.replace(/2$/, '²')}`;
}

function AreaOutlines({ rings, active }) {
  return rings.map((ring, index) => {
    const coords = ring.map(point => point.join(',')).join(' ');
    const className = 'pdf-ruler__outline' + (index ? ' is-opening' : '') + (index === active ? ' is-active' : '');
    return ring.length >= 3
      ? <polygon key={index} className={className} points={coords} />
      : <polyline key={index} className={className} points={coords} />;
  });
}

function AreaResult({ result }) {
  return <div className="pdf-ruler__area-result">
    <strong role="status">{areaLabel(result.physical_area, result.unit)} net</strong>
    <span>{areaLabel(result.gross_area, result.unit)} gross</span>
    <span>{areaLabel(result.deducted_area, result.unit)} deducted</span>
    {!!result.openings.length && <ul aria-label="Opening deductions">{result.openings.map((opening, index) =>
      <li key={index}>{ringName(index + 1)} · {areaLabel(opening.physical_area, result.unit)}</li>)}</ul>}
  </div>;
}

function Sheet({ sessionId, frame, url, rotation, calibration, setCalibration, initialReview, onReviewed }) {
  const [mode, setMode] = useState(null);
  const [showMarkups, setShowMarkups] = useState(false);
  const [redlineSetup, setRedlineSetup] = useState({ drawing: null, manual: false, controls: [] });
  const [highlight, setHighlight] = useState(null);
  const [actualSize, setActualSize] = useState(false);
  const [fixedPoints, setFixedPoints] = useState([]);
  const [rings, setRings] = useState(() => initialReview?.openings
    ? [initialReview.vertices, ...initialReview.openings.map(opening => opening.vertices)] : [[]]);
  const [ringIndex, setRingIndex] = useState(0);
  const labelMode = mode === 'label';
  const areaMode = mode === 'area';
  const pathMode = mode === 'path';
  const [route, dispatchRoute] = useRouteTrace(initialReview?.segment_lengths ? initialReview.vertices : []);
  const linearPoints = pathMode ? route.vertices : fixedPoints;
  const points = areaMode ? rings[ringIndex] : linearPoints;
  const [reference, setReference] = useState('');
  const [unit, setUnit] = useState(initialReview?.unit.replace(/2$/, '') || 'ft');
  const [xy, setXY] = useState(['', '']);
  const [result, setResult] = useState(initialReview);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const group = useRef(null);
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const { width, height, page } = frame;
  const swapped = rotation === 90 || rotation === 270;
  const transform = { 0: '', 90: `translate(${height} 0) rotate(90)`, 180: `translate(${width} ${height}) rotate(180)`, 270: `translate(0 ${width}) rotate(270)` }[rotation];
  const renderScale = Math.min(150 / 72, 4096 / Math.max(width, height));
  const viewWidth = swapped ? height : width;
  const viewHeight = swapped ? width : height;
  const steps = instructions[mode] || [];
  const picking = !busy && (areaMode || pathMode || points.length < steps.length);
  const linearReady = pathMode ? points.length >= 2 && route.action === 'append' : points.length === steps.length;
  const ready = areaMode ? rings.every(ring => ring.length >= 3) : linearReady;
  let prompt = steps[points.length];
  if (areaMode) prompt = `Select successive corners of the ${ringName(ringIndex).toLowerCase()}. The outline closes automatically.`;
  if (pathMode) {
    prompt = points.length ? 'Select the next bend or endpoint.' : 'Select the start of the run.';
    if (route.action === 'replace') prompt = `Pick the new position for point ${route.index + 1}.`;
    if (route.action === 'insert') prompt = `Pick a bend after point ${route.index + 1}.`;
  }
  const scales = calibration?.viewports.filter(record => record.frame.page === page) || [];
  const basename = `pdf-${frame.source_sha256.slice(0, 12)}`;

  function start(next) {
    setMode(next);
    setFixedPoints([]);
    dispatchRoute({ type: 'reset' });
    setRings([[]]);
    setRingIndex(0);
    setResult(null);
    setError('');
    setXY(['', '']);
    if (next === 'scale') setReference('');
  }
  function setPoints(next) {
    if (areaMode) {
      setRings(rings.map((ring, index) => index === ringIndex ? next : ring));
    } else {
      setFixedPoints(next);
    }
  }
  function selectRing(index) {
    setRingIndex(index);
    setXY(['', '']);
    setError('');
  }
  function addPoint(x, y) {
    if (!picking) return;
    if (!(x >= 0 && x <= width && y >= 0 && y <= height)) {
      setError('Choose a point inside the displayed page.'); return;
    }
    if (labelMode && points.length && (x === points[0][0] || y === points[0][1])) {
      setError('Choose a second corner that gives the label both width and height.'); return;
    }
    setError(''); setXY(['', '']);
    if (pathMode) dispatchRoute({ type: 'point', point: [x, y] });
    else setPoints([...points, [x, y]]);
  }
  function removeViewport(record) {
    const remaining = calibration.viewports.filter(item => item !== record);
    setCalibration(remaining.length ? { ...calibration, viewports: remaining } : null);
    start(null);
  }
  function pick(event) {
    if (!picking || !group.current) return;
    const matrix = group.current.getScreenCTM();
    if (!matrix) return;
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    addPoint(x, y);
  }
  async function submit(operation, getData) {
    setBusy(true); setError('');
    try {
      const value = await submitPdfEvidence(operation, { session_id: sessionId, frame, ...await getData() });
      if (!live.current) return;
      if (operation === 'calibration') {
        setCalibration(value);
        start(null);
      } else {
        setResult(value); setMode(null); setFixedPoints([]);
      }
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }
  async function openMeasurement(file) {
    setBusy(true); setError(''); setResult(null);
    try {
      const report = await reviewPdfMeasurement(sessionId, calibration, await file.text());
      if (live.current) onReviewed(report);
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }
  async function saveMarkedPdf() {
    setBusy(true); setError('');
    try {
      const file = await reviewPdfMeasurement(sessionId, calibration, JSON.stringify(result), true);
      if (live.current) saveBlob(file, basename + '-page-' + page + '-review.pdf');
    } catch (err) {
      if (live.current) setError(err.message);
    } finally {
      if (live.current) setBusy(false);
    }
  }
  function confirm() {
    if (pathMode) {
      return submit('path', () => ({ calibration_json: JSON.stringify(calibration), vertices: points, unit }));
    }
    if (areaMode) {
      return submit('area', () => ({
        calibration_json: JSON.stringify(calibration), vertices: rings[0], openings: rings.slice(1), unit,
      }));
    }
    if (mode === 'length') {
      return submit('length', () => ({ calibration_json: JSON.stringify(calibration), line: points, unit }));
    }
    const [[x1, y1], [x2, y2], a, b] = points;
    const record = { frame, viewport: [Math.min(x1,x2), Math.min(y1,y2), Math.max(x1,x2), Math.max(y1,y2)],
      reference: [a,b], distance: reference.trim(), unit };
    return submit('calibration', () => ({ calibration_json: JSON.stringify({
      schema_version: 1, viewports: [...(calibration?.viewports || []), record],
    }) }));
  }
  const viewport = (mode === 'scale' || labelMode) && points.length >= 2 ? points.slice(0,2) : null;
  const line = mode === 'scale' ? points.slice(2) : result?.line || points;
  const areaRings = areaMode ? rings : result?.openings && [result.vertices, ...result.openings.map(opening => opening.vertices)];
  const routeVertices = pathMode ? route.vertices : result?.segment_lengths && result.vertices;
  let resultType = 'length';
  if (areaRings) resultType = 'area';
  if (routeVertices) resultType = 'path';
  return <>
    <div className="pdf-ruler__actions">
      <button className="btn btn--ghost btn--sm" aria-pressed={actualSize} onClick={() => setActualSize(!actualSize)}>
        {actualSize ? 'Fit page' : 'View actual size'}
      </button>
      <button className="btn btn--ghost btn--sm" disabled={busy || !!mode} onClick={() => start('scale')}>Calibrate viewport</button>
      <button className="btn btn--ghost btn--sm" disabled={busy || !!mode || !scales.length} onClick={() => start('length')}>Measure length</button>
      <button className="btn btn--ghost btn--sm" disabled={busy || !!mode || !scales.length} onClick={() => start('path')}>Measure route</button>
      <button className="btn btn--ghost btn--sm" disabled={busy || !!mode || !scales.length} onClick={() => start('area')}>Measure area</button>
      <button className="btn btn--ghost btn--sm" disabled={busy || !!mode} onClick={() => start('label')}>Review sheet label</button>
      <button className="btn btn--ghost btn--sm" aria-expanded={showMarkups} onClick={() => {
        setShowMarkups(!showMarkups); setHighlight(null);
      }}>Review markups</button>
      <label className="pdf-ruler__file">Open calibration
        <input type="file" accept=".json,application/json" disabled={busy || !!mode} onChange={event => {
          const file = event.target.files[0]; event.target.value = '';
          if (file) submit('calibration', async () => ({ calibration_json: await file.text() }));
        }} />
      </label>
      <label className="pdf-ruler__file" title={calibration ? undefined : 'Open a calibration before reviewing a saved measurement.'}>Open measurement
        <input type="file" accept=".json,application/json" disabled={busy || !!mode || !calibration} onChange={event => {
          const file = event.target.files[0]; event.target.value = '';
          if (file) openMeasurement(file);
        }} />
      </label>
      {calibration && <button className="btn btn--ghost btn--sm" disabled={busy || !!mode} onClick={() => saveEvidence(calibration, basename + '-calibration.json')}>Save calibration</button>}
      {scales.length ? <details className="pdf-ruler__scales">
        <summary>{scales.length} calibrated {scales.length === 1 ? 'viewport' : 'viewports'} on this page</summary>
        <ul>{scales.map((record, index) => <li key={index}>
          {record.distance} {record.unit} · reference {record.reference.map(point => `(${point.map(n => Number(n.toFixed(2))).join(', ')})`).join(' to ')}
          <button className="btn btn--ghost btn--sm" disabled={busy || !!mode} onClick={() => removeViewport(record)}>Remove viewport</button>
        </li>)}</ul>
      </details> : <span>Page has no calibrated viewport</span>}
    </div>
    {mode && <div className="pdf-ruler__inputs">
      {pathMode && <RouteControls draft={route} disabled={busy} dispatch={event => {
        setXY(['', '']); setError(''); dispatchRoute(event);
      }} />}
      {areaMode && <>
        <label>Outline <select aria-label="Outline" value={ringIndex} disabled={busy} onChange={event => selectRing(Number(event.target.value))}>
          {rings.map((ring, index) => <option key={index} value={index}>{ringName(index)} · {ring.length} points</option>)}
        </select></label>
        <button className="btn btn--ghost btn--sm" disabled={busy || !ready} onClick={() => {
          setRings([...rings, []]); selectRing(rings.length);
        }}>Add opening</button>
        {ringIndex > 0 && <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => {
          setRings(rings.filter((_, index) => index !== ringIndex)); selectRing(ringIndex - 1);
        }}>Remove opening</button>}
      </>}
      {picking && <form onSubmit={event => { event.preventDefault(); addPoint(Number(xy[0]), Number(xy[1])); }}>
        <span role="status">{prompt}</span>
        {['X','Y'].map((axis, i) => <label key={axis}>Page {axis} <input type="number" required step="any" min="0" max={i ? height : width} value={xy[i]}
          onChange={e => setXY(xy.map((v,j) => j === i ? e.target.value : v))} /></label>)}
        <button className="btn btn--ghost btn--sm">Add point</button>
      </form>}
      {points.length > 0 && <output aria-label="Picked PDF coordinates">{points.map(([x,y]) => `(${Number(x.toFixed(2))}, ${Number(y.toFixed(2))})`).join(' · ')}</output>}
      {!pathMode && points.length > 0 && <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => { setPoints(points.slice(0,-1)); setError(''); }}>Undo point</button>}
      {mode === 'scale' && <label>Known distance <input type="text" placeholder="2 400 mm or 12′-6 1/2″" value={reference} disabled={busy} onChange={e => setReference(e.target.value)} /></label>}
      {labelMode && ready && <PdfLabelReview sessionId={sessionId} frame={frame} points={points}
        busy={busy} setBusy={setBusy} save={label => saveEvidence(label, basename + '-page-' + page + '-' + label.field + '.json')} />}
      {!labelMode && <><UnitSelect label={unitLabel[mode]} value={unit} onChange={setUnit} disabled={busy} />
      <button className="btn btn--primary btn--sm" disabled={busy || !ready || (mode === 'scale' && !reference.trim())} onClick={confirm}>
        {confirmLabel[mode]}
      </button></>}
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => start(null)}>Cancel</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {result && <div className="pdf-ruler__actions">
      {result === initialReview && <span role="status">Verified saved measurement · Page {page}</span>}
      {resultType === 'area' && <AreaResult result={result} />}
      {resultType === 'length' && <strong role="status">{Number(result.physical_length.toPrecision(8))} {result.unit}</strong>}
      {resultType === 'path' && <>
        <RouteResult result={result} />
        <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => {
          setMode('path'); setResult(null); setError('');
        }}>Edit route</button>
      </>}
      {areaRings && <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => {
        setMode('area'); setResult(null); selectRing(0);
      }}>Edit outlines</button>}
      <button className="btn btn--ghost btn--sm" onClick={() => saveEvidence(result, basename + '-page-' + page + '-' + resultType + '.json')}>Save measurement</button>
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={saveMarkedPdf}>Save marked PDF</button>
    </div>}
    {showMarkups && <PdfMarkups sessionId={sessionId} frame={frame} pageUrl={url} setup={redlineSetup} setSetup={setRedlineSetup} selected={highlight} onSelect={setHighlight}
      onSave={list => saveEvidence(list, basename + '-page-' + page + '-markups.json')} />}
    <div className="pdf-ruler__canvas" role="region" aria-label="PDF drawing view" tabIndex={actualSize ? 0 : undefined}>
    <svg style={actualSize ? { width: Math.ceil(viewWidth * renderScale), height: Math.ceil(viewHeight * renderScale) } : undefined} className={'pdf-ruler__sheet' + (picking ? ' is-picking' : '')} viewBox={`0 0 ${viewWidth} ${viewHeight}`}
      role="img" aria-label={`Original PDF page ${page} drawing preview`} onClick={pick}>
      <g ref={group} transform={transform || undefined}>
        <image href={url} width={width} height={height} preserveAspectRatio="none" />
        {scales.map((r,i) => <rect key={i} className="pdf-ruler__viewport" x={r.viewport[0]} y={r.viewport[1]} width={r.viewport[2]-r.viewport[0]} height={r.viewport[3]-r.viewport[1]} />)}
        {scales.map((r,i) => <line key={i} className="pdf-ruler__reference" x1={r.reference[0][0]} y1={r.reference[0][1]} x2={r.reference[1][0]} y2={r.reference[1][1]} />)}
        {viewport && <rect className="pdf-ruler__viewport" x={Math.min(viewport[0][0],viewport[1][0])} y={Math.min(viewport[0][1],viewport[1][1])} width={Math.abs(viewport[0][0]-viewport[1][0])} height={Math.abs(viewport[0][1]-viewport[1][1])} />}
        {areaRings && <AreaOutlines rings={areaRings} active={areaMode ? ringIndex : null} />}
        {routeVertices && <polyline className="pdf-ruler__line" fill="none" points={routeVertices.map(point => point.join(',')).join(' ')} />}
        {!labelMode && !routeVertices && !areaRings && line.length === 2 && <line className="pdf-ruler__line" x1={line[0][0]} y1={line[0][1]} x2={line[1][0]} y2={line[1][1]} />}
        {(routeVertices || result?.line || points).map(([x,y],i) => <circle key={i} cx={x} cy={y} r={Math.max(width,height)/170} className={pathMode && route.action !== 'append' && i === route.index ? 'pdf-ruler__point is-selected' : 'pdf-ruler__point'} />)}
        {highlight && <rect className="pdf-ruler__markup-region" aria-label="Selected markup" x={highlight.region[0]} y={highlight.region[1]}
          width={highlight.region[2]-highlight.region[0]} height={highlight.region[3]-highlight.region[1]} />}
      </g>
    </svg>
    </div>
  </>;
}

export default function PdfSource({ sessionId, fileInfo, firstUrl, rotation, hidden }) {
  const [page, setPage] = useState(1);
  const [review, setReview] = useState(null);
  const [count, setCount] = useState(fileInfo.pdf_page_count || 1);
  const [loaded, setLoaded] = useState(null);
  const [failed, setFailed] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [calibration, setCalibration] = useState(null);
  const firstFrame = fileInfo.pdf_first_frame;
  const cached = page === 1 && firstFrame && firstUrl;
  useEffect(() => {
    if (cached) return;
    let live = true, url;
    loadPdfPage(sessionId, page).then(data => {
      if (!live) return;
      url = URL.createObjectURL(data.blob);
      setLoaded({ page, frame: data.frame, url }); setCount(data.count);
    }).catch(err => { if (live) setFailed({page, message:err.message}); });
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [sessionId, page, cached, attempt]);
  const current = cached ? { frame:firstFrame, url:firstUrl } : loaded?.page === page && loaded;
  function go(next) { setReview(null); setLoaded(null); setFailed(null); setPage(next); }
  function showReview(value) {
    if (value.frame.page !== page) go(value.frame.page);
    setReview(previous => ({ number: (previous?.number || 0) + 1, value }));
  }
  const reviewedFrame = review?.value.frame;
  const frameChanged = current && reviewedFrame && ['source_sha256', 'coordinate_frame', 'page', 'width', 'height']
    .some(field => reviewedFrame[field] !== current.frame[field]);
  return <section className="pdf-ruler" hidden={hidden} aria-label="PDF source">
    <nav aria-label="PDF pages">
      <button className="btn btn--ghost btn--sm" disabled={page<=1} onClick={() => go(page-1)}>Previous page</button>
      <label>Page <select aria-label="PDF page number" value={page} onChange={e => go(Number(e.target.value))}>
        {Array.from({length:count},(_,i) => <option key={i} value={i+1}>{i+1}</option>)}
      </select> of {count}</label>
      <button className="btn btn--ghost btn--sm" disabled={page>=count} onClick={() => go(page+1)}>Next page</button>
    </nav>
    {frameChanged ? <p role="alert">The displayed PDF changed after verification. Reopen the source to review this measurement.</p>
      : current ? <Sheet key={[sessionId, current.frame.source_sha256, page, review?.number || 0].join('/')} initialReview={review?.value || null} onReviewed={showReview} sessionId={sessionId} frame={current.frame} url={current.url} rotation={rotation} calibration={calibration} setCalibration={setCalibration} />
      : failed?.page === page ? <div><p role="alert">{failed.message}</p><button className="btn btn--ghost" onClick={() => {setFailed(null); setAttempt(attempt+1);}}>Retry page</button></div>
      : <p role="status">Loading PDF page {page}…</p>}
  </section>;
}
