// The agent's card in a call (card.py): defines window.__meetingCard and
// answers getUserMedia before the page's own scripts run. __START__ is the
// card as it joins. The card's colors are the house's (teal on the dark
// card, for state and checks only). With nothing in flight it is the
// agent, centered: its picture, name and status. With a request in flight
// it presents it (``focus``): the agent small at the top left with its
// state, the question as the headline, what it is doing, then its answer
// in brief on a panel, or the card it drew there (``focus.card``, its
// picture handed over once as ``drawn``: tile.py); the others are pills
// along the foot (``pills``: up next, and earlier). Between requests, a page
// of hers (``page``: pages.py) takes the place of the question. The bottom
// right stays empty (but for a card she drew or a page, each as wide as
// the tile): Meet lays the host's own picture there. Drawn at twice the
// size (``SCALE``), for a sharp picture once Meet has compressed it.
(() => {
  const THEME = __THEME__;
  const W = 640, H = 360, TEAL = THEME.primary, DARK = THEME['base-200'];
  const LIGHT = THEME['base-content'], MUTED = THEME.neutral, PANEL = THEME['base-100'];
  const BORDER = THEME['base-300'], AMBER = THEME.warning, RED = THEME.error;
  const SCALE = 2;
  // Kept clear of the edges: Meet crops a tile to fit, and lays its own
  // controls over the bot's preview at the bottom.
  const M = 24;
  // The corner Meet lays the host's own picture over: a request's words and
  // pills keep out of it; a page or a card she drew does not.
  const PIP_W = 170, PIP_H = 100;
  const SAFE = 0.92;
  // A page or a card she drew runs to that margin at the sides, and stops
  // ``CUT`` short of it above and below: in a wide window Meet cuts there,
  // and lays her name over the foot. What is left between is ``ROOM``.
  const CUT = 20, ROOM = H - CUT * 2;
  // How high a card she draws is laid out, then drawn larger to fill that:
  // the least a full table or chart fits in (``chat_cards.TILE_ROWS``).
  const CARD_H = 288;
  // The panel under the question, left of that corner.
  const PANEL_W = W - M * 2 - PIP_W - 12;
  const card = __START__;
  // The bot's card is the page's own, never a frame's; a preview is drawn
  // where it is put.
  if (window.top !== window && !card.preview) return;
  const canvas = document.createElement('canvas');
  canvas.width = W * SCALE;
  canvas.height = H * SCALE;
  let picture = null, widest = 0;
  // Each card she drew, by its id, once its picture has loaded (``drawn``).
  // The least lately shown goes past ``MOST_PICTURES``: her pages draw a new
  // one every round, for as long as the call lasts.
  const drawnCards = new Map(), MOST_PICTURES = 20;
  function pictured(id) {
    const image = drawnCards.get(id);
    if (image && drawnCards.delete(id)) drawnCards.set(id, image);
    return image;
  }
  // Frames a second, steady whether or not the card changed: at two, and
  // in bursts, Meet left a change half drawn (the old card's ghost) or not
  // drawn at all. Each is drawn again: a canvas not drawn on sends nothing
  // however often a frame is asked of it, and Meet showed the agent's
  // initials until its card first changed. An unchanged card costs the
  // encoder next to nothing.
  const FPS = 10;
  const BEAT = 400;  // ms between the status dots

  function avatar(g, cx, cy, r) {
    g.save();
    g.beginPath();
    g.arc(cx, cy, r, 0, Math.PI * 2);
    g.clip();
    if (picture) {
      g.drawImage(picture, cx - r, cy - r, r * 2, r * 2);
    } else {
      g.fillStyle = TEAL;
      g.fillRect(cx - r, cy - r, r * 2, r * 2);
      g.fillStyle = DARK;
      g.font = `bold ${Math.round(r * 0.86)}px sans-serif`;
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      g.fillText(card.initials, cx, cy);
    }
    g.restore();
  }

  function idle(g) {
    const cx = W / 2;
    avatar(g, cx, 144, 84);
    g.textAlign = 'center';
    g.fillStyle = TEAL;
    g.font = '24px sans-serif';
    g.fillText(card.status, cx, 272);
    if (card.status === card.listening || card.status === card.starting) {
      // Dots after the word, a beat apart: something is happening on her
      // end. Drawn from where the word ends, so it never shifts.
      g.textAlign = 'left';
      const dots = Math.floor(performance.now() / BEAT) % 4;
      g.fillText('.'.repeat(dots), cx + g.measureText(card.status).width / 2, 272);
    }
  }

  // ``text`` in lines no wider than ``width``, at most ``most`` of them, the
  // last cut with an ellipsis where it runs on.
  function lines(g, text, width, most) {
    const words = text.split(/\s+/).filter(Boolean);
    const out = [];
    let line = '', at = 0;
    for (; at < words.length; at++) {
      const next = line ? `${line} ${words[at]}` : words[at];
      if (!line || g.measureText(next).width <= width) {
        line = next;
        continue;
      }
      out.push(line);
      line = words[at];
      if (out.length === most) {
        line = '';
        break;
      }
    }
    if (line) out.push(line);
    const last = out.length - 1;
    if (last >= 0 && (at < words.length || g.measureText(out[last]).width > width)) {
      let cut = out[last];
      while (cut && g.measureText(`${cut}\u2026`).width > width) cut = cut.slice(0, -1);
      out[last] = `${cut.trimEnd()}\u2026`;
    }
    return out;
  }

  // ``text`` on one line, cut to ``width``.
  const line1 = (g, text, width) => lines(g, text, width, 1)[0] || '';

  function write(g, text, x, y) {
    g.fillText(text, x, y);
    widest = Math.max(widest, x + g.measureText(text).width);
    return y;
  }

  function rounded(g, x, y, w, h, r) {
    g.beginPath();
    g.roundRect(x, y, w, h, r);
    g.fill();
  }

  // A card as the app's pages have them: a panel with its border.
  function box(g, x, y, w, h) {
    g.fillStyle = PANEL;
    rounded(g, x, y, w, h, 8);
    g.strokeStyle = BORDER;
    g.lineWidth = 1;
    g.stroke();
  }

  // The agent small at the top left with its state, a label under it
  // (``kind``), and the headline under that, in at most ``most`` lines;
  // where the next line goes.
  function heading(g, state, kind, headline, most) {
    const r = 13;
    avatar(g, M + r, M + r, r);
    g.textAlign = 'left';
    g.fillStyle = TEAL;
    g.font = '14px sans-serif';
    write(g, state, M + r * 2 + 10, M + 18);

    g.fillStyle = MUTED;
    g.font = '600 11px sans-serif';
    write(g, kind, M, M + 58);
    return title(g, headline, M + 88, 24, most);
  }

  // A headline in bold, wrapped to ``most`` lines from ``y``, ``x`` in from
  // both sides: where the next thing starts.
  function title(g, text, y, size, most, x = M) {
    g.textAlign = 'left';
    g.fillStyle = LIGHT;
    g.font = `600 ${size}px sans-serif`;
    for (const line of lines(g, text, W - x * 2, most)) y = write(g, line, x, y) + size + 6;
    return y;
  }

  // A request in flight, presented: the agent and its state at the top
  // left, the question, what it is doing (or its answer in brief, on a
  // panel), the others as pills along the foot.
  function working(g) {
    const focus = card.focus, width = W - M * 2;
    const drawnCard = pictured(focus.card);
    if (drawnCard) {
      cardPanel(g, drawnCard);
      return;
    }
    const steps = focus.steps ? ` · step ${focus.steps}` : '';
    const y = heading(g, `${card.status}${steps}`, 'QUESTION', focus.question, 2);

    if (focus.verdict) {
      panel(g, focus, y - 10);
    } else {
      // What it is doing, then what it is saying meanwhile, in its words.
      let at = y - 2;
      if (focus.step || !focus.voice) {
        g.fillStyle = TEAL;
        g.font = '15px sans-serif';
        const doing = focus.step ? `◌ ${focus.step}` : focus.status;
        write(g, line1(g, doing, width), M, at);
        at += 30;
      }
      if (focus.voice) {
        g.fillStyle = MUTED;
        g.font = 'italic 17px sans-serif';
        const room = PANEL_W;
        for (const line of lines(g, `“${focus.voice}”`, room, 2)) {
          at = write(g, line, M, at) + 24;
        }
      }
    }
    foot(g);
  }

  // A page of hers while she listens (``page``): the tile is the page's
  // alone, not her name or state, and all of it but what Meet may cut
  // (``SAFE``, ``CUT``). Its title, then the card she drew for it, or the
  // board of figures it is (``page.board``), or its text on a panel down to
  // the foot, each of its lines wrapped and the rest cut where it runs out.
  function paged(g) {
    const page = card.page, pad = 14, step = 23;
    const drawnCard = pictured(page.card);
    if (drawnCard) {
      cardPanel(g, drawnCard);
      return;
    }
    g.translate(0, CUT);
    const top = title(g, page.title, 24, 28, 1, 0) - 10;
    if (page.board) {
      (page.board.steps.length ? stepsPanel : boardPanel)(g, page.board);
      return;
    }
    if (!page.text) return;
    const h = ROOM - top;
    box(g, 0, top, W, h);
    g.fillStyle = LIGHT;
    g.font = '17px sans-serif';
    let y = top + pad + 15, left = Math.floor((h - pad) / step);
    for (const said of page.text.split('\n')) {
      if (left <= 0) break;
      const wrapped = lines(g, said, W - pad * 2, left);
      for (const line of wrapped) y = write(g, line, pad, y) + step;
      if (!wrapped.length) y += step;
      left -= Math.max(wrapped.length, 1);
    }
  }

  // How a part of a step stands: its color, how solid, and what its count
  // is written in.
  const STANDS = {
    done: [TEAL, 1, DARK],
    under_way: [TEAL, 0.5, LIGHT],
    check: [AMBER, 1, DARK],
    missed: [RED, 1, DARK],
    waiting: [BORDER, 1, LIGHT],
  };
  // ``pale``: how far toward white, from 0 to 1.
  function swatch(g, standing, pale, x, y, w, h) {
    const [color, solid] = STANDS[standing];
    for (const [fill, alpha] of [[PANEL, 1], [color, solid], [LIGHT, pale]]) {
      g.fillStyle = fill;
      g.globalAlpha = alpha;
      g.fillRect(x, y, w, h);
    }
    g.globalAlpha = 1;
  }
  // Steps: what each part is called, then a bar each, split into its parts
  // by how they stand, down to the foot.
  function stepsPanel(g, board) {
    g.fillStyle = MUTED;
    g.font = '14px sans-serif';
    write(g, line1(g, board.note, W), 0, 46);

    const legend = new Map(board.steps.flatMap(({ parts }) => parts.map((p) => [p.label, p.standing])));
    const order = Object.keys(STANDS);
    const called = [...legend].sort(([, a], [, b]) => order.indexOf(a) - order.indexOf(b));
    // Those that stand alike are told apart by shade, each paler than the last.
    const pales = new Map(called.map(([label, standing], i) =>
      [label, 1 - 0.6 ** (i - called.findIndex(([, other]) => other === standing))]));
    // Side by side; where they run over, the longest are cut until they fit.
    const mark = 18, gap = 18, space = W + gap - called.length * (mark + gap);
    const widths = called.map(([label]) => g.measureText(label).width);
    let cap = W, at = 0;
    while (widths.reduce((sum, w) => sum + Math.min(w, cap), 0) > space) cap--;
    called.forEach(([label, standing]) => {
      swatch(g, standing, pales.get(label), at, 60, 12, 12);
      const text = line1(g, label, cap);
      g.fillStyle = LIGHT;
      write(g, text, at + mark, 71);
      at += mark + g.measureText(text).width + gap;
    });

    const top = 86, name = 168, long = W - name;
    const step = (ROOM - top) / board.steps.length, tall = step - 5;
    const size = Math.max(12, Math.min(20, step * 0.56));
    const most = Math.max(1, ...board.steps.map(({ parts }) => parts.reduce((sum, part) => sum + part.count, 0)));
    board.steps.forEach(({ label, parts }, i) => {
      const y = top + step * i, base = y + tall / 2 + size * 0.36;
      g.textAlign = 'left';
      g.fillStyle = LIGHT;
      g.font = `${size}px sans-serif`;
      write(g, line1(g, label, name - 10), 0, base);
      g.fillStyle = PANEL;
      g.fillRect(name, y, long, tall);
      // Each as long as its share, and never too short to read its count.
      g.font = `600 ${size}px sans-serif`;
      const counted = parts.filter((part) => part.count);
      const wide = counted.map(({ count }) => Math.max(g.measureText(count).width + 8, (count / most) * long));
      const fit = Math.min(1, long / wide.reduce((sum, w) => sum + w, 0));
      let x = name;
      g.textAlign = 'center';
      counted.forEach(({ label, count, standing }, n) => {
        const w = wide[n] * fit, pale = pales.get(label);
        swatch(g, standing, pale, x, y, w - 1, tall);
        g.fillStyle = pale ? DARK : STANDS[standing][2];
        g.fillText(count, x + w / 2, base, w - 2);
        x += w;
      });
    });
  }

  // A board: large numbers across the tile, over the weeks' bars.
  function boardPanel(g, board) {
    const gap = 8, col = (W + gap) / board.stats.length;
    g.textAlign = 'center';
    board.stats.forEach((stat, i) => {
      const x = col * (i + 0.5) - gap / 2;
      box(g, x - (col - gap) / 2, 52, col - gap, 128);
      g.fillStyle = stat.alarm ? RED : LIGHT;
      g.font = '700 76px sans-serif';
      g.fillText(String(stat.value), x, 122);
      g.fillStyle = MUTED;
      g.font = '600 18px sans-serif';
      g.fillText(stat.label.toUpperCase(), x, 150);
      g.font = '14px sans-serif';
      g.fillText('was ' + stat.was, x, 172);
    });
    g.textAlign = 'left';
    if (board.note) {
      g.fillStyle = MUTED;
      g.font = '17px sans-serif';
      write(g, board.note, 0, 218);
      return;
    }
    // One scale for both rows, so they can be compared.
    const most = Math.max(1, ...board.rows.flatMap((row) => row.values));
    const label = 70, tall = 56, step = (W - label + gap) / board.rows[0].values.length;
    board.rows.forEach((row, i) => {
      const base = ROOM - (board.rows.length - 1 - i) * (tall + 12);
      g.fillStyle = MUTED;
      g.font = '600 13px sans-serif';
      write(g, row.label.toUpperCase(), 0, base);
      g.fillStyle = i ? TEAL : AMBER;
      row.values.forEach((value, at) => {
        const h = Math.max(2, (value / most) * tall);
        g.fillRect(label + step * at, base - h, step - gap, h);
      });
    });
  }

  // The answer in brief: its verdict, then a line of detail, kept left of
  // the host's corner.
  function panel(g, focus, top) {
    const w = PANEL_W, pad = 14;
    g.font = '600 17px sans-serif';
    const verdict = lines(g, focus.verdict, w - pad * 2, 2);
    g.font = '14px sans-serif';
    const detail = focus.detail ? lines(g, focus.detail, w - pad * 2, 2) : [];
    const h = pad + verdict.length * 22 + (detail.length ? 6 + detail.length * 19 : 0) + 8;
    box(g, M, top, w, h);
    let y = top + pad + 15;
    g.fillStyle = LIGHT;
    g.font = '600 17px sans-serif';
    for (const line of verdict) y = write(g, line, M + pad, y) + 22;
    g.fillStyle = MUTED;
    g.font = '14px sans-serif';
    y += 4;
    for (const line of detail) y = write(g, line, M + pad, y) + 19;
  }

  // The card she drew, the tile's alone and as big as fits: a chart or
  // table is read while she talks through it.
  function cardPanel(g, drawnCard) {
    const scale = Math.min(W / drawnCard.width, ROOM / drawnCard.height);
    const dw = drawnCard.width * scale, dh = drawnCard.height * scale;
    g.drawImage(drawnCard, (W - dw) / 2, (H - dh) / 2, dw, dh);
    widest = Math.max(widest, (W + dw) / 2);
  }

  // The other requests, a pill each along the foot: up next, then earlier
  // (checked, or crossed where it found nothing). What does not fit before
  // the host's corner is left off.
  function foot(g) {
    const stop = W - M - PIP_W - 12, base = H - M - 8;
    let x = M;
    for (const [label, marks] of [['Next', ['next']], ['Earlier', ['answered', 'failed']]]) {
      const pills = (card.pills || []).filter((p) => marks.includes(p.mark));
      if (!pills.length) continue;
      g.font = '12px sans-serif';
      g.fillStyle = MUTED;
      const labelled = g.measureText(label).width;
      if (x + labelled + 60 > stop) break;
      write(g, label, x, base);
      x += labelled + 10;
      for (const pill of pills) {
        const mark = pill.mark === 'answered' ? '✓ ' : pill.mark === 'failed' ? '✗ ' : '';
        g.font = '13px sans-serif';
        const room = Math.min(220, stop - x - 16 - g.measureText(mark).width);
        if (room < 50) break;
        const text = line1(g, pill.question, room);
        const w = 16 + g.measureText(mark + text).width;
        box(g, x, base - 17, w, 24);
        g.fillStyle = pill.mark === 'answered' ? TEAL : MUTED;
        write(g, mark, x + 8, base);
        g.fillStyle = LIGHT;
        write(g, text, x + 8 + g.measureText(mark).width, base);
        x += w + 8;
      }
      x += 8;
    }
  }

  function draw() {
    const g = canvas.getContext('2d');
    g.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    g.fillStyle = DARK;
    g.fillRect(0, 0, W, H);
    g.textBaseline = 'alphabetic';
    widest = 0;
    // Meet fills each viewer's window with the tile and cuts what hangs
    // over, so every screen keeps to the middle of it.
    g.translate(W * (1 - SAFE) / 2, H * (1 - SAFE) / 2);
    g.scale(SAFE, SAFE);
    (card.focus ? working : card.page ? paged : idle)(g);
  }

  // Whether the host's corner is empty: nothing drawn but the card.
  function cornerClear() {
    const g = canvas.getContext('2d');
    const x = (W - M - PIP_W) * SCALE, y = (H - M - PIP_H) * SCALE;
    const seen = g.getImageData(x, y, canvas.width - x, canvas.height - y).data;
    const dark = [1, 3, 5].map((at) => parseInt(DARK.slice(at, at + 2), 16));
    for (let i = 0; i < seen.length; i += 4) {
      if (seen[i] !== dark[0] || seen[i + 1] !== dark[1] || seen[i + 2] !== dark[2]) return false;
    }
    return true;
  }

  // An image from ``src``, handed to ``keep`` once loaded, then drawn.
  function load(src, keep) {
    if (!src) return;
    const image = new Image();
    image.onload = () => { keep(image); draw(); };
    image.src = src;
  }
  // A preview (``card.preview_document``): the canvas on the page, drawn
  // once; no camera or microphone.
  if (card.preview) {
    canvas.style.width = '100%';
    document.body.append(canvas);
    draw();
    return;
  }
  const video = canvas.captureStream(0).getVideoTracks()[0];
  // Sent as detail (a slide, not a face): as motion, the encoder never
  // refined a still card, and the last one stayed behind it as a ghost.
  video.contentHint = 'detail';
  let voice = null, mic = null, until = 0, keys = null;
  setInterval(() => { draw(); video.requestFrame(); typing(); }, 1000 / FPS);
  const playing = new Set();  // what is playing or queued, to cut off
  function microphone() {
    if (!voice) {
      voice = new AudioContext();
      mic = voice.createMediaStreamDestination();
    }
    return mic;
  }
  function bytes(encoded) {
    return Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0));
  }
  // Every sound into the mic plays after what is already playing (a line
  // said and a live voice's pieces alike); how long is still to play.
  function queue(sound) {
    const source = voice.createBufferSource();
    source.buffer = sound;
    source.connect(mic);
    const at = Math.max(voice.currentTime, until);
    playing.add(source);
    source.onended = () => playing.delete(source);
    source.start(at);
    until = at + sound.duration;
    return until - voice.currentTime;
  }
  // Its working sound into the mic (taps.js, read in ahead of this where
  // on) while it works on the request in focus and nothing it says plays.
  function typing() {
    const working = card.focus?.working && window.workingSound;
    if (!working || (voice && until > voice.currentTime)) return keys?.stop();
    const out = microphone();
    keys ??= window.workingSound(card.sound, voice, out);
    if (!keys) return;
    voice.resume();
    keys.start();
  }
  window.__meetingCard = {
    show(update) {
      // A card she drew is kept by its id, not on the card it shows.
      const {drawn, ...shown} = update;
      Object.assign(card, shown);
      if ('image' in shown) {
        picture = null;
        load(shown.image, (image) => { picture = image; });
      }
      if (drawn) load(drawn.picture, (image) => {
        drawnCards.set(drawn.id, image);
        if (drawnCards.size > MOST_PICTURES) drawnCards.delete(drawnCards.keys().next().value);
      });
      draw();
    },
    async speak(audio) {
      microphone();
      await voice.resume();
      return queue(await voice.decodeAudioData(bytes(audio).buffer));
    },
    async stream(pcm, rate) {
      microphone();
      await voice.resume();
      const raw = bytes(pcm);
      const samples = new Int16Array(raw.buffer, 0, raw.length >> 1);
      const sound = voice.createBuffer(1, samples.length, rate);
      const level = sound.getChannelData(0);
      for (let i = 0; i < samples.length; i++) level[i] = samples[i] / 32768;
      return queue(sound);
    },
    silence() {
      for (const source of playing) source.stop();
      playing.clear();
      until = 0;
    },
    picture() { return canvas.toDataURL(); },
    // Whether the card she drew is up on the panel (its picture loaded).
    panelShown() { return drawnCards.has((card.focus ?? card.page)?.card); },
    // What a card she draws is pictured at: the shape it is drawn in, its
    // scale.
    panel() { return {width: CARD_H * W / ROOM, height: CARD_H, scale: SCALE * SAFE * ROOM / CARD_H}; },
    typing() { return Boolean(keys?.on); },
    // How far right the last drawing's text reached: never past the card.
    widest() { return widest; },
    cornerClear,
  };
  const devices = navigator.mediaDevices;
  devices.getUserMedia = async (asked = {}) => {
    const tracks = [];
    if (asked.video && card.camera) tracks.push(video.clone());
    if (asked.audio) tracks.push(microphone().stream.getAudioTracks()[0].clone());
    if (!tracks.length) throw new DOMException('No camera', 'NotAllowedError');
    return new MediaStream(tracks);
  };
  const listed = [
    ['videoinput', 'card', 'Agent card'],
    ['audioinput', 'voice', 'Agent voice'],
    ['audiooutput', 'speaker', 'Agent speaker'],
  ].map(([kind, deviceId, label]) => {
    const device = {kind, deviceId, label, groupId: 'agent'};
    return {...device, toJSON: () => device};
  });
  devices.enumerateDevices = async () =>
    listed.filter((d) => d.kind !== 'videoinput' || card.camera);
  draw();
})()
