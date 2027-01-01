import { useState } from 'react';
import { saveBlob } from '../lib/api';

function Measurement({ update, units }) {
  const degrees = update.measurement_unit === 'degrees';
  const format = value => Number(value.toPrecision(12)) + (degrees ? '°' : '');
  const label = update.labels.join(' ').replace(/%%c/gi, 'Ø');
  return (
    <div>
      {format(update.before)} → {format(update.after)}{degrees ? '' : ' ' + units} · Prints “{label}”
    </div>
  );
}

function DimensionGroup({ label, group, units }) {
  const [limit, setLimit] = useState(20);
  if (!group.length) return null;
  return (
    <details open={label === 'Affected'}>
      <summary>{label} ({group.length})</summary>
      {group.slice(0, limit).map(row => (
        <div key={row.handle} className="dimension-review__row">
          <div>
            <strong>{row.layout} · {row.kind} {row.handle} · {row.relation}</strong>
            <div className="text-secondary">
              {row.sources.length ? 'Sources ' + row.sources.join(', ') : 'No linked source'} · {row.style} · precision {row.precision ?? 'unknown'}
            </div>
            {row.associations?.flatMap(link => link.endpoints).filter(pick => pick.start_angle != null).map(pick => (
              <div key={pick.handle}>
                ARC {pick.handle} · {Number(pick.start_angle.toPrecision(10))}° to {Number(pick.end_angle.toPrecision(10))}° counterclockwise
              </div>
            ))}
            {row.associations?.flatMap(link => link.endpoints).filter(pick => pick.edge).map(pick => (
              <div key={pick.handle + '-' + pick.edge + '-' + pick.endpoint}>
                {pick.handle} edge {pick.edge} {pick.endpoint}
                {pick.start_vertex && ' (vertex ' + (pick.endpoint === 'start' ? pick.start_vertex : pick.end_vertex) + ')'}
              </div>
            ))}
          </div>
          <div>
            {row.update && <Measurement update={row.update} units={units} />}
            {row.review.filter(note => !row.update || !note.startsWith('Source will change.')).map(note => <div key={note}>{note}</div>)}
            {row.text && row.text !== '<>' && <div>Label “{row.text}”</div>}
          </div>
        </div>
      ))}
      {group.length > limit && (
        <button className="btn btn--ghost btn--sm" onClick={() => setLimit(limit + 20)}>
          Show more {label.toLowerCase()}
        </button>
      )}
    </details>
  );
}

export default function DimensionReview({ report, updates = [], blocked }) {
  if (!report) return null;
  const rows = report.dimensions;
  const byHandle = new Map(updates.map(update => [update.handle, update]));
  const changed = rows.filter(row => row.changed_sources.length)
    .map(row => ({ ...row, update: byHandle.get(row.handle) }));
  const exceptions = rows.filter(row => !row.changed_sources.length && row.review.length);
  const rest = rows.filter(row => !row.changed_sources.length && !row.review.length);
  const orphaned = report.unassigned_associations;
  const save = () => saveBlob(
    new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }),
    'dimension-review.json',
  );
  return (
    <section aria-label="Dimension dependencies" className="dimension-review text-sm">
      <div className="dimension-review__header">
        <strong>Dimensions · {changed.length} affected · {exceptions.length + orphaned.length} other checks</strong>
        <button className="btn btn--ghost btn--sm" onClick={save}>Save dimension review</button>
      </div>
      {(changed.length + exceptions.length + orphaned.length > 0) && (
        <p role="status">
          {blocked ? 'Edit blocked. The original dimensions are unchanged.'
            : updates.length ? 'Approval regenerates the affected dimensions. Check manual labels before issue.'
              : 'Check unresolved dimensions before issuing the drawing.'}
        </p>
      )}
      <DimensionGroup label="Affected" group={changed} units={report.units} />
      <DimensionGroup label="Needs review" group={exceptions} />
      <DimensionGroup label="Other links" group={rest} />
      {orphaned.length > 0 && <p>Unassigned associations {orphaned.join(', ')}</p>}
    </section>
  );
}

export function DimensionReceipt({ result }) {
  if (!result?.output_path || !result.dimension_updates?.length) return null;
  const { source_sha256, output_sha256, dimension_drivers: drivers, dimension_updates } = result;
  const receipt = { version: 1, source_sha256, output_sha256, drivers, dimension_updates };
  const save = () => saveBlob(
    new Blob([JSON.stringify(receipt, null, 2)], { type: 'application/json' }),
    'dimension-receipt.json',
  );
  return (
    <div className="dimension-review__header text-sm">
      <span>Verified dimensions {dimension_updates.map(update => update.handle).join(', ')}</span>
      <button className="btn btn--ghost btn--sm" onClick={save}>Save dimension receipt</button>
    </div>
  );
}
