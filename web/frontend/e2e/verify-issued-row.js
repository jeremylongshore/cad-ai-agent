// Reopen a seeded CLI delivery with the workstation's independent DXF reader.
// Run from the repository root with node web/frontend/e2e/verify-issued-row.js DIRECTORY.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

const directory = process.argv[2];
assert.ok(directory, 'Provide an issue directory for the two-sheet fixture.');
const source = await readFile(new URL('../../../tests/fixtures/revision/title_blocks/sheets.dxf', import.meta.url));
const read = name => readFile(path.join(directory, name));
const receipt = JSON.parse(await read('receipt.json'));
const previewBytes = await read('preview.json');
const preview = JSON.parse(previewBytes);
const issued = await read('issued.dxf');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

assert.equal(receipt.source_sha256, sha(source));
assert.equal(preview.source_sha256, sha(source));
assert.equal(receipt.output_sha256, sha(issued));
assert.equal(receipt.approval.preview_sha256, sha(previewBytes));
const first = receipt.layout === 'A-101';
const layout = first ? 'A-101' : 'A-102';
const target = first ? '4D' : '5C';
const row = first ? 2 : 3;
const handles = first ? ['50', '53', '56', '59'] : ['60', '63', '66', '69'];
assert.equal(receipt.layout, layout);
assert.equal(receipt.target, target);
assert.equal(receipt.row, row);
assert.equal(preview.selection.layout, layout);
assert.equal(preview.selection.target, target);
assert.equal(preview.destination, row);
assert.deepEqual(receipt.changes.map(c => c.handle), handles);

const parse = bytes => new DxfParser().parseSync(bytes.toString('utf8'));
const expected = parse(source);
const actual = parse(issued);
const sheet = first ? expected.entities : expected.blocks['*Paper_Space0'].entities;
const insert = sheet.find(e => e.type === 'INSERT' && e.handle === target);
assert.equal(insert.name, 'ISSUE_BOX');
const { revision, date, description, initials } = preview.selection.entry;
const values = [revision, date, description, initials];
for (const [index, tag] of ['REV', 'DATE', 'DESC', 'BY'].entries()) {
  const attr = sheet.find(e => e.handle === handles[index]);
  assert.equal(attr.type, 'ATTRIB');
  assert.equal(attr.ownerHandle, insert.ownerHandle);
  assert.equal(attr.tag, tag + '_' + row);
  assert.equal(attr.text, '');
  assert.deepEqual(receipt.changes[index], {
    handle: attr.handle, tag: attr.tag, before: '', after: values[index],
  });
  attr.text = values[index];
}
// All other parsed data, including the other sheet, must still match the input.
assert.deepEqual(actual, expected);
console.log(layout, target, 'row', row, handles.join(', '), receipt.output_sha256);
