import { BlobReader, ZipReader } from '@zip.js/zip.js';
import { reviewedDigest } from './api';
import { readFile } from './packetFile';

const setLimit = 100 * 1024 * 1024;
const mismatch = () => new Error('The delivered files differ from the reviewed row. No download was accepted.');

async function checkIssuedSet(archive, binding, outputHash) {
  const reader = new ZipReader(new BlobReader(archive), { strictness: 'strict' });
  const remaining = new Map(Object.entries(binding.drawings));
  remaining.set(binding.host, outputHash);
  let manifest;
  let total = 0;
  try {
    for await (const entry of reader.getEntriesGenerator()) {
      if (entry.filename === 'drawing-set.json' && !manifest) {
        const file = await readFile(entry, entry.filename, 'application/json');
        manifest = JSON.parse(await file.text());
        continue;
      }
      total += entry.uncompressedSize;
      if (total > setLimit || !remaining.has(entry.filename)) throw mismatch();
      const drawing = await readFile(entry, entry.filename, 'application/dxf');
      if (await reviewedDigest(drawing) !== remaining.get(entry.filename)) throw mismatch();
      remaining.delete(entry.filename);
    }
    if (remaining.size || manifest?.kind !== 'dxf_drawing_set' || manifest.version !== 1
        || manifest.links.host !== binding.host || manifest.links.coverage !== 'complete'
        || manifest.links.resolved !== binding.resolved
        || manifest.links.excluded_overlays !== binding.excluded_overlays) throw mismatch();
  } finally {
    await reader.close();
  }
}

// Empty frame cells have coordinates but no entity handles until issuance.
// Check the four allocated TEXT records in the downloaded drawing itself.
async function checkNewLabels(drawing, row, changes) {
  const text = await drawing.text();
  const newline = text.includes('\r\n') ? '\r\n' : '\n';
  const used = new Set();
  for (const [i, change] of changes.entries()) {
    const { handle, tag, after } = change;
    const { position: [x, y], layer, style } = row[i];
    if (row[i].handle || row[i].text || tag !== ['REV', 'DATE', 'DESCRIPTION', 'BY'][i]
        || typeof handle !== 'string' || !/^[1-9A-F][0-9A-F]{0,15}$/.test(handle)
        || used.has(handle)) throw mismatch();
    used.add(handle);
    const record = ['  0', 'TEXT', '  5', handle, ''].join(newline);
    const start = text.indexOf(record);
    if (start < 0 || start !== text.lastIndexOf(record)) throw mismatch();
    const tags = text.slice(start, start + 1024).split(newline);
    const values = new Map();
    for (let n = 2; n < tags.length && Number(tags[n]) !== 0; n += 2) {
      const code = Number(tags[n]);
      if (code !== 100 && values.has(code)) throw mismatch();
      values.set(code, tags[n + 1]);
    }
    if (values.get(1) !== after || values.get(8) !== layer || values.get(7) !== style
        || Number(values.get(11)) !== x || Number(values.get(21)) !== y) throw mismatch();
  }
}

export async function readIssue(packet, preview, approval, run) {
  const reader = new ZipReader(new BlobReader(packet), { strictness: 'strict' });
  const files = new Map();
  const names = ['source.dxf', 'issue/issued.dxf', 'issue/preview.json', 'issue/receipt.json'];
  if (run) names.push('revision-run.json');
  if (preview.drawing_set) names.push('source-set.zip', 'issue/issued-set.zip');
  try {
    for await (const entry of reader.getEntriesGenerator()) {
      if (!names.includes(entry.filename) || files.has(entry.filename)) throw mismatch();
      const type = entry.filename.endsWith('.json') ? 'application/json' : 'application/dxf';
      const set = entry.filename.endsWith('.zip');
      files.set(entry.filename, await readFile(entry, entry.filename, set ? 'application/zip' : type, set ? setLimit : undefined));
    }
    if (files.size !== names.length) throw mismatch();
    const receipt = JSON.parse(await files.get('issue/receipt.json').text());
    const drawing = files.get('issue/issued.dxf');
    const { selection, destination } = preview;
    const row = preview.current[destination - 1];
    const fields = ['revision', 'date', 'description', 'initials'];
    if (receipt.version !== 1 || receipt.layout !== selection.layout || receipt.target !== selection.target
        || receipt.block !== preview.block || receipt.row !== destination
        || receipt.template_identity !== preview.template.identity
        || receipt.approval.reviewer !== approval.reviewer
        || receipt.approval.preview_sha256 !== approval.preview_sha256
        || receipt.source_sha256 !== preview.source_sha256
        || await reviewedDigest(files.get('source.dxf')) !== preview.source_sha256
        || await reviewedDigest(files.get('issue/preview.json')) !== approval.preview_sha256
        || await reviewedDigest(drawing) !== receipt.output_sha256
        || receipt.changes.length !== 4 || receipt.changes.some((change, i) =>
          (preview.kind !== 'framed' && change.handle !== row[i].handle) || change.before !== row[i].text
          || change.after !== selection.entry[fields[i]]
          || (preview.kind !== 'framed' &&
            change.tag !== (preview.kind === 'text' ? ['REV', 'DATE', 'DESC', 'BY'][i] : row[i].key)))) {
      throw mismatch();
    }
    if (preview.kind === 'framed') await checkNewLabels(drawing, row, receipt.changes);
    if (run) {
      const record = JSON.parse(await files.get('revision-run.json').text());
      if (record.run_id !== run.run_id || record.bundle_sha256 !== run.bundle_sha256
          || record.source_sha256 !== preview.source_sha256) throw mismatch();
    }
    const issuedSet = files.get('issue/issued-set.zip');
    if (preview.drawing_set) {
      const binding = preview.drawing_set;
      if (binding.drawings[binding.host] !== preview.source_sha256
          || receipt.source_set_sha256 !== binding.sha256
          || await reviewedDigest(files.get('source-set.zip')) !== binding.sha256
          || await reviewedDigest(issuedSet) !== receipt.issued_set_sha256) throw mismatch();
      await checkIssuedSet(issuedSet, binding, receipt.output_sha256);
    }
    return { packet, drawing, receipt, issuedSet };
  } finally {
    await reader.close();
  }
}
