/* Car ANNOUNCE-1: release notes are a document, and one renderer reads it for
   both surfaces (the console's banner panel and this window). Every leg below
   is a way a person ends up misinformed if it is wrong:

     1. the banner used to print `notes.slice(0, 90)` — the first line of
        markdown, cut mid-word. A headline must be a complete sentence;
     2. a Chinese reader must get Chinese when the release carries it, and be
        TOLD when it does not — never handed English as if it were Chinese;
     3. a release manifest is somebody else's file: it arrives as text nodes,
        so markup inside it stays visible characters and never becomes DOM. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
// ONE file for both surfaces: web/static/notes.js is loaded as a plain script
// by the console page and by the window's page, and required here.
const notes = require('../../web/static/notes.js');

const RELEASE = [
  '## The button was working, and the page could not see it',
  '',
  'Two fixes, both found by running the new folder button on a real Mac instead of',
  'a stub.',
  '',
  '**The progress read was frozen.** The console caches its version answer for five',
  'minutes.',
  '',
  '- the verdict is a file',
  '- the record is a file',
  '',
  'Read `data/update_stage.json` for details.',
].join('\n');

test('notes become heading / paragraph / list blocks, not one blob', () => {
  const blocks = notes.toBlocks(RELEASE);
  assert.deepEqual(blocks.map((b) => b.kind), ['h', 'p', 'p', 'li', 'li', 'p']);
  assert.equal(blocks[0].text,
               'The button was working, and the page could not see it');
  assert.equal(blocks[0].level, 2);
  // a wrapped line is ONE sentence, not two blocks
  assert.match(blocks[1].text, /^Two fixes, both found .* instead of a stub\.$/);
  assert.equal(blocks[3].text, 'the verdict is a file');
});

test('inline markdown leaves no syntax behind and never becomes markup', () => {
  const blocks = notes.toBlocks(RELEASE);
  const bold = blocks.find((b) => b.kind === 'p' && b.text.startsWith('The progress'));
  assert.equal(bold.text,
               'The progress read was frozen. The console caches its version '
               + 'answer for five minutes.');
  assert.equal(blocks[5].text, 'Read data/update_stage.json for details.');
  for (const b of blocks) {
    assert.ok(!/\*\*|`|^#{1,6}\s/.test(b.text), `syntax survived: ${b.text}`);
  }
  const hostile = notes.toBlocks('## <img src=x onerror=alert(1)>\n\n'
                                + '<script>alert(2)</script>');
  assert.deepEqual(hostile.map((b) => b.text),
                   ['<img src=x onerror=alert(1)>', '<script>alert(2)</script>']);
});

test('the banner line is a whole sentence, not a truncation of the first line', () => {
  const line = notes.headline(RELEASE);
  assert.equal(line, 'The button was working, and the page could not see it');
  assert.ok(!line.startsWith('#'), line);
  const long = notes.headline('a '.repeat(200));
  assert.ok(long.endsWith('…') && long.length <= 92, long);
});

test('a release with Chinese notes is read in Chinese', () => {
  const picked = notes.pick({ notes: 'English body', notes_zh: '中文正文' }, 'zh');
  assert.equal(picked.text, '中文正文');
  assert.equal(picked.englishOnly, false);
});

test('Chinese asked, Chinese missing -> English AND the honest flag', () => {
  const picked = notes.pick({ notes: 'English body' }, 'zh');
  assert.equal(picked.text, 'English body');
  assert.equal(picked.englishOnly, true);
  // a blank translation is a missing translation, not an empty panel
  const blank = notes.pick({ notes: 'English body', notes_zh: '   ' }, 'zh');
  assert.equal(blank.text, 'English body');
  assert.equal(blank.englishOnly, true);
});

test('an English reader is never told anything is missing', () => {
  assert.deepEqual(notes.pick({ notes: 'English body' }, 'en'),
                   { text: 'English body', englishOnly: false });
  assert.deepEqual(notes.pick({ notes: 'English body', notes_zh: 'z' }, 'en'),
                   { text: 'English body', englishOnly: false });
});

test('a manifest is somebody else\'s file: both axes are bounded', () => {
  const huge = notes.toBlocks('word '.repeat(20000));
  assert.ok(huge.length <= notes.MAX_BLOCKS, String(huge.length));
  const picked = notes.pick({ notes: 'x'.repeat(50000) }, 'en');
  assert.equal(picked.text.length, notes.MAX_CHARS);
  // nothing at all is an empty answer, never a thrown one
  assert.deepEqual(notes.toBlocks(null), []);
  assert.deepEqual(notes.pick(null, 'zh'), { text: '', englishOnly: false });
});
