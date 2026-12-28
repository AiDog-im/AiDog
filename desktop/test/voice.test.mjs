/* Car VOICE-1: the window's ears are arithmetic, so they get a test instead
   of a real microphone. The owner's ask (2026-12-14) was "click once, say
   three things, never touch the keyboard" -- every leg below is one of the
   ways that promise fails if the timing is wrong. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createVad, createBarge, matchVoiceCommand, splitSpeech } = require('../app/voice.js');

const QUIET = 0.001;
const VOICE = 0.05;

/* Feed a scripted room: [[ms, level], ...] at a 50 ms frame, returning the
   verdicts in order. */
function run(vad, script) {
  const out = [];
  let t = 0;
  for (const [ms, level] of script) {
    for (let i = 0; i < ms / 50; i += 1) {
      t += 50;
      out.push(vad.push(level, t));
    }
  }
  return out;
}

test('silence alone never becomes an utterance', () => {
  const vad = createVad();
  const out = run(vad, [[5000, QUIET]]);
  assert.ok(out.every((x) => x === 'quiet'), out.join(','));
  assert.equal(vad.result(), 'none');
});

test('a sentence ends 700 ms after the last word, not on a second press', () => {
  const vad = createVad();
  const out = run(vad, [[500, VOICE], [650, QUIET]]);
  assert.ok(out.includes('speech'));
  assert.ok(out.includes('wait'), 'quiet but not long enough yet');
  assert.ok(!out.includes('end'), 'it must not end early');
  assert.equal(out.at(-1), 'wait');
  // the 14th quiet frame is the one that crosses 700 ms
  assert.equal(vad.push(QUIET, 51 * 50), 'end');
  assert.equal(vad.result(), 'done');
});

test('a cough (under 300 ms) is thrown away, never uploaded', () => {
  const vad = createVad();
  run(vad, [[150, VOICE], [800, QUIET]]);
  assert.equal(vad.result(), 'short');
});

test('a silent room closes the microphone by itself', () => {
  const vad = createVad({ idleMs: 2000 });
  const out = run(vad, [[2050, QUIET]]);
  assert.equal(out.at(-1), 'idle');
  assert.equal(vad.result(), 'none');
});

test('one sentence cannot hold the microphone forever', () => {
  const vad = createVad({ maxSpeechMs: 1000 });
  const out = run(vad, [[1500, VOICE]]);
  assert.equal(out.at(-1), 'end');
  assert.equal(vad.result(), 'done');
});

test('the room learns its own floor: a loud fan is not a voice', () => {
  const vad = createVad({ minLevel: 0.02 });
  const out = run(vad, [[2000, 0.015]]);
  assert.ok(out.every((x) => x === 'quiet'), 'steady noise stays quiet');
  run(vad, [[400, VOICE]]);
  assert.notEqual(vad.result(), 'none', 'a real voice still lands');
});

test('a voice that starts mid-sentence still counts as speech at once', () => {
  const vad = createVad();
  assert.equal(vad.push(VOICE, 0), 'speech');
  assert.equal(vad.push(VOICE, 400), 'speech');
  assert.equal(vad.result(), 'done');
});

/* ---------------------------------------------------------------- barge */

test('interrupting: three frames of voice stop the answer, one click does not', () => {
  const barge = createBarge();
  assert.equal(barge.push(VOICE), false);
  assert.equal(barge.push(VOICE), false);
  assert.equal(barge.push(QUIET), false, 'the streak resets');
  assert.equal(barge.push(VOICE), false);
  assert.equal(barge.push(VOICE), false);
  assert.equal(barge.push(VOICE), true);
});

test('interrupting: the speaker\'s own echo is below the barge floor', () => {
  const barge = createBarge({ floor: 0.002 });
  for (let i = 0; i < 20; i += 1) assert.equal(barge.push(0.012), false);
});

/* -------------------------------------------------------------- commands */

