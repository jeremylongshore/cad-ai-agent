import { useState } from 'react';
import { saveBlob } from '../lib/api';

const number = value => Number(value.toPrecision(8)).toString();
const length = row => row?.length == null ? 'Unmeasured' : number(row.length);
const position = point => point.map(number).join(', ');

function pathKey(row) {
  const cells = row.source.instance_path.map(({ handle, row, column }) => [handle, row, column]);
  return JSON.stringify([row.owner, cells, row.source.handle]);
}

function Plan({ rows, focus, counterpart, all }) {
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  const selected = [focus, counterpart].filter(path => path?.points.length);
  for (const row of selected.length ? selected : all) {
    for (const [x, y] of row.points) {
      minX = Math.min(x, minX);
      maxX = Math.max(x, maxX);
      minY = Math.min(y, minY);
      maxY = Math.max(y, maxY);
    }
  }
  if (!Number.isFinite(minX)) return <p>No measurable paths on this layout.</p>;
  const width = maxX - minX;
  const height = maxY - minY;
  const pad = (Math.max(width, height) || 1) * 0.1;
  const bounds = [minX - pad, -maxY - pad, width + 2 * pad, height + 2 * pad];
  return <svg className="xref-plan" role="img" aria-label="Placed paths in plan view"
    viewBox={bounds.join(' ')}>
    {counterpart?.points.length > 0 &&
      <polyline className="xref-counterpart" fill="none" stroke="#c0d1e7" strokeDasharray="6 4"
        vectorEffect="non-scaling-stroke" strokeWidth="2"
        points={counterpart.points.map(([x, y]) => x + ',' + -y).join(' ')} />}
    {rows.map((row, index) => row.points.length > 0 &&
      <polyline key={index} fill="none" strokeLinecap="round" strokeLinejoin="round"
        opacity={selected.length && focus !== row ? 0.25 : 1}
        vectorEffect="non-scaling-stroke" strokeWidth={focus === row ? 4 : 2}
        stroke={focus === row ? '#ffd065' : row.source.instance_path.length ? '#59d7cd' : '#e3edf9'}
        points={row.points.map(([x, y]) => x + ',' + -y).join(' ')}>
        <title>{row.owner} · {row.source.handle} · {length(row)}</title>
      </polyline>)}
  </svg>;
}

function Evidence({ path, unit }) {
  const { source, points } = path;
  return <div className="xref-evidence">
    <strong>{path.owner} · {path.entity} · {length(path)} {path.length != null && unit}</strong>
    <div>Layer {path.layer} · handle {source.handle} · {source.layout}</div>
    {source.instance_path.length > 0 && <div>Inserts {source.instance_path.map(cell =>
      cell.handle + '[' + cell.row + ',' + cell.column + ']').join(' → ')}</div>}
    {points.length > 0 ? <div>XYZ · {position(points[0])} → {position(points.at(-1))}</div> :
      <div>Unsupported or invalid path. Excluded from the subtotal.</div>}
    <details><summary>Source SHA-256</summary><code>{source.source_sha256}</code></details>
  </div>;
}

