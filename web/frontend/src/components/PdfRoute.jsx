import { useReducer } from 'react';

const newRoute = { vertices: [], history: [], action: 'append', index: 0 };

function changeVertices(draft, index, count, added) {
  const vertices = [...draft.vertices];
  const removed = vertices.splice(index, count, ...added);
  return {
    ...newRoute,
    vertices,
    history: [...draft.history, { index, count: added.length, removed }],
  };
}

function editRoute(draft, event) {
  switch (event.type) {
    case 'reset':
      return newRoute;
    case 'action':
      return { ...draft, action: event.action };
    case 'select':
      return { ...draft, index: event.index };
    case 'point':
      if (draft.action === 'replace') return changeVertices(draft, draft.index, 1, [event.point]);
      if (draft.action === 'insert') return changeVertices(draft, draft.index + 1, 0, [event.point]);
      return changeVertices(draft, draft.vertices.length, 0, [event.point]);
    case 'remove':
      return changeVertices(draft, draft.index, 1, []);
    case 'undo': {
      const last = draft.history.at(-1);
      if (!last) return draft;
      const vertices = [...draft.vertices];
      vertices.splice(last.index, last.count, ...last.removed);
      return { ...newRoute, vertices, history: draft.history.slice(0, -1) };
    }
    default:
      return draft;
  }
}

export function useRouteTrace(vertices = []) {
  return useReducer(editRoute, vertices, points => ({ ...newRoute, vertices: points }));
}

export function RouteControls({ draft, dispatch, disabled }) {
  return <>
    <label>Pick action <select aria-label="Pick action" value={draft.action} disabled={disabled}
      onChange={event => dispatch({ type: 'action', action: event.target.value })}>
      <option value="append">Append endpoint</option>
      <option value="replace" disabled={!draft.vertices.length}>Change point</option>
      <option value="insert" disabled={!draft.vertices.length}>Insert after point</option>
    </select></label>
    {draft.action !== 'append' && <>
      <label>Route point <select aria-label="Route point" value={draft.index} disabled={disabled}
        onChange={event => dispatch({ type: 'select', index: Number(event.target.value) })}>
        {draft.vertices.map(([x, y], index) => <option key={index} value={index}>
          {index + 1} · ({Number(x.toFixed(2))}, {Number(y.toFixed(2))})
        </option>)}
      </select></label>
      {draft.action === 'replace' && <button className="btn btn--ghost btn--sm" disabled={disabled}
        onClick={() => dispatch({ type: 'remove' })}>Remove point</button>}
    </>}
    <button className="btn btn--ghost btn--sm" disabled={disabled || !draft.history.length}
      onClick={() => dispatch({ type: 'undo' })}>Undo route edit</button>
  </>;
}

export function RouteResult({ result }) {
  return <>
    <strong role="status">{Number(result.physical_length.toPrecision(8))} {result.unit} total</strong>
    <details>
      <summary>{result.segment_lengths.length} {result.segment_lengths.length === 1 ? 'leg' : 'legs'}</summary>
      <ol className="pdf-ruler__legs" aria-label="Route legs">{result.segment_lengths.map((length, index) =>
        <li key={index}>Point {index + 1} to {index + 2} · {Number(length.toPrecision(8))} {result.unit}</li>)}</ol>
    </details>
  </>;
}
