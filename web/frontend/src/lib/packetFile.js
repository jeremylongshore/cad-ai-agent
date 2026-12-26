export async function readFile(entry, name, type, limit = 25 * 1024 * 1024) {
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
