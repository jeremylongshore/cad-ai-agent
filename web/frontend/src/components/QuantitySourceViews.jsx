import { useState } from 'react';

export default function QuantitySourceViews({ row, schedule, load }) {
  const [open, setOpen] = useState(false);
  const [views, setViews] = useState(null);
  const [side, setSide] = useState('before');
  const [zoomed, setZoomed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const label = side === 'before' ? 'Before' : 'After';

  async function show() {
    setOpen(true);
    if (views || loading) return;
    setLoading(true);
    setError('');
    try {
      setViews(await load());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="quantity-sources" aria-label="Source drawings">
      <button type="button" className="btn btn--ghost btn--sm" aria-expanded={open}
        onClick={() => open ? setOpen(false) : show()}>
        {open ? 'Hide source drawings' : 'Inspect source drawings'}
      </button>
      {open && <>
        {loading && <p role="status">Drawing source highlights…</p>}
        {error && <div><p role="alert">{error}</p><button type="button" className="btn btn--ghost btn--sm" onClick={show}>Retry source drawings</button></div>}
        {views && <>
          <div className="quantity-sources__controls">
            <div role="group" aria-label="Source drawing">
              {['before', 'after'].map(value => (
                <button type="button" key={value} aria-pressed={side === value}
                  className={`btn btn--sm btn--${side === value ? 'primary' : 'ghost'}`} onClick={() => setSide(value)}>
                  {value === 'before' ? 'Before' : 'After'}
                </button>
              ))}
            </div>
            <button type="button" className="btn btn--ghost btn--sm" aria-pressed={zoomed} onClick={() => setZoomed(!zoomed)}>
              {zoomed ? 'Fit drawing' : 'View actual size'}
            </button>
          </div>
          <figure>
            <figcaption><strong>{label} · {schedule[side].filename}</strong>
              <span>{views[side].location}</span>
              {views[side].handles.length > 0 && <details><summary>Contributing and unmeasured source handles ({views[side].handles.length})</summary>{views[side].handles.join(', ')}</details>}
            </figcaption>
            <div key={side} className="quantity-sources__drawing" role="region" aria-label={`${label} drawing view`} tabIndex={zoomed ? 0 : undefined}>
              <img className={zoomed ? 'quantity-sources__actual' : ''} src={'data:image/png;base64,' + views[side].png_base64}
                alt={`${label} model-space view of ${row.scope} in ${schedule[side].filename}. ${views[side].handles.length ? 'Source geometry in red against gray drawing context.' : 'No source handles on this side.'}`} />
            </div>
          </figure>
        </>}
      </>}
    </section>
  );
}
