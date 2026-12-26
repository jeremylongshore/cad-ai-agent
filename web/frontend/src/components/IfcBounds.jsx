import { useId } from 'react';

export const metric = n => Number(n.toPrecision(9)).toString();
export const coordinates = p => p.map(metric).join(', ');

// Orthographic views of the two mesh envelopes. The solid worker supplies
// the witnesses independently, including clearance witnesses outside either box.
function Projection({ title, axes, boxes, witnesses }) {
  const grid = useId();
  const points = [...boxes.flatMap(box => box || []), ...witnesses];
  const [x, y] = axes;
  const range = axis => {
    const values = points.map(p => p[axis]);
    const min = Math.min(...values);
    const max = Math.max(...values);
    return [(min + max) / 2, max - min];
  };
  const [cx, width] = range(x);
  const [cy, height] = range(y);
  const scale = Math.min(332 / Math.max(width, 1e-8), 136 / Math.max(height, 1e-8));
  const px = p => 180 + (p[x] - cx) * scale;
  const py = p => 98 - (p[y] - cy) * scale;
  return <svg className="ifc-projection" viewBox="0 0 360 184" role="img" aria-label={title}>
    <defs><pattern id={grid} width="18" height="18" patternUnits="userSpaceOnUse">
      <path d="M18 0H0V18" fill="none" stroke="currentColor" opacity=".14" />
    </pattern></defs>
    <rect width="360" height="184" fill={'url(#' + grid + ')'} />
    <text x="12" y="17">{title}</text>
    {boxes.map((box, i) => box && <rect key={i} className={i ? 'ifc-moving' : 'ifc-fixed'}
      x={px(box[0])} y={py(box[1])} width={Math.max(1, px(box[1]) - px(box[0]))}
      height={Math.max(1, py(box[0]) - py(box[1]))} strokeWidth="2" fillOpacity=".22" />)}
    {witnesses.length === 2 && <g stroke="currentColor" strokeWidth="1.5">
      <line x1={px(witnesses[0])} y1={py(witnesses[0])}
        x2={px(witnesses[1])} y2={py(witnesses[1])} />
      {witnesses.map((p, i) => <path key={i} transform={'translate(' + px(p) + ' ' + py(p) + ')'}
        d="M-7 0H7M0 -7V7" />)}
    </g>}
  </svg>;
}

export default function IfcBounds({ sources, witnesses = [] }) {
  const boxes = sources.map(item => item?.bounds_m);
  if (!boxes.some(Boolean)) return null;
  return <figure className="ifc-bounds">
    <Projection axes={[0, 1]} title="Plan · X / Y" boxes={boxes} witnesses={witnesses} />
    <Projection axes={[0, 2]} title="Elevation · X / Z" boxes={boxes} witnesses={witnesses} />
    <figcaption>Mesh bounds in reference metres · <span>Reference</span> · <span>Moving</span>
      {witnesses.length > 0 && ' · + Measured witnesses'}
    </figcaption>
  </figure>;
}
