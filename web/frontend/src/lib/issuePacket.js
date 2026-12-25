import { BlobReader, ZipReader } from '@zip.js/zip.js';
import { reviewedDigest } from './api';
import { readFile } from './packetFile';

export async function readIssue(packet, preview, approval, run) {
  const reader = new ZipReader(new BlobReader(packet), { strictness: 'strict' });
  const files = new Map();
  const names = ['source.dxf', 'issue/issued.dxf', 'issue/preview.json', 'issue/receipt.json'];
  if (run) names.push('revision-run.json');
  const mismatch = () => new Error('The delivered files differ from the reviewed row. No download was accepted.');
  try {
    for await (const entry of reader.getEntriesGenerator()) {
      if (!names.includes(entry.filename) || files.has(entry.filename)) throw mismatch();
      const type = entry.filename.endsWith('.json') ? 'application/json' : 'application/dxf';
      files.set(entry.filename, await readFile(entry, entry.filename, type));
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
          change.handle !== row[i].handle || change.before !== row[i].text
          || change.after !== selection.entry[fields[i]]
          || change.tag !== (preview.kind === 'text' ? ['REV', 'DATE', 'DESC', 'BY'][i] : row[i].key))) {
      throw mismatch();
    }
    if (run) {
      const record = JSON.parse(await files.get('revision-run.json').text());
      if (record.run_id !== run.run_id || record.bundle_sha256 !== run.bundle_sha256
          || record.source_sha256 !== preview.source_sha256) throw mismatch();
    }
    return { packet, drawing, receipt };
  } finally {
    await reader.close();
  }
}
