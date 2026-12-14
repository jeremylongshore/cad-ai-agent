// Read scalar DXF groups on model and paper space entities in the seeded ASCII fixtures.
export function dxfEntities(bytes) {
  const lines = bytes.toString().trimEnd().split(/\r?\n/);
  const entities = [];
  let inEntities = false;
  let current;
  for (let i = 0; i + 1 < lines.length; i += 2) {
    const code = Number(lines[i]), value = lines[i + 1];
    if (code === 0 && value === 'SECTION') {
      inEntities = Number(lines[i + 2]) === 2 && lines[i + 3] === 'ENTITIES';
      current = undefined;
    } else if (code === 0 && value === 'ENDSEC') {
      inEntities = false;
      current = undefined;
    } else if (inEntities && code === 0) {
      current = { type: value };
      entities.push(current);
    } else if (current) {
      current[code] = value;
    }
  }
  return entities;
}
