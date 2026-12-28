/* The window's ears: when a sentence starts, when it ends, and the one phrase
   that leaves voice.

   Car VOICE-1 (owner's ask, 2026-12-14): "click the microphone once, say three
   things, never touch the keyboard again." The old window asked a person to
   press the microphone a SECOND time to stop recording, and uploaded whatever
   it had even when the room was silent -- so every sentence cost two presses
   and a silent press spent a transcription. Nothing in that loop is a
   transcription problem: it is a WHEN problem.

   Three pure functions live here, so the timing can be proven without a
   microphone (desktop/test/voice.test.mjs) and Electron only has to feed them
   numbers:

     createVad()         room energy in, "is this utterance over" out
     createBarge()       the same energy, asked a harder question: is a person
                         interrupting the answer that is playing right now
     matchVoiceCommand() the phrase a person says to LEAVE voice mode

   The rules the owner ruled on:
     - 700 ms of quiet ends a sentence (not 2.5 s, not a second press);
     - under 300 ms of voice -- a cough, a door, a chair -- is thrown away and
       NEVER uploaded;
     - a room that stays silent is not an utterance either: the microphone
       closes on its own after 30 s instead of recording nothing forever;
     - one sentence may speak for 60 s at most, so a stuck key cannot hold the
       microphone;
     - the noise floor is learned from the room (a fan is not a voice), and it
       only ever follows QUIET frames -- otherwise a long sentence would raise
       its own threshold and cut itself off. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.aidogVoice = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const VAD_DEFAULTS = {
    silenceMs: 700,      // quiet this long ends the sentence
    minSpeechMs: 300,    // shorter than this is not a sentence
    idleMs: 30000,       // a silent room closes the microphone here
    maxSpeechMs: 60000,  // one sentence may not hold the microphone forever
    startRatio: 3.0,     // voiced = three times the room's own floor
    minLevel: 0.008,     // absolute floor, so a silent room cannot go to zero
    adapt: 0.06,         // how fast the floor follows the room
  };

  function createVad(opts) {
    const cfg = Object.assign({}, VAD_DEFAULTS, opts || {});
    let floor = 0.002;
    let phase = "open";   // open | speech | closed
    let opened = null;    // first frame's own clock (ms)
    let first = 0;        // first voiced frame
    let last = 0;         // most recent voiced frame
    let ended = "";       // "" | done | short

    function threshold() {
      return Math.max(cfg.minLevel, floor * cfg.startRatio);
    }

    function voiced(level) {
      return level > threshold();
    }

    function close() {
      ended = (last - first) >= cfg.minSpeechMs ? "done" : "short";
      phase = "closed";
      return ended === "done" ? "end" : "short";
    }

    function closeIdle() {
      ended = "none";
      phase = "closed";
      return "idle";
    }

    return {
      /* One frame. `level` is an RMS in 0..1, `t` a monotonic clock in ms.
         Answers: quiet (nothing yet) · speech (a person is talking) ·
         wait (the room just went quiet, not long enough yet) ·
         end (the sentence is over and worth transcribing) ·
         short (it ended, but it was not a sentence) ·
         idle (the room stayed silent; stop listening). */
      push(level, t) {
        const x = Number.isFinite(level) && level > 0 ? level : 0;
        const now = Number.isFinite(t) ? t : (opened === null ? 0 : opened);
        if (opened === null) opened = now;
        if (phase === "closed") return ended === "done" ? "end" : "short";
        if (phase === "open") {
          if (!voiced(x)) {
            // Learn the room, downward and slowly, and never above the
            // absolute floor -- an unlearned floor would deafen the window.
            floor = Math.min(cfg.minLevel,
                             floor * (1 - cfg.adapt) + x * cfg.adapt);
            return now - opened >= cfg.idleMs ? closeIdle() : "quiet";
          }
          phase = "speech";
          first = now;
          last = now;
          return "speech";
        }
        if (voiced(x)) {
          last = now;
          return now - first >= cfg.maxSpeechMs ? close() : "speech";
        }
        return now - last >= cfg.silenceMs ? close() : "wait";
      },

      /* What the recording in hand is worth, asked when the microphone stops
         for any reason (the detector, or a person's own second press). */
      result() {
        if (phase === "closed") return ended;
        if (phase === "speech") return (last - first) >= cfg.minSpeechMs ? "done" : "short";
        return "none";
      },

      /* The floor the detector learned, for the barge monitor that starts
         after the answer -- the room did not change because a sentence
         ended. */
      floor() {
        return floor;
      },

      phase() {
        return phase;
      },
    };
  }

  const BARGE_DEFAULTS = {
    minLevel: 0.03,   // louder than any room; a speaker's own echo is lower
    startRatio: 6.0,  // and six times the floor when the room is noisy
    frames: 3,        // 3 x 50 ms of voice: a click is one frame, a word is not
    adapt: 0.03,
  };

  /* While the answer plays, the microphone is open but nothing is recorded:
     its ONE job is to notice a person talking over the answer, so playback
     can stop before the window starts listening for real. */
  function createBarge(opts) {
    const cfg = Object.assign({}, BARGE_DEFAULTS, opts || {});
    let floor = Number.isFinite(opts && opts.floor) && opts.floor > 0 ? opts.floor : 0.002;
    let hits = 0;
    return {
      push(level) {
        const x = Number.isFinite(level) && level > 0 ? level : 0;
        if (x > Math.max(cfg.minLevel, floor * cfg.startRatio)) {
          hits += 1;
          return hits >= cfg.frames;
        }
        hits = 0;
        floor = floor * (1 - cfg.adapt) + x * cfg.adapt;
        return false;
      },
      reset() {
        hits = 0;
      },
    };
  }

  /* The phrases that leave voice mode. Matching is EXACT on a squashed form:
     lowercased, punctuation dropped, whitespace removed. Exactness is the
     point -- "stop and say" contains "stop" and must reach the model, while
     "stop." is a person asking for the keyboard. Only the English spellings
     appear here in prose; the Chinese ones are \\u escapes below, because
     this repository's source is English and a comment may not carry them. */
  const TEXT_WORDS = [
    "stop listening",
    "switch to text",
    "text mode",
    "stop",
    "quiet",
    "stop talking",
    // The same phrases in the traditional spelling: the engine chooses it on
    // its own for the same audio, so the table cannot be simplified-only.
    "\u505c\u6b62\u8046\u8074",       // stop listening (trad)
    "\u95dc\u9589\u8a9e\u97f3",       // close voice (trad)
    "\u95dc\u6389\u8a9e\u97f3",       // turn voice off (trad)
    "\u95dc\u9589\u8072\u97f3",       // close sound (trad)
    "\u5225\u8074\u4e86",             // stop listening (trad)
    "\u6539\u6253\u5b57",             // switch to typing (same glyphs)
    "\u5173\u95ed\u8bed\u97f3",       // close voice
    "\u5173\u6389\u8bed\u97f3",       // turn voice off
    "\u5173\u95ed\u58f0\u97f3",       // close sound
    "\u522b\u542c\u4e86",             // stop listening
    "\u522b\u542c\u6211\u8bf4\u4e86", // stop listening to me
    "\u505c\u6b62\u8046\u542c",       // stop listening
    "\u4e0d\u8981\u542c\u4e86",       // do not listen any more
    "\u6539\u6253\u5b57",             // switch to typing
    "\u5207\u6362\u6253\u5b57",       // switch to typing
    "\u6253\u5b57\u6a21\u5f0f",       // typing mode
    "\u505c\u4e0b",                   // stop
  ];

  function squash(text) {
    return String(text === null || text === undefined ? "" : text)
      .toLowerCase()
      .replace(/[\s\u3000]+/g, "")
      .replace(/[.,!?;:'"\u2018\u2019\u201c\u201d()\[\]{}<>\u3001\u3002\uff0c\uff01\uff1f\uff1b\uff1a\u2026\u2014\u2013~\u00b7-]/g, "");
  }

  const COMMAND_SET = new Set(TEXT_WORDS.map(squash));

  /* A machine hears one character wrong. On a REAL run (2026-12-14) the same
     clip came back as a one-character variant of the phrase, twice -- the
     simplified forms the table was written in and the traditional forms the
     engine prefers. So the table carries BOTH spellings, and a long phrase
     also survives one wrong character.

     "Long" is the guard that keeps the rule honest: a phrase of four or more
     characters may be one edit away, while a short word (stop / quiet / a
     two-character Chinese verb) must be exact -- otherwise "step" would mean
     "stop" and "stop and say" would mean "stop". */
  function isCjkChar(ch) {
    const c = ch.codePointAt(0);
    return (c >= 0x3400 && c <= 0x9fff) || (c >= 0xf900 && c <= 0xfaff);
  }

  function longEnoughForOneEdit(s) {
    const cjk = Array.from(s).some(isCjkChar);
    return cjk ? Array.from(s).length >= 4 : s.length >= 8;
  }

  function distanceAtMost1(a, b) {
    if (Math.abs(a.length - b.length) > 1) return false;
    if (a === b) return true;
    let i = 0;
    let j = 0;
    let edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i += 1; j += 1; continue; }
      edits += 1;
      if (edits > 1) return false;
      if (a.length === b.length) { i += 1; j += 1; }        // substitution
      else if (a.length > b.length) { i += 1; }             // a has one extra
      else { j += 1; }                                      // b has one extra
    }
    return true;
  }

  function matchVoiceCommand(text) {
    const key = squash(text);
    if (!key) return null;
    if (COMMAND_SET.has(key)) return "text";
    if (!longEnoughForOneEdit(key)) return null;
    for (const command of COMMAND_SET) {
      if (longEnoughForOneEdit(command) && distanceAtMost1(key, command)) {
        return "text";
      }
    }
    return null;
  }

  /* Split an in-flight answer into speakable sentences so the window can
     start talking while the model is still writing. `final` flushes the
     tail. A period between digits never splits; sentence punctuation or a
     newline ends a segment. */
  function splitSpeech(buffer, final) {
    const src = String(buffer === null || buffer === undefined ? "" : buffer);
    const segs = [];
    let start = 0;
    for (let i = 0; i < src.length; i += 1) {
      const ch = src[i];
      let boundary = "\u3002\uff01\uff1f!?;\uff1b\n".includes(ch);
      if (!boundary && ch === ".") {
        const prev = i > 0 ? src[i - 1] : "";
        const next = i + 1 < src.length ? src[i + 1] : "";
        boundary = !(/\d/.test(prev) && /\d/.test(next))
          && (i + 1 === src.length || /\s/.test(next));
      }
      if (!boundary) continue;
      const seg = src.slice(start, i + 1).trim();
      if (seg) segs.push(seg);
      start = i + 1;
    }
    let rest = src.slice(start);
    if (final) {
      const tail = rest.trim();
      if (tail) segs.push(tail);
      rest = "";
    }
    return { segments: segs, rest };
  }

  return { createVad, createBarge, matchVoiceCommand, squash, TEXT_WORDS,
           splitSpeech };
});