test('a phrase that leaves voice is matched exactly, never as a substring', () => {
  assert.equal(matchVoiceCommand('\u5173\u95ed\u8bed\u97f3'), 'text');
  assert.equal(matchVoiceCommand('\u5173\u95ed\u8bed\u97f3\u3002'), 'text');
  assert.equal(matchVoiceCommand('  Stop Listening. '), 'text');
  assert.equal(matchVoiceCommand('stop'), 'text');
  // "stop and say" is a sentence for the model, not a request for a keyboard
  assert.equal(matchVoiceCommand('\u505c\u4e0b\u6765\u8bf4'), null);
  assert.equal(matchVoiceCommand('please stop'), null);
  assert.equal(matchVoiceCommand('\u6253\u5b57\u6a21\u5f0f\u6253\u4e00\u9996\u8bd7'), null);
  assert.equal(matchVoiceCommand(''), null);
  assert.equal(matchVoiceCommand(null), null);
});

test('command matching survives what an ASR inserts (spaces, punctuation)', () => {
  assert.equal(matchVoiceCommand('\u5173\u95ed \u8bed\u97f3'), 'text');
  assert.equal(matchVoiceCommand('Stop, listening!'), 'text');
  assert.equal(matchVoiceCommand('\u522b\u542c\u4e86\uff01'), 'text');
});

/* A real microphone run (2026-12-14) transcribed one clip two ways: the
   traditional spelling, and once with one wrong character. Both meant "give
   me the keyboard", and the simplified-only table sent both to the model --
   which answered with a settings PLAN instead of closing the microphone. */
test('the traditional spelling of a command is the same command', () => {
  assert.equal(matchVoiceCommand('\u95dc\u9589\u8a9e\u97f3'), 'text');
  assert.equal(matchVoiceCommand('\u505c\u6b62\u8046\u8074\u3002'), 'text');
  assert.equal(matchVoiceCommand('\u5225\u8074\u4e86'), 'text');
});

test('one mis-heard character in a long phrase still means the phrase', () => {
  assert.equal(matchVoiceCommand('\u95dc\u95e2\u8a9e\u97f3'), 'text');   // one wrong char
  assert.equal(matchVoiceCommand('stop listenin'), 'text');            // one dropped letter
  assert.equal(matchVoiceCommand('switch to texdt'), 'text');          // one wrong letter
});

test('the one-edit allowance never reaches a short word', () => {
  // "step" is one edit from "stop": only a long phrase may be fuzzy.
  assert.equal(matchVoiceCommand('step'), null);
  assert.equal(matchVoiceCommand('quite'), null);
  assert.equal(matchVoiceCommand('\u505c\u4e0b'), 'text');                 // exact still works
  assert.equal(matchVoiceCommand('\u505c\u4e0b\u4e00\u4e0b'), null);     // longer is a sentence
});

/* ------------------------------------------------------------ streaming */

test('streaming speech splits complete sentences and keeps the tail', () => {
  const a = splitSpeech('Hello there. How are', false);
  assert.deepEqual(a.segments, ['Hello there.']);
  assert.equal(a.rest, ' How are');
  const b = splitSpeech(a.rest + ' you? Fine', false);
  assert.deepEqual(b.segments, ['How are you?']);
  assert.equal(b.rest, ' Fine');
  const c = splitSpeech(b.rest, true);
  assert.deepEqual(c.segments, ['Fine']);
  assert.equal(c.rest, '');
});

test('streaming speech keeps decimals and Chinese sentences intact', () => {
  const dec = splitSpeech('The value is 3.14 now. Next', false);
  assert.deepEqual(dec.segments, ['The value is 3.14 now.']);
  const zh = splitSpeech('\u4f60\u597d\u3002\u4e16\u754c\uff01\u5269\u4e0b', false);
  assert.deepEqual(zh.segments, ['\u4f60\u597d\u3002', '\u4e16\u754c\uff01']);
  assert.equal(zh.rest, '\u5269\u4e0b');
});

test('streaming speech flushes an unterminated tail only when final', () => {
  assert.deepEqual(splitSpeech('still talking', false), { segments: [], rest: 'still talking' });
  assert.deepEqual(splitSpeech('still talking', true), { segments: ['still talking'], rest: '' });
});
