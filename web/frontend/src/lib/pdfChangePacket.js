import { BlobReader, ZipReader } from '@zip.js/zip.js';

// Match the workstation limit on each original drawing and evidence file.
const maxFileSize = 25 * 1024 * 1024;
const members = new Map([
  ['change.json', 'saved_change'], ['change.csv', 'spreadsheet'],
  ['before/calibration.json', 'before_calibration'], ['after/calibration.json', 'after_calibration'],
]);

async function readFile(entry, name, type, limit = maxFileSize) {
  if (entry.uncompressedSize > limit) throw new Error('Each packet evidence file must be 25 MiB or smaller.');
  const chunks = [];
  let size = 0;
  await entry.getData(new WritableStream({
    write(chunk) {
      size += chunk.byteLength;
      if (size > limit) throw new Error('Each packet evidence file must be 25 MiB or smaller.');
      chunks.push(chunk);
    },
  }), { checkSignature: true, useWebWorkers: false });
  return new File(chunks, name, { type });
}

// Recreate the canonical v1 inventory from the files the recipient actually opens.
// ZIP timestamps, compression and entry order do not affect the inventory.
async function verifyManifest(entries, files, count) {
  const manifest = entries.get('manifest.json');
  if (!manifest) return;
  const invalid = () => new Error('The packet manifest does not match the v1 file inventory.');
  if (count !== 10 || entries.size !== count || manifest.uncompressedSize > 65536) throw invalid();
  const raw = await readFile(manifest, 'manifest.json', 'application/json', 65536);
  const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await raw.arrayBuffer());
  const generator = JSON.parse(text)?.artifacts?.[0]?.generator;
  if (typeof generator !== 'string' || !/^cad-dxf-agent\/[0-9][A-Za-z0-9.+-]{0,63}$/u.test(generator)) throw invalid();

  const artifacts = [];
  async function add(member, role, media, sources = [], file = null) {
    const entry = entries.get(member);
    if (!entry) throw invalid();
    const bytes = await (file || await readFile(entry, member, media)).arrayBuffer();
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    const sha256 = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
    artifacts.push({ byte_length: bytes.byteLength, generator, media_type: media, member, role, sha256, sources });
  }
  await add('README.txt', 'guide', 'text/plain');
  const inputs = [];
  for (const side of ['before', 'after']) {
    const drawing = side + '/source/' + files[side].name;
    const calibration = side + '/calibration.json';
    inputs.push(drawing, calibration);
    await add(drawing, side, 'application/pdf', [], files[side]);
    await add(calibration, 'calibration', 'application/json', [drawing], files[side + '_calibration']);
    await add(side + '/marked.pdf', 'highlights', 'application/pdf', [drawing, calibration]);
  }
  await add('change.json', 'comparison', 'application/json', inputs, files.saved_change);
  await add('change.csv', 'spreadsheet', 'text/csv', inputs, files.spreadsheet);
  artifacts.sort((a, b) => a.member < b.member ? -1 : 1);
  if (text !== JSON.stringify({ artifacts, kind: 'pdf-change', schema_version: 1 }) + '\n') throw invalid();
}

export async function readPdfChangePacket(packet) {
  const reader = new ZipReader(new BlobReader(packet), { strictness: 'strict' });
  const files = {};
  const entries = new Map();
  let count = 0;
  try {
    for await (const entry of reader.getEntriesGenerator()) {
      count++;
      if (entries.size < 10 || entry.filename === 'manifest.json') entries.set(entry.filename, entry);
      if (entry.directory) continue;
      const source = /^(before|after)\/source\/(.*)$/u.exec(entry.filename);
      const key = source ? source[1] : members.get(entry.filename);
      if (!key) continue;
      const name = source ? source[2] : entry.filename.split('/').pop();
      if (source && (!/\.pdf$/i.test(name) || name.startsWith('.') || /[<>:"/\\|?*]/u.test(name)
          || Array.from(name).some(ch => ch.charCodeAt(0) < 32) || /^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])\s*\./iu.test(name))) {
        throw new Error('Choose a packet with one original PDF in each revision folder.');
      }
      if (files[key]) throw new Error('The packet contains duplicate drawing evidence.');
      files[key] = await readFile(entry, name, source ? 'application/pdf' : key === 'spreadsheet' ? 'text/csv' : 'application/json');
    }
    if (!['before', 'after', ...members.values()].every(key => files[key])) {
      throw new Error('The packet needs both original PDFs, both calibrations, change.json and change.csv.');
    }
    await verifyManifest(entries, files, count);
    return files;
  } catch (err) {
    throw new Error('Could not open the PDF change ZIP. ' + err.message, { cause: err });
  } finally {
    await reader.close();
  }
}

export async function reconcileSpreadsheet(spreadsheet, verifiedCsv) {
  const original = new Uint8Array(await spreadsheet.arrayBuffer());
  const verified = new TextEncoder().encode(verifiedCsv);
  if (original.length !== verified.length || !original.every((byte, i) => byte === verified[i])) {
    throw new Error('The spreadsheet in this ZIP differs from the verified quantities. Choose the original review packet.');
  }
}
