import { useState } from 'react';
import { saveBlob } from '../lib/api';

function DimensionGroup({ label, group }) {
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
          </div>
          <div>
            {row.review.map(note => <div key={note}>{note}</div>)}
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

export default function DimensionReview({ report }) {
  if (!report) return null;
  const rows = report.dimensions;
  const changed = rows.filter(row => row.changed_sources.length);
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
          Applying this edit leaves dimension graphics unchanged. Check the labels before issuing the drawing.
        </p>
      )}
      <DimensionGroup label="Affected" group={changed} />
      <DimensionGroup label="Needs review" group={exceptions} />
      <DimensionGroup label="Other links" group={rest} />
      {orphaned.length > 0 && <p>Unassigned associations {orphaned.join(', ')}</p>}
    </section>
  );
}
