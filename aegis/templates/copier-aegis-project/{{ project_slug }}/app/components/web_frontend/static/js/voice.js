/* Talking to the assistant, beside the chat stream (chat.js).

   A spoken turn is the typed turn. The microphone records until it is
   pressed again, the recording is transcribed into the composer and sent
   through chat.js like anything typed.

   How the answer comes back is the server's, on the mic as data-voice:
   `reply` (voice_settings.Reply) and whether it is `heard` at all;
   `sound` is what plays while the assistant works and has said nothing
   yet (taps.js: keys, papers, or both). Any answer's Listen button plays
   it on demand.

   Nothing is recorded until the microphone is pressed - that is when the
   browser asks. The status line's wording lives in the surface partial's
   <template id="chat-mic-states">; the server's own refusals arrive as
   text. Audio is never kept.

   The phone beside the microphone is a live call (the end of this file):
   one path for every engine, over the chat mount's WebSocket. */
(() => {
  const LIMIT_MS = 2 * 60 * 1000; // a question, not a dictation
  const QUIET_MS = 8000; // typing stops this long after a turn with nothing to say
  let recorder = null;
  let speakReply = false; // the turn in flight is heard once it settles
  let live = false; // the turn in flight is heard as it is written
  let pending = ''; // streamed text not yet a whole sentence
  const queue = []; // sentences fetched ahead, played in order
  let current = null;
  let player = null;
  let playing = null; // the Listen button whose audio is playing

  const mic = () => document.getElementById('chat-mic');
  const box = () => chatComposer()?.querySelector('textarea');
  // How it is heard: on the mic, or the phone where there is none (the stage).
  const voice = () => JSON.parse((mic() || phone())?.dataset.voice || '{}');

  // A status line's wording, from the surface partial's template.
  const phrase = (state) => document.getElementById('chat-mic-states')
    ?.content.querySelector(`[data-state="${state}"]`);
  const say = (state, text) => {
    const status = document.getElementById('chat-mic-status');
    if (!status) return;
    status.textContent = text ?? (state && phrase(state)?.textContent) ?? '';
  };

  const pressed = (on) => mic()?.setAttribute('aria-pressed', String(on));
  // What a voice control is doing: idle, recording, thinking, speaking. The
  // page draws each state (the voice_states macro); this only sets it.
  const show = (control, state) => control?.setAttribute('data-state', state);
  // The mic's state, with the status line that reads it out.
  const mood = (state) => {
    show(mic(), state);
    if (state === 'thinking' || state === 'speaking') say(state);
    if (state === 'idle') say(null);
  };

  // --- Working: its working sound until it speaks (taps.js) ----------------
  let ear = null; // the AudioContext, made on the mic press that allows it
  let keys = null;
  let quiet = null;
  // Only once the wait is long enough to notice: on a call nearly every
  // answer is owed a moment, and a burst of taps before each was noise.
  const TYPING_AFTER_MS = 1500;
  let typingSoon = null;
  const startTyping = () => {
    if (!ear || typingSoon !== null || keys?.on) return;
    typingSoon = setTimeout(() => {
      typingSoon = null;
      keys ??= workingSound(voice().sound, ear, ear.destination);
      if (!keys) return; // "none"
      ear.resume();
      keys.start();
    }, TYPING_AFTER_MS);
  };
  const stopTyping = () => {
    clearTimeout(quiet);
    clearTimeout(typingSoon);
    typingSoon = null;
    keys?.stop();
  };

  // The first sound of the voice ends the typing and shows it speaking -
  // on ``control`` (a speaker button) and, for a reply, on the mic.
  const voiced = (url, control = null, reply = true) => {
    const audio = new Audio(url);
    audio.addEventListener('playing', () => {
      stopTyping();
      show(control, 'speaking');
      if (reply) mood('speaking');
    });
    return audio;
  };

  // --- Hearing --------------------------------------------------------------
  const extension = (type) =>
    type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm';

  // What was heard goes straight out, as if typed and sent. While a turn is
  // still streaming the box is locked, so it waits there to be sent. The
  // composer carries data-spoken until the post goes out, so the answer
  // comes back as the server's reply says.
  const place = (text) => {
    const input = box();
    if (!input) return;
    input.value = input.value.trim() ? `${input.value.trim()} ${text}` : text;
    input.dispatchEvent(new Event('input', { bubbles: true })); // Alpine's x-model
    input.form.dataset.spoken = '';
    say(null);
    if (input.disabled) return;
    input.form.requestSubmit();
  };

  const transcribe = async (blob, url) => {
    say('transcribing');
    const body = new FormData();
    body.append('audio', blob, `speech.${extension(blob.type)}`);
    try {
      const answer = await fetch(url, { method: 'POST', body });
      const data = await answer.json().catch(() => ({}));
      if (answer.ok && data.text) return place(data.text);
      mic()?.setAttribute('data-state', 'idle');
      if (data.error) say(null, data.error);
      else say('offline');
    } catch (_) {
      mic()?.setAttribute('data-state', 'idle');
      say('offline');
    }
  };

  // The microphone, once the browser allows it; ``needs`` is what the
  // caller records with (MediaRecorder, an AudioWorklet), so a browser
  // without it is told so rather than failing later.
  const microphone = async (needs) => {
    if (!navigator.mediaDevices?.getUserMedia || !needs) {
      say('unsupported');
      return null;
    }
    try {
      return await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      say(e.name === 'NotAllowedError' ? 'denied' : 'unsupported');
      return null;
    }
  };

  const start = async (button) => {
    const stream = await microphone(window.MediaRecorder);
    if (!stream) return;
    const chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.addEventListener('dataavailable', (event) => { if (event.data.size) chunks.push(event.data); });
    recorder.addEventListener('stop', () => {
      for (const track of stream.getTracks()) track.stop();
      clearTimeout(recorder._limit);
      const type = recorder.mimeType || 'audio/webm';
      recorder = null;
      pressed(false);
      mic()?.setAttribute('data-state', 'thinking');
      transcribe(new Blob(chunks, { type }), button.dataset.transcripts);
    });
    recorder.start();
    recorder._limit = setTimeout(() => recorder?.stop(), LIMIT_MS);
    pressed(true);
    mic()?.setAttribute('data-state', 'recording');
    say('recording');
  };

  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('#chat-mic');
    if (!button) return;
    // A browser only lets a page make sound after a press: this is that press.
    ear ??= new AudioContext();
    if (recorder) recorder.stop();
    else {
      hush();
      start(button);
    }
  });

  // --- Speaking ---------------------------------------------------------------
  const stop = () => {
    if (player?.reply) mood('idle');
    mentions.along(player?.answer, null);
    player?.pause();
    if (player) URL.revokeObjectURL(player.src);
    playing?.setAttribute('aria-pressed', 'false');
    show(playing, 'idle');
    player = null;
    playing = null;
  };

  // The audio at ``url``, fetched whole before it plays: a refusal is told
  // (the route's ``detail``, app.js's apiDetail), where an <audio> given
  // the URL would only stop.
  const fetched = async (url) => {
    const answer = await fetch(url).catch(() => {
      throw new Error(NETWORK_ERROR);
    });
    if (!answer.ok) {
      throw new Error(apiDetail({ responseText: await answer.text(), status: answer.status }));
    }
    return URL.createObjectURL(await answer.blob());
  };

  // ``reply``: the answer to a spoken turn, so the mic shows it too; a
  // Listen shows only on its own button.
  const play = async (button, reply = false) => {
    const again = playing === button;
    stop();
    if (again) return; // pressing a playing Listen button stops it
    // A form's preview speaks the form's current fields, unsaved.
    const form = 'speakForm' in button.dataset && button.closest('form');
    const query = form ? `?${new URLSearchParams(new FormData(form))}` : '';
    show(button, 'thinking'); // fetching and synthesizing
    playing = button;
    button.setAttribute('aria-pressed', 'true');
    let src;
    try {
      src = await fetched(`${button.dataset.speak}${query}`);
    } catch (e) {
      if (playing !== button) return; // stopped, or another pressed, meanwhile
      stop();
      if (reply) mood('idle');
      toast(e.message, 'error');
      return;
    }
    if (playing !== button) return URL.revokeObjectURL(src);
    player = voiced(src, button, reply);
    player.reply = reply;
    // Its card follows along as it plays (mentions.js).
    player.answer = button.closest('[data-role=assistant]');
    player.addEventListener('timeupdate', function () {
      if (Number.isFinite(this.duration)) mentions.along(this.answer, this.currentTime / this.duration);
    });
    player.addEventListener('ended', stop);
    player.addEventListener('error', function () {
      if (player !== this) return; // stopped already
      // The browser's own why (a policy refusing it, a format it cannot
      // read): the toast says only that it failed.
      console.error('voice: could not play', button.dataset.speak, this.error?.message);
      stop();
      toast('This audio could not be played', 'error');
    });
    player.play().catch(stop); // autoplay refused: the button still works
  };

  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('[data-speak]');
    if (!button) return;
    hush();
    play(button);
  });

  // --- Live: each sentence as it is written -----------------------------------
  // Fetched as soon as it is whole (the server synthesizes while the one
  // before plays) and played in order.
  let told = false; // a sentence that could not be said, told once a turn
  const tell = (why) => {
    if (!told) toast(why, 'error');
    told = true;
  };
  const next = async () => {
    const fetching = queue.shift();
    current = fetching || null; // the sentence in hand, fetching or playing
    if (!fetching) {
      if (!live && !pending) mood('idle'); // it has finished
      return;
    }
    const src = await fetching.catch((e) => {
      if (current === fetching) tell(e.message);
    });
    if (current !== fetching) return src && URL.revokeObjectURL(src); // hushed
    if (!src) return next();
    const audio = voiced(src);
    current = audio;
    const done = () => {
      URL.revokeObjectURL(src);
      if (current === audio) next();
    };
    audio.addEventListener('ended', done);
    audio.addEventListener('error', () => {
      if (current === audio) tell('The answer could not be said aloud');
      done();
    });
    audio.play().catch(done);
  };
  const enqueue = (text) => {
    if (!text.trim()) return;
    const fetching = fetched(`${mic().dataset.say}?text=${encodeURIComponent(text)}`);
    fetching.catch(() => {}); // told when its turn comes, not as unhandled
    queue.push(fetching);
    if (!current) next();
  };
  // A sentence ends at . ! or ? before a space, or at a line break (a list
  // item or a heading has no full stop).
  const ENDS = /[.!?](?=\s)|\n/;
  // The sentence ``text`` ends on, by the same rule.
  const lastSentence = (text) => text.trim().split(ENDS).pop().trim();
  const cut = () => {
    for (let at = pending.search(ENDS); at !== -1; at = pending.search(ENDS)) {
      enqueue(pending.slice(0, at + 1));
      pending = pending.slice(at + 1);
    }
  };
  const flush = () => {
    enqueue(pending);
    pending = '';
  };
  const hush = () => {
    live = false;
    pending = '';
    for (const fetching of queue.splice(0)) fetching.then(URL.revokeObjectURL, () => {});
    if (current instanceof Audio) {
      current.pause();
      URL.revokeObjectURL(current.src);
    }
    current = null;
    stopTyping();
    mood('idle');
  };
  document.addEventListener('chat:text', (event) => {
    if (!live) return;
    pending += event.detail;
    cut();
  });
  // Anything written before a tool call is said before the tool runs.
  document.addEventListener('chat:tool', () => {
    if (live) flush();
  });
  document.addEventListener('chat:end', () => {
    if (live) flush();
    live = false;
    if (!current && !queue.length && !speakReply) mood('idle');
    // A turn that ends with nothing to say (failed, or silent) must not
    // leave the typing - or the spinner - running.
    clearTimeout(quiet);
    quiet = setTimeout(() => {
      stopTyping();
      if (!current && !player) mood('idle');
    }, QUIET_MS);
  });

  // A turn sent from a transcript is answered aloud where the server says
  // its reply is heard, in its chosen way; the composer's data-heard tells
  // the stream (chat.js), for the length it is heard at. A typed turn, or
  // one whose reply is written, is not.
  document.body.addEventListener('htmx:configRequest', (event) => {
    const form = event.detail.elt;
    if (form.id !== 'chat-composer') return;
    const spoken = 'spoken' in form.dataset;
    delete form.dataset.spoken;
    const { reply, heard } = voice();
    const aloud = spoken && heard;
    form.toggleAttribute('data-heard', aloud);
    live = aloud && reply === 'live';
    speakReply = aloud && !live;
    told = false;
    say(null);
    if (!aloud) {
      if (spoken) mood('idle'); // written: the mic is done
      return;
    }
    mood('thinking');
    startTyping();
  });
  // The settled answer is swapped in over the streaming bubble (chat.js);
  // that is the moment it can be heard.
  document.body.addEventListener('htmx:load', (event) => {
    const button = speakReply && event.detail.elt.matches?.('[data-role=assistant]')
      && event.detail.elt.querySelector('[data-speak]');
    if (!button) return;
    speakReply = false;
    play(button, true);
  });

  // --- A live call: one path for every engine ------------------------------
  // The server holds the engine's session; this page carries the audio over
  // the mount's WebSocket. The mic is captured at the model's input rate (an
  // AudioWorklet, mic-worklet.js) and sent as PCM16; the voice comes back as
  // PCM16 at its output rate and is scheduled gap-free. The server says what
  // the call is doing in small JSON events; the thread reloads as each turn
  // is saved, steps and cards and all. What the call does next is its rules'
  // (call-state.js): every event goes through ``happen``.
  let call = null;
  const phone = () => document.getElementById('chat-live');
  const callBar = () => document.getElementById('chat-call');
  const FRAME = 640; // samples a frame: 40ms at 16 kHz
  const MUTE_TAIL_MS = 1500; // past Gemini's 800ms end of speech
  // How long a saved turn takes to land before the thread is reloaded.
  const SAVE_MS = 1500;
  const engaged = (control) => {
    show(control, 'thinking');
    control.setAttribute('aria-pressed', 'true');
  };
  const hangUp = () => {
    if (!call || call.closing) return;
    call.closing = true;
    for (const track of call.stream.getTracks()) track.stop();
    call.ws.close();
    call.mic?.close();
    call.speaker?.close();
    // A turn saved as the call closed never reached this page.
    showSaved(call.conversation);
    for (const timer of ['audioEnd', 'idle', 'leave', 'grace', 'unring']) clearTimeout(call[timer]);
    unring();
    unfollow();
    stopTyping();
    stopBar();
    show(phone(), 'idle');
    phone()?.setAttribute('aria-pressed', 'false');
    say(null);
    call = null;
  };
  // --- The call bar: the composer row gives way to it for the call. The
  // cost is the server's: its voice (ticked here at the engine's rate a
  // second where it bills by time, else priced as each turn is saved) and
  // its thinking (the turns it handed off), the split on hover.
  const field = (name) => callBar()?.querySelector(`[data-call-${name}]`);
  const showCost = () => {
    if (!field('cost') || call.voice == null) return;
    field('cost').textContent = formatValue(call.voice + call.thinking, 'money');
    const split = clone('chat-call-split');
    split.querySelector('[data-call-voice]').textContent = formatValue(call.voice, 'money');
    split.querySelector('[data-call-thinking]').textContent = formatValue(call.thinking, 'money');
    field('cost').title = split.textContent;
  };
  const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
  const tick = () => {
    if (!call || !field('timer')) return; // no chat on screen to show it in
    // The clock from its pickup; the cost from the call coming up, when the
    // engine started billing.
    const now = Date.now();
    field('timer').textContent = clock(call.answeredAt ? (now - call.answeredAt) / 1000 : 0);
    if (call.engine?.per_second) {
      call.voice = ((now - call.started) / 1000) * call.engine.per_second;
      showCost();
    }
    if (call.state.nudged) sayState(); // the countdown
  };
  // The call bar in the composer's place, as the call stands: drawn as
  // it starts and again in a chat that comes in mid-call (``reattach``).
  const paintBar = () => {
    if (chatComposer()) chatComposer().hidden = true;
    if (!callBar()) return;
    callBar().hidden = false;
    // The engine and cost are drawn for an operator only (``operator``).
    if (field('engine')) field('engine').textContent = call.engine?.label || '';
    if (field('cost-later')) field('cost-later').hidden = call.voice != null;
    if (field('cost')) field('cost').textContent = '';
    showCost();
    tick();
  };
  const startBar = (engine) => {
    call.started = Date.now();
    call.engine = engine;
    call.voice = engine?.per_second ? 0 : null; // token-priced: from its first saved turn
    call.thinking = 0;
    call.ticker = setInterval(tick, 1000);
    paintBar();
  };
  const stopBar = () => {
    clearInterval(call?.ticker);
    muted(false);
    if (callBar()) callBar().hidden = true;
    if (chatComposer()) chatComposer().hidden = false;
  };
  // Mute: your voice stops going out (after a moment of silence, ``listen``),
  // and the quiet is not counted meanwhile - muting is on purpose.
  const muted = (on) => {
    document.getElementById('chat-mute')?.setAttribute('aria-pressed', String(on));
    if (!call) return;
    call.mutedAt = on ? Date.now() : null;
    for (const track of call.stream.getAudioTracks()) track.enabled = !on;
    happen({ type: 'mute', on });
  };
  // What just happened on the call, put through its rules (call-state.js),
  // and what they say to do: the quiet clock, the goodbye's timers, a cue
  // for the assistant, the hang-up.
  const arm = (name, ms) => {
    clearTimeout(call[name]);
    call[name] = ms == null ? null : setTimeout(() => happen({ type: name }), ms);
  };
  const happen = (event) => {
    if (!call || call.closing) return;
    const was = call.state;
    const out = callState.next(was, event);
    const now = out.state;
    call.state = now;
    if (out.quiet) {
      arm('idle', out.quiet === 'stop' ? null : now.quietMs);
      call.quietEnds = out.quiet === 'count' ? Date.now() + now.quietMs : null;
    }
    if (out.leave) arm('leave', out.leave === 'arm' ? callState.LEAVE_MS : null);
    if (out.grace) arm('grace', out.grace === 'arm' ? callState.GRACE_MS : null);
    // A line into the quiet: the server's, named.
    if (out.cue) call.ws.send(JSON.stringify({ type: 'cue', line: out.cue }));
    if (out.hangUp) return hangUp();
    // Picked up: its first word, or yours where its opening never came.
    if (now.answered && !was.answered) {
      unring();
      call.answeredAt = Date.now();
      call.ws.send(JSON.stringify({ type: 'answered' })); // you are heard from here
    }
    // Redrawn on a change it shows: a step's own label too; the quiet's
    // re-arming only once it is a countdown.
    const changed = ['talking', 'working', 'owed', 'muted', 'nudged', 'answered'].some(
      (key) => now[key] !== was[key],
    );
    if (changed || event.type === 'begin' || event.type === 'step' || (out.quiet && now.nudged)) draw();
  };
  // The call as it stands: speaking, working (the typing under it, once it
  // has answered: ``callState.typing``), or listening.
  const draw = () => {
    const { talking, answered } = call.state;
    const typing = callState.typing(call.state);
    show(phone(), !answered ? 'thinking' : talking ? 'speaking' : typing ? 'working' : 'recording');
    show(callBar(), answered ? 'live' : 'ringing');
    if (typing) startTyping();
    else stopTyping();
    sayState();
  };
  // The status line: the quiet counted down to the hang-up once it has
  // checked in (a pause to think is no warning), muted, the step it is
  // running (as the relay names it and the trail will), your turn heard, or
  // listening.
  const sayState = () => {
    const { nudged, muted: mute, working, owed, answered } = call.state;
    const left = nudged && call.quietEnds && Math.ceil((call.quietEnds - Date.now()) / 1000);
    if (left > 0) {
      const line = phrase('hanging-up').cloneNode(true);
      line.querySelector('[data-countdown]').textContent = left;
      return say(null, line.textContent);
    }
    if (!answered && !mute) return say('ringing');
    say(mute ? 'muted' : working ? 'working' : owed ? 'thinking' : 'live', working ? call.step : null);
  };
  // A step it runs (the relay names it), and the end of its steps.
  const stepping = (step) => {
    call.step = step;
    happen({ type: 'step', on: true });
  };
  const stepped = () => {
    call.step = null;
    happen({ type: 'step', on: false });
  };
  // A drawn card's new place: the stage's (stage.js), else the thread's foot.
  const cardSlot = () => window.chatStage?.slot() ?? chatThread()?.appendChild(clone('chat-live-card'));
  // The card she drew for the answer she is giving, wherever it is now:
  // in its live slot, or in the saved turn that replaced it while she was
  // still talking (saved when written, heard after). One she drew for an
  // earlier answer is never it. On the stage nothing replaces its slot.
  const drawnCard = () => {
    if (!call?.drawn) return null;
    if (!chatThread()) return call.slot?.querySelector(mentions.CARD) ?? null;
    return [...chatThread().querySelectorAll(`${mentions.CARD}[hx-get^="${call.drawn}"]`)].pop() || null;
  };
  // Its reply is done: no longer the cut one, and its steps with it.
  const replied = () => {
    happen({ type: 'reply' });
    stepped();
  };
  // Its audio as you hear it, done ``ms`` after the last of it.
  const heardOut = (ms) => {
    happen({ type: 'audio', on: true });
    clearTimeout(call.audioEnd);
    call.audioEnd = setTimeout(() => {
      happen({ type: 'audio', on: false });
      unlight(); // she has stopped: the card back as it was drawn
    }, ms);
  };
  // The thread, reloaded so a saved turn shows with its steps and cards.
  const showTurns = (id) => {
    if (!id || !phone() || !chatThread()) return; // no chat on screen to show it in
    setConversation(id);
    htmx.ajax('GET', phone().dataset.thread + id, { target: chatThread(), swap: 'innerHTML' });
  };
  // Not over what the reader did meanwhile: an answer being written, or
  // another conversation opened.
  const showSaved = (id) => setTimeout(() => {
    if (conversationId() === id && !chatThread()?.querySelector('[data-stream]')) showTurns(id);
  }, SAVE_MS);
  // The stage goes back to the page it came from, and the browser shows that
  // page as it was before the call: the conversation it leaves on is kept
  // for that page, which shows it now, and again once a last turn is saved.
  const STAGED = 'chat-staged';
  window.addEventListener('pagehide', () => {
    if (window.chatStage && conversationId()) sessionStorage.setItem(STAGED, conversationId());
  });
  window.addEventListener('pageshow', () => {
    const id = !window.chatStage && sessionStorage.getItem(STAGED);
    if (!id) return;
    sessionStorage.removeItem(STAGED);
    showTurns(id);
    showSaved(id);
  });
  const pcm16 = (samples) => {
    const out = new Int16Array(samples.length);
    for (let i = 0; i < samples.length; i++) out[i] = Math.max(-1, Math.min(1, samples[i])) * 0x7fff;
    return out.buffer;
  };
  const listen = async (rate) => {
    call.mic = new AudioContext({ sampleRate: rate });
    await call.mic.audioWorklet.addModule(phone().dataset.worklet);
    const node = new AudioWorkletNode(call.mic, 'mic-pcm');
    let batch = [];
    node.port.onmessage = ({ data }) => {
      if (!call || call.ws.readyState !== WebSocket.OPEN) return;
      // Muted, a moment of silence still goes, for Gemini to hear you stop
      // (or its turn for you never ends); then nothing - audio in is billed.
      if (call.mutedAt && Date.now() - call.mutedAt > MUTE_TAIL_MS) {
        batch = [];
        return;
      }
      batch.push(...data);
      if (batch.length < FRAME) return;
      call.ws.send(pcm16(batch));
      batch = [];
    };
    call.mic.createMediaStreamSource(call.stream).connect(node);
  };
  // How much of her voice is queued here, not yet played, in seconds.
  const queued = () => (call?.speaker ? Math.max(0, call.playhead - call.speaker.currentTime) : 0);
  // The voice, each chunk queued behind the last; the call shows it
  // speaking until the queue has played out.
  const voiceChunk = (data) => {
    if (!call) return;
    call.received += data.byteLength; // a chunk not played is passed over all the same
    if (!call.speaker) return;
    const samples = new Int16Array(data);
    const buffer = call.speaker.createBuffer(1, samples.length, call.speaker.sampleRate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 0x8000;
    const node = call.speaker.createBufferSource();
    node.buffer = buffer;
    node.connect(call.speaker.destination);
    const at = Math.max(call.speaker.currentTime, call.playhead);
    node.start(at);
    call.playhead = at + buffer.duration;
    call.sources.push(node);
    if (call.words) lightAlong(call.words, at, buffer.duration);
    node.onended = () => { if (call) call.sources = call.sources.filter((s) => s !== node); };
    heardOut(queued() * 1000 + 300);
  };
  // The card's lighting still to come, dropped: never to be heard.
  const unfollow = () => {
    call.follows.forEach(clearTimeout);
    call.follows = [];
    call.words = null;
  };
  // The card she is speaking over, nothing on it lit.
  const unlight = () => {
    const card = drawnCard();
    if (card) mentions.light(card, null);
  };
  // Her words lit across the voice made for them, which plays from ``at``
  // for ``seconds``: each part she names as she reaches it, at an even
  // pace (no word timings), and her line on her speaker tile as it starts.
  // A part stays lit for the sentence that names it, no longer.
  const lightAlong = (words, at, seconds) => {
    call.words = null;
    const { said, from } = words;
    const lead = Math.max(0, at - call.speaker.currentTime);
    const later = (delay, then) => call.follows.push(setTimeout(then, delay * 1000));
    later(lead, () => {
      unlight();
      window.chatStage?.saying(lastSentence(said));
    });
    const card = drawnCard();
    for (const name of card ? mentions.paced(card, said, from) : []) {
      later(lead + seconds * name.share, () => mentions.light(card, name.key));
    }
  };
  // Talked over: how much of her voice has played, as the server counts it
  // (all it sent, less what is still queued here), so her turn is cut
  // there. Her voice comes faster than it plays: only the page knows. What
  // has not played goes when the server says it was cut (``interrupted``).
  const heardTo = () => {
    const ahead = queued();
    if (!ahead) return;
    const unplayed = 2 * Math.ceil(ahead * call.speaker.sampleRate);
    call.ws.send(JSON.stringify({ type: 'played', bytes: Math.max(0, call.received - unplayed) }));
  };
  // Spoken over: what was not yet heard is dropped.
  const interrupted = () => {
    for (const node of call.sources) try { node.stop(); } catch (_) {}
    unfollow();
    call.sources = [];
    call.playhead = 0;
    clearTimeout(call.audioEnd);
    happen({ type: 'cut' });
  };
  const relayed = async (event) => {
    if (!call) return;
    if (event.type === 'ready') {
      call.ready = true;
      call.conversation = event.conversation_id;
      setConversation(event.conversation_id);
      call.speaker = new AudioContext({ sampleRate: event.output_rate });
      try {
        await listen(event.input_rate);
      } catch (e) {
        console.warn('[live]', e);
        hangUp();
        return say('unsupported');
      }
      startBar(event.engine);
      call.unring = setTimeout(unring, event.deaf_for * 1000);
      happen({ type: 'begin', chooses: event.chooses });
    } else if (event.type === 'interrupted') {
      interrupted();
    } else if (event.type === 'hearing') {
      happen({ type: 'speech', on: true }); // your first transcribed words: you
      happen({ type: 'words' });
    } else if (event.type === 'onset' || event.type === 'turn_end') {
      if (event.type === 'onset') heardTo();
      if (event.type === 'turn_end') call.drawn = call.slot = null; // a new question: no card yet
      happen({ type: event.type });
    } else if (event.type === 'heard') {
      call.drawn = call.slot = null; // a new question (Gemini's end of it): no card yet
      happen({ type: 'heard' });
    } else if (event.type === 'hang_up') {
      happen({ type: 'goodbye' });
    } else if (event.type === 'ended') {
      // The server ended it (its longest, a check refused): why, under the
      // composer, which carries on the same conversation in text.
      hangUp();
      say(null, event.reason);
    } else if (event.type === 'notice') {
      toast(event.text, 'error'); // her voice stopped; the call goes on
    } else if (event.type === 'working') {
      stepping(event.label);
    } else if (event.type === 'done') {
      replied();
    } else if (event.type === 'saying') {
      // Lit as it is heard, not as it is written: her words come just
      // ahead of the voice made for them (chat_live_relay.tell), lit across
      // it as it plays (``lightAlong``). Words no voice follows (an engine
      // that sends its transcript after its audio) light once what is
      // queued has played.
      const said = event.text;
      const before = call.saidSoFar ?? '';
      const from = call.words?.from ?? (said.startsWith(before) ? before.length : 0);
      const words = { said, from };
      call.words = words;
      call.saidSoFar = said;
      call.follows.push(setTimeout(() => {
        if (call.words === words) lightAlong(words, call.speaker.currentTime, 0);
      }, queued() * 1000));
    } else if (event.type === 'card') {
      call.drawn = event.url; // what she names lights here (``drawnCard``)
      // A chart up while it is talked about; the saved turn replaces it.
      // One a question: drawn again, it takes the first one's place, as
      // the saved turn keeps only the last.
      if (!call.slot?.isConnected) call.slot = cardSlot();
      if (!call.slot) return; // no chat on screen: the saved turn has it
      const slot = call.slot;
      // On the stage, at the size it asks for (``data-card-size``).
      const size = slot.closest('[data-card-size]')?.dataset.cardSize;
      htmx.ajax('GET', size ? `${event.url}?size=${size}` : event.url, { target: slot, swap: 'innerHTML' })
        .then(() => window.chatStage?.loaded(slot));
    } else if (event.type === 'page') {
      pageAction(event); // chat.js: the same as a typed turn's
    } else if (event.type === 'looked') {
      stepped(); // the look is over; the saved turn shows in the thread
      showTurns(call.conversation);
    } else if (event.type === 'saved') {
      showTurns(call.conversation);
      if (event.cost == null) return; // an operator's call only
      if (!call.engine?.per_second) call.voice = event.cost; // else ticked
      call.thinking = event.thinking;
      showCost();
      if (field('cost-later')) field('cost-later').hidden = true;
    }
  };
  // A picture shown on the call (chat.js hands it over while the call bar
  // is up): it goes up the socket, and the server says what was seen.
  document.addEventListener('chat:show', ({ detail: image }) => {
    if (!call?.ready || call.closing) return;
    stepping();
    call.ws.send(JSON.stringify({ type: 'shown', image }));
  });
  // A call outlives the chat it began in: leave the Chat page and it keeps
  // talking. The chat that comes in next (the drawer, the Chat page again)
  // shows it as it stands, never an idle phone over a live call, so its
  // phone hangs up the call you can hear on purpose.
  const reattach = () => {
    if (!call || call.closing || !phone()) return;
    phone().setAttribute('aria-pressed', 'true');
    if (!call.ready) return show(phone(), 'thinking');
    paintBar();
    document.getElementById('chat-mute')?.setAttribute('aria-pressed', String(!!call.state.muted));
    draw();
  };
  document.body.addEventListener('htmx:load', (event) => {
    const elt = event.detail.elt;
    if (elt.id === 'chat-live' || elt.querySelector?.('#chat-live')) reattach();
  });
  // A phone's ringback (two tones, two seconds on, four off) while the call
  // comes up and the assistant reads its way to its opening: a bar alone
  // went unnoticed, and the silence read as broken (2026-12-06). Made here,
  // no file to fetch; the stop it hands back ends it (``unring``).
  const RING_HZ = [440, 480];
  const RING_CYCLES = 30; // three minutes, past any opening
  const ringback = () => {
    if (!ear) return null;
    ear.resume(); // taking the mic can suspend it (iOS Safari)
    const gain = ear.createGain();
    gain.gain.value = 0;
    gain.connect(ear.destination);
    const tones = RING_HZ.map((hz) => {
      const tone = ear.createOscillator();
      tone.frequency.value = hz;
      tone.connect(gain);
      tone.start();
      return tone;
    });
    const t0 = ear.currentTime;
    for (let i = 0; i < RING_CYCLES; i++) {
      gain.gain.setValueAtTime(0.04, t0 + i * 6);
      gain.gain.setValueAtTime(0, t0 + i * 6 + 2);
    }
    return () => {
      for (const tone of tones) tone.stop();
      gain.disconnect();
    };
  };
  // The ringback stopped: picked up, hung up, or the server hearing you
  // whether or not it has (``deaf_for``), so the tone never reaches a live mic.
  const unring = () => {
    call.ring?.();
    call.ring = null;
  };
  let dialing = false; // a second press while the mic is asked for dials nothing
  const dial = async (button) => {
    dialing = true;
    const stream = await microphone(window.AudioWorkletNode).finally(() => {
      dialing = false;
    });
    if (!stream) return;
    const url = new URL(button.dataset.relay, location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    if (conversationId()) url.searchParams.set('conversation_id', conversationId());
    url.searchParams.set('page', chatPage()); // as a typed turn says it
    const opening = document.getElementById('chat-stage')?.dataset.opening;
    if (opening) url.searchParams.set('opening', opening); // the stage's errand
    const ws = new WebSocket(url);
    ws.binaryType = 'arraybuffer';
    call = { ws, stream, sources: [], follows: [], playhead: 0, received: 0, state: callState.start(voice().idle * 1000) };
    call.ring = ringback();
    engaged(button);
    ws.addEventListener('message', ({ data }) => (typeof data === 'string' ? relayed(JSON.parse(data)) : voiceChunk(data)));
    // Closed with no word from the server (an end says why: ``ended``):
    // never reached, or dropped mid-call, as a killed webserver drops it.
    ws.addEventListener('close', () => {
      if (call?.ws !== ws || call.closing) return;
      const opened = call.ready;
      hangUp();
      say(opened ? 'dropped' : 'offline');
    });
  };
  document.addEventListener('click', (event) => {
    if (event.target.closest?.('#chat-mute')) return call && muted(!call.state.muted);
    if (event.target.closest?.('#chat-hang-up')) return hangUp();
    const button = event.target.closest?.('#chat-live');
    if (!button) return;
    ear ??= new AudioContext();
    if (call) return hangUp();
    if (dialing) return;
    hush();
    dial(button);
  });
})();
