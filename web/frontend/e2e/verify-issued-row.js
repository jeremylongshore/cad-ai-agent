// Reopen a seeded CLI delivery with the workstation's independent DXF reader.
// Run from the repository root with node web/frontend/e2e/verify-issued-row.js DIRECTORY [SOURCE_DXF].
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import DxfParser from 'dxf-viewer/src/parser/DxfParser.js';

const directory = process.argv[2];
assert.ok(directory, 'Provide an issue directory for the two-sheet fixture.');
const fixture = new URL('../../../tests/fixtures/revision/title_blocks/sheets.dxf', import.meta.url);
const source = await readFile(process.argv[3] ?? fixture);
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
const sheets = {
  'A-101': { target: '4D', row: 2, handles: ['50', '53', '56', '59'] },
  'A-102': { target: '5C', row: 3, handles: ['60', '63', '66', '69'], paper: '*Paper_Space0' },
  Register: { target: 'text', row: 4, handles: ['A1', 'A0', '9F', '9E'], paper: '*Paper_Space2' },
  Grid: { target: 'text', row: 2, handles: ['80', '81', '82', '83'], paper: '*Paper_Space1' },
};
const { layout } = preview.selection;
assert.ok(Object.hasOwn(sheets, layout));
const { target, row, handles, paper } = sheets[layout];
const grid = target === 'text';
assert.equal(receipt.block, grid ? null : 'ISSUE_BOX');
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
const sheet = paper ? expected.blocks[paper].entities : expected.entities;
const insert = sheet.find(e => e.type === 'INSERT' && e.handle === target);
if (!grid) {
  assert.equal(insert.name, 'ISSUE_BOX');
  assert.equal(insert.ownerHandle, paper ? '49' : '1B');
}
const { revision, date, description, initials } = preview.selection.entry;
const values = [revision, date, description, initials];
for (const [index, tag] of ['REV', 'DATE', 'DESC', 'BY'].entries()) {
  const attr = sheet.find(e => e.handle === handles[index]);
  if (grid) {
    assert.equal(attr.type, tag === 'DESC' ? 'MTEXT' : 'TEXT');
    assert.equal(attr.ownerHandle, layout === 'Register' ? '8A' : '6B');
    assert.equal(attr.inPaperSpace, true);
  } else {
    assert.equal(attr.type, 'ATTRIB');
    // The seed names the layout as owner. An applied comparison can
    // serialize the same attribute sequence with the INSERT as owner.
    assert.ok(attr.ownerHandle === insert.handle || attr.ownerHandle === insert.ownerHandle);
    const start = sheet.indexOf(insert) + 1;
    const end = sheet.indexOf(attr);
    assert.ok(end >= start && sheet.slice(start, end + 1).every(e => e.type === 'ATTRIB'));
    assert.equal(attr.tag, tag + '_' + row);
  }
  assert.equal(attr.text, '');
  assert.deepEqual(receipt.changes[index], {
    handle: attr.handle, tag: grid ? tag : attr.tag, before: '', after: values[index],
  });
  attr.text = values[index];
}
// All other parsed data, including the other sheet, must still match the input.
assert.deepEqual(actual, expected);
console.log(layout, target, 'row', row, handles.join(', '), receipt.output_sha256);