function LayoutReview({ report, name }) {
  const [side, setSide] = useState('original');
  const [selection, setSelection] = useState(null);
  const [limit, setLimit] = useState(50);
  const [search, setSearch] = useState('');
  const original = report.original.layouts.find(l => l.layout === name);
  const revision = report.revision?.layouts.find(l => l.layout === name);
  const delta = report.changes.find(l => l.layout === name);
  const current = side === 'revision' ? revision : original;
  const unit = (original || revision).unit;
  const changes = delta?.paths || [];
  const before = original?.paths || [];
  const after = revision?.paths || [];
  const rows = current?.paths || [];
  const focus = rows[side === 'original' ? selection?.before : selection?.after];
  const counterpart = side === 'original' ? after[selection?.after] : before[selection?.before];
  const query = search.trim().toLowerCase();
  const matches = path => path && [path.layer, path.owner, path.source.handle, path.entity]
    .some(text => text.toLowerCase().includes(query));
  const filtered = rows.map((path, i) => ({ path, i })).filter(({ path }) => matches(path));
  const relevant = changes.filter(c => matches(before[c.before]) || matches(after[c.after]));
  const incomplete = original?.complete === false || revision?.complete === false;
  function select(change) {
    setSelection(change);
    setSide(change.after == null ? 'original' : 'revision');
  }
  function selectRow(path, index) {
    const change = changes.find(c => (side === 'original' ? c.before : c.after) === index);
    if (change) return setSelection(change);
    const key = pathKey(path);
    const other = (side === 'original' ? after : before).findIndex(row => pathKey(row) === key);
    setSelection(side === 'original' ? { before: index, after: other } : { before: other, after: index });
  }
  return <>
    <div className={'xref-summary' + (incomplete ? ' xref-summary--incomplete' : '')} role="status">
      <h4>{incomplete ? 'Incomplete path totals' : 'Measured paths'} · {name}</h4>
      {incomplete && <p>Only measured subtotals are shown. Check unresolved links, drawing units and unmeasured paths.</p>}
      <div>Original · {original ? number(original.measured_length) + ' ' + unit : 'Layout absent'}</div>
      {delta && <>
        <div>Revision · {revision ? number(revision.measured_length) + ' ' + unit : 'Layout absent'}</div>
        <strong>{delta.length_delta == null ? 'Change withheld' :
          'Length change ' + (delta.length_delta > 0 ? '+' : '') + number(delta.length_delta) + ' ' + unit}</strong>
      </>}
    </div>
    <div className="xref-actions">
      {delta && ['original', 'revision'].map(version =>
        <button type="button" key={version} className="btn btn--secondary btn--sm"
          onClick={() => { setSide(version); setLimit(50); }}
          aria-pressed={side === version}>{version === 'original' ? 'Original' : 'Revision'}</button>)}
      <button type="button" className="btn btn--ghost btn--sm" disabled={!selection}
        onClick={() => setSelection(null)}>Fit all paths</button>
    </div>
    <Plan rows={rows} focus={focus} counterpart={counterpart} all={[...before, ...after]} />
    {counterpart?.points.length > 0 && <div className="xref-key">
      <span>{side === 'original' ? 'Original' : 'Revision'}</span>
      <span>{side === 'original' ? 'Revision' : 'Original'} · same scale</span>
    </div>}
    {focus ? <Evidence path={focus} unit={unit} /> : selection ?
      <p>No corresponding path on this side.</p> :
      <p>Linked paths in teal · Host paths in white · Read-only XY view with XYZ lengths</p>}
    {current && <details><summary>{rows.length} paths · Length by source layer</summary>
      {Object.entries(current.layer_lengths).map(([layer, value]) =>
        <div key={layer}>{layer} · {number(value)} {unit}</div>)}
      {Object.keys(current.annotations).length > 0 &&
        <p>Outside path scope · {Object.entries(current.annotations).map(([kind, n]) => n + ' ' + kind).join(', ')}</p>}
    </details>}
    <label>Find by file, layer, handle or type
      <input type="search" value={search} onChange={e => { setSearch(e.target.value); setLimit(50); }} />
    </label>
    {delta && <>
      <h4>Path changes ({relevant.length})</h4>
      {relevant.slice(0, limit).map((change, i) => {
        const a = before[change.before], b = after[change.after];
        return <button type="button" className="xref-row" key={i} aria-pressed={change === selection}
          onClick={() => select(change)}>
          {change.status} · {(b || a).owner} · {a ? length(a) : '—'} → {b ? length(b) : '—'} {unit}
        </button>;
      })}
    </>}
    <h4>{side === 'original' ? 'Original' : 'Revision'} paths ({filtered.length})</h4>
    {filtered.slice(0, limit).map(({ path, i }) =>
      <button key={i} type="button" className="xref-row" aria-pressed={focus === path}
        onClick={() => selectRow(path, i)}>
        {path.owner} · {path.source.handle} · {path.entity} · {length(path)} {path.length != null && unit}
      </button>)}
    {Math.max(filtered.length, relevant.length) > limit &&
      <button type="button" className="btn btn--secondary" onClick={() => setLimit(limit + 50)}>Show more</button>}
  </>;
}

export default function ReferenceGeometry({ report, file }) {
  const layouts = [...new Set([...report.original.layouts, ...(report.revision?.layouts || [])].map(l => l.layout))];
  const [name, setName] = useState(layouts[0]);
  return <section>
    <h3>Drawing set geometry</h3>
    {!report.complete && <p role="alert">Incomplete set. Check each layout before using quantities.</p>}
    {report.revision && <p>Changed source files · {report.changed_sources.join(', ') || 'None'}</p>}
    <label>Host layout
      <select value={name} onChange={e => setName(e.target.value)}>
        {layouts.map(l => <option key={l}>{l}</option>)}
      </select>
    </label>
    <LayoutReview key={name} name={name} report={report} />
    <p>Reports contain original file paths. Check them before sharing.</p>
    <button type="button" className="btn btn--primary"
      onClick={() => saveBlob(file, 'drawing-paths.json')}>Download geometry report</button>
  </section>;
}
