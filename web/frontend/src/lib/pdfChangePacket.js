import { BlobReader, ZipReader } from '@zip.js/zip.js';

// Match the workstation limit on each original drawing and evidence file.
const maxFileSize = 25 * 1024 * 1024;
const members = new Map([
  ['change.json', 'saved_change'], ['change.csv', 'spreadsheet'],
  ['before/calibration.json', 'before_calibration'], ['after/calibration.json', 'after_calibration'],
]);

async function readFile(entry, name, type) {
  if (entry.uncompressedSize > maxFileSize) throw new Error('Each packet evidence file must be 25 MiB or smaller.');
  const chunks = [];
  let size = 0;
  await entry.getData(new WritableStream({
    write(chunk) {
      size += chunk.byteLength;
      if (size > maxFileSize) throw new Error('Each packet evidence file must be 25 MiB or smaller.');
      chunks.push(chunk);
    },
  }), { checkSignature: true, useWebWorkers: false });
  return new File(chunks, name, { type });
}

export async function readPdfChangePacket(packet) {
  const reader = new ZipReader(new BlobReader(packet), { strictness: 'strict' });
  const files = {};
  try {
    for await (const entry of reader.getEntriesGenerator()) {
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
