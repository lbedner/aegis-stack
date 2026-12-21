/* A live call's rules: what the call does next, given what just
   happened. Pure - no DOM, no clock - so every ordering a real call threw
   at it is a test (tests/js/call_state.test.js); voice.js maps the relay's
   events onto these and carries out what comes back.

   No provider ends a call on silence, and dead air costs the same as
   talk, so the quiet is counted here - only real quiet: you are not
   talking, the assistant's audio has played out, nothing is being worked
   on, no answer to what you said is still coming, you are not muted
   (muting is on purpose), and it has answered (its first audio, or your
   words): its opening can be a long read. After the profile's
   seconds it checks in; still quiet, it says goodbye; once that has played
   and you have said nothing, the call ends. Words of yours call any of it
   off.

   Each engine reports at its own delay - your words are transcribed after
   you spoke, its tool call comes after its audio, its audio plays after it
   is made - so the goodbye is judged against when it began, not against
   whichever event arrived last. */
(() => {
  // After its goodbye has played, a moment to say "wait" before it ends:
  // your first words are transcribed a beat after you start.
  const GRACE_MS = 2000;
  // A goodbye that never plays still ends the call.
  const LEAVE_MS = 10000;

  const start = (quietMs) => ({
    quietMs,
    hearing: false, // something like speech on the mic (a noise is too)
    talking: false, // its audio, as you hear it
    working: false, // a step of hers running
    muted: false,
    nudged: 0, // its check-ins into this quiet
    leaving: false, // its goodbye is under way
    played: false, // ... and has played out
    spoke: false, // ... and you started speaking since
    cut: false, // its reply was spoken over: until that reply ends, or your next turn does
    turns: false, // the provider reports when you start and stop
    owed: false, // your turn ended: its answer is coming
    chooses: false, // it answers when it chooses to, not every turn (GPT-Live)
    answered: false, // its first audio, or your words where its opening never came
    yours: false, // you have been heard on this call: speech, its onset, words
  });

  const counting = (s) =>
    s.quietMs > 0 &&
    s.answered &&
    !(s.hearing || s.talking || s.working || s.owed || s.muted || s.leaving);
  const over = (s) => s.leaving && s.played && !s.hearing;
  // Its working sound: a step running or an answer owed, while it says
  // nothing - once it has answered. Before, the ring is the wait (a local
  // model's read of the call before its opening is a step).
  const typing = (s) => s.answered && !s.talking && (s.working || s.owed);

  // One event in; the next state, and what to do:
  //   quiet  'count' arms the quiet clock (a countdown once it has checked
  //          in), 'fallback' arms it unseen (a check-in it never says
  //          still moves on), 'stop' stops it
  //   leave, grace  'arm' / 'stop' those timers
  //   cue    a line for the assistant to say ('check_in', 'goodbye')
  //   hangUp the call ends
  const next = (was, event) => {
    const s = { ...was };
    const out = { state: s };
    const stay = () => {
      s.leaving = false;
      s.played = false;
    };
    if (['onset', 'words', 'heard', 'cut'].includes(event.type) || (event.type === 'speech' && event.on)) s.yours = true;
    switch (event.type) {
      case 'begin': // the call is up
        s.chooses = Boolean(event.chooses);
        break;
      case 'speech':
        s.hearing = event.on;
        if (event.on) s.spoke = true;
        break;
      case 'onset': // the provider heard you start, before any transcript
        s.turns = true;
        s.hearing = true;
        s.spoke = true;
        break;
      case 'turn_end': // ... and stop: its answer is owed, no quiet until it comes
        // ponytail: an answer that never comes holds the count until its
        // turn ends ('reply'); a timeout if a provider ever drops a turn.
        s.hearing = false;
        s.owed = !s.chooses;
        s.cut = false; // what it says next answers this, not the cut reply
        break;
      case 'heard': // your transcript is done: the turn's end only where
        // the provider reports none (Gemini); elsewhere it can come late
        s.hearing = false;
        if (!s.turns && !s.chooses) s.owed = true;
        break;
      case 'words': // words of yours: the count starts over - and the goodbye
        // is off, unless they were said before it began (a late transcript)
        s.nudged = 0;
        s.answered = true;
        if (!s.leaving || s.spoke) stay();
        break;
      case 'audio':
        s.talking = event.on;
        if (event.on) s.owed = false;
        if (event.on) s.answered = true;
        if (s.leaving) s.played = !event.on;
        break;
      case 'cut': // spoken over: no goodbye played out, and the goodbye is off
        s.talking = false;
        s.cut = true;
        stay();
        break;
      case 'reply': // a reply of hers begins or ends: no longer the cut one
        s.cut = false;
        s.owed = false;
        break;
      case 'goodbye': // its end_call - but a cut reply's "Talk soon." still comes in,
        // and one before you have been heard ends nothing: a local model
        // hung up with its greeting (the quiet's own goodbye is 'idle')
        if (s.yours && !s.leaving && !s.cut) {
          s.leaving = true;
          s.played = !s.talking; // a short "Bye." can have played before this came
          s.spoke = false;
        }
        break;
      case 'step':
        s.working = event.on;
        break;
      case 'mute':
        s.muted = event.on;
        if (event.on) s.hearing = false; // muted, you are not talking, whatever was last heard
        break;
      case 'idle': // the quiet clock ran out
        s.nudged += 1;
        if (s.nudged > 1) {
          s.leaving = true; // only cued: not played until it has said it
          s.spoke = false;
          out.cue = 'goodbye';
        } else {
          out.cue = 'check_in';
          out.quiet = 'fallback';
        }
        break;
      case 'leave': // not on you mid-sentence: words are transcribed after you stop
        if (s.hearing) out.leave = 'arm';
        else out.hangUp = true;
        return out;
      case 'grace':
        if (over(s)) out.hangUp = true;
        return out;
      default:
        return out;
    }
    if (s.leaving !== was.leaving) out.leave = s.leaving ? 'arm' : 'stop';
    if (counting(s) && (!counting(was) || event.type === 'begin' || event.type === 'words')) out.quiet = 'count';
    else if (!counting(s) && counting(was)) out.quiet = 'stop';
    if (over(s) !== over(was)) out.grace = over(s) ? 'arm' : 'stop';
    return out;
  };

  const callState = { start, next, typing, GRACE_MS, LEAVE_MS };
  if (typeof module === 'object') module.exports = callState;
  else window.callState = callState;
})();
