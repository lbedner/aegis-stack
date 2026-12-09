/* The chat stream (partials/chat/surface.html).

   The page is server HTML; this owns only the live turn. The composer's
   post appends a user bubble and a streaming bubble carrying the text to
   send; this reads that bubble, POSTs to the mount's SSE route and
   renders the frames into it: `chunk` text through a typewriter, `tool`
   calls as trail rows, `page` actions on the page, `waiting` as the caption
   of a quiet stretch, `error` as a line. When the stream completes the
   stored message is swapped in over the bubble (server-rendered), so the
   client never renders a settled message.

   Transport is fetch + a streamed SSE body: chat needs a POST body, and
   EventSource is GET-only. Frames are `event: <name>` + `data: <json>`
   pairs separated by a blank line.

   Also here: `chatDrawer`, the drawer frame's Alpine state, and the
   surface's parts both this and voice.js reach. */

// Markup a script needs is cloned from a <template> in the surface
// partial, so styling has one home (the template), never a JS string.
function clone(id) {
  return document.getElementById(id).content.firstElementChild.cloneNode(true);
}
// The thread (streamed into, reloaded mid-call), the conversation it is,
// and the composer.
function chatThread() {
  return document.getElementById('chat-thread');
}
function chatConversation() {
  return document.getElementById('chat-conversation');
}
// The conversation's id, or null for a new one; and a new id kept.
function conversationId() {
  return chatConversation()?.value || null;
}
function setConversation(id) {
  const field = chatConversation();
  if (id && field) field.value = id;
}
function chatComposer() {
  return document.getElementById('chat-composer');
}
// The page the chat is on, which the mount's declaration is keyed by: a
// typed turn and a call each say it.
function chatPage() {
  return location.pathname;
}
// An agent's action on that page (``page_action``, checked against what
// the page declares before it is sent). One of the page's own carries its
// value and goes to the page's code as a `page-action` event on the part;
// the rest the chat applies: brought into view, and lit as a part named
// on a card is (``data-lit``, input.css), lit again from the start.
function pageAction({ action, target, value }) {
  const part = document.getElementById(target);
  if (!part) return;
  if (value !== undefined) {
    part.dispatchEvent(new CustomEvent('page-action', { bubbles: true, detail: { action, value } }));
    return;
  }
  revealTab(part); // app.js: a part in a tab not showing
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  part.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'start' });
  if (action !== 'highlight') return;
  clearTimeout(part.unlit);
  part.dataset.lit = '';
  part.unlit = setTimeout(() => delete part.dataset.lit, 4000);
}

(() => {
  const CURSOR = '▌';
  let controller = null; // the in-flight turn's AbortController

  const root = () => document.getElementById('chat');
  const thread = chatThread;
  const scroller = () => document.getElementById('chat-scroll');
  const config = () => JSON.parse(root().dataset.chat);
  // The live turn, told to whoever listens (voice.js speaks it as it comes):
  // `chat:text` per streamed chunk, `chat:tool` when the assistant stops
  // writing to run a tool, `chat:end` when the stream is over.
  const announce = (name, detail) => document.dispatchEvent(new CustomEvent(name, { detail }));

  // --- Scroll: stay with the newest unless the reader went looking ------
  // Pinned is an INTENT, not a position. Content settles after it arrives
  // (images decode, markdown lays out, a drawer finishes opening), so the
  // intent is held and re-applied every time the thread changes size.
  const SLACK = 24;
  let pinned = true;
  const nearBottom = (el) => el.scrollHeight - el.scrollTop - el.clientHeight <= SLACK;
  const setPinned = (value) => {
    pinned = value;
    // The jump button is the intent's only visible state: it offers the
    // way back, so it shows exactly when the reader is not following.
    const jump = document.getElementById('chat-jump');
    if (jump) jump.hidden = pinned;
  };
  const follow = (force) => {
    const el = scroller();
    if (!el) return;
    if (force) setPinned(true);
    if (pinned) el.scrollTop = el.scrollHeight;
  };
  // Only going UP, away from the bottom, unpins: content arriving scrolls
  // too, and must not drop the intent it is waiting for. A settling answer
  // shrinks for a moment (its card reloads) and the browser pulls the
  // scroll up to the new bottom: still at the bottom, so still pinned.
  // Coming back to the bottom pins again.
  let lastTop = 0;
  document.addEventListener('scroll', (event) => {
    const el = scroller();
    if (!el || event.target !== el) return;
    if (el.scrollTop < lastTop - 1 && !nearBottom(el)) setPinned(false);
    else if (nearBottom(el)) setPinned(true);
    lastTop = el.scrollTop;
  }, true);
  let growth = null;
  const watchGrowth = () => {
    const el = thread();
    if (!el) return;
    if (!growth) growth = new ResizeObserver(() => follow());
    growth.disconnect();
    growth.observe(el);
    growth.observe(scroller());
  };
  document.addEventListener('click', (event) => {
    if (event.target.closest('#chat-jump')) follow(true);
    const replay = event.target.closest('[data-replay]');
    if (replay) {
      // What it sent, its paste markers kept, not the words on screen.
      const text = replay.closest('[data-role=user]').dataset.sent;
      const form = chatComposer();
      const box = form.querySelector('textarea');
      box.value = text;
      // Alpine owns this box through x-model and never sees a direct
      // assignment; without this its copy stays empty and the clear on a
      // successful send leaves the replayed text sitting in the composer.
      box.dispatchEvent(new Event('input', { bubbles: true }));
      form.requestSubmit();
    }
    if (event.target.closest('#chat-stop') && controller) controller.abort();
    const view = event.target.closest('[data-view-image]');
    if (view) viewImage(view.dataset.viewImage, view.title || view.getAttribute('alt') || '');
  });

  // A thumbnail opens its image in the modal, not a tab.
  const viewImage = (url, name) => {
    const body = document.getElementById('dialog-body');
    const dialog = document.getElementById('dialog');
    if (!body || !dialog) return;
    const img = clone('chat-image');
    img.src = url;
    img.alt = name;
    body.replaceChildren(img);
    if (!dialog.open) dialog.showModal();
  };

  // --- Live markdown: enough to read while it streams ----------------
  // The settled message is rendered server-side; this only keeps a
  // half-arrived answer legible (bold, code, bullets, balanced fences).
  const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const balanceFences = (t) => ((t.match(/```/g) || []).length % 2 === 1 ? `${t}\n\`\`\`` : t);
  const live = (text) => balanceFences(text).split('```').map((block, i) => {
    if (i % 2 === 1) return `<pre><code>${escapeHtml(block.replace(/^\w*\n/, ''))}</code></pre>`;
    const t = escapeHtml(block)
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>');
    let html = '';
    let inList = false;
    for (const line of t.split('\n')) {
      const item = line.match(/^\s*[-*]\s+(.*)$/);
      const heading = line.match(/^(#{1,3})\s+(.*)$/);
      if (item) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += `<li>${item[1]}</li>`;
        continue;
      }
      if (inList) { html += '</ul>'; inList = false; }
      if (heading) html += `<h${heading[1].length}>${heading[2]}</h${heading[1].length}>`;
      else if (line.trim()) html += `<p>${line}</p>`;
    }
    return inList ? `${html}</ul>` : html;
  }).join('');

  // --- Typewriter: decouple network bursts from display ----------------
  // Reveal per frame is backlog-proportional: ~2 chars/frame at rest
  // (~120 chars/s), exponential drain on a burst so lag stays bounded.
  const typewriter = (body) => {
    let shown = '';
    let buf = '';
    let raf = null;
    const paint = () => { body.innerHTML = live(shown + (buf.length ? CURSOR : '')); follow(); };
    const step = () => {
      if (!buf.length) { raf = null; paint(); return; }
      const n = Math.max(2, Math.ceil(buf.length * 0.1));
      shown += buf.slice(0, n);
      buf = buf.slice(n);
      paint();
      raf = requestAnimationFrame(step);
    };
    return {
      add(text) { buf += text; if (!raf) raf = requestAnimationFrame(step); },
      reset() { shown = ''; buf = ''; if (raf) cancelAnimationFrame(raf); raf = null; body.innerHTML = ''; },
      flush() { shown += buf; buf = ''; if (raf) cancelAnimationFrame(raf); raf = null; paint(); },
      async drain() {
        const started = Date.now();
        while (buf.length || raf) {
          if (document.hidden || Date.now() - started > 8000) { this.flush(); break; }
          await new Promise((r) => setTimeout(r, 50));
        }
      },
      get text() { return shown + buf; },
    };
  };

  // --- SSE parsing --------------------------------------------------------
  async function* frames(stream) {
    const reader = stream.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      for (let at = buffer.indexOf('\n\n'); at >= 0; at = buffer.indexOf('\n\n')) {
        const block = buffer.slice(0, at);
        buffer = buffer.slice(at + 2);
        let event = 'message';
        const data = [];
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) data.push(line.slice(5).trim());
        }
        if (data.length) yield { event, data: JSON.parse(data.join('\n')) };
      }
    }
  }

  const note = (text, limit = 100) => {
    const flat = text.split(/\s+/).join(' ').trim();
    return flat.length <= limit ? flat : `${flat.slice(0, limit - 3)}...`;
  };

  // --- Attachments: staged in memory, sent with the next turn ----------
  // A file input, a paste or a drop stages an image (or a PDF, where the
  // server reads one); the chips are drawn from the staged list, and the
  // stream request carries the bytes as base64. They ride one turn only:
  // cleared on success, kept on failure so a retry still has them. What
  // the composer takes, and how much, is the server's (`config().composer`).
  let staged = []; // {name, media_type, data_b64, url}
  const drawChips = () => {
    const box = document.getElementById('chat-attachments');
    if (!box) return;
    box.hidden = staged.length === 0;
    box.replaceChildren(...staged.map((file, i) => {
      const chip = clone('chat-chip');
      chip.dataset.chip = file.name;
      const img = chip.querySelector('img');
      // A PDF has no thumbnail: its chip carries its name alone.
      if (file.url) {
        img.src = file.url;
        img.dataset.viewImage = file.url;
      } else {
        img.remove();
      }
      chip.querySelector('[data-name]').textContent = file.name;
      chip.querySelector('[data-remove]').addEventListener('click', () => { if (file.url) URL.revokeObjectURL(file.url); staged.splice(i, 1); drawChips(); });
      return chip;
    }));
    window.dispatchEvent(new CustomEvent('chat-staged', { detail: staged.length }));
  };
  // Vision models read at about a thousand pixels on the long edge; a
  // full-resolution screenshot only costs encode time and bytes on the
  // wire. Anything larger is scaled down before it is staged; animated
  // GIFs are left alone, since a canvas would keep one frame.
  const MAX_EDGE = 1568;
  const shrink = async (file) => {
    if (file.type === 'image/gif') return file;
    const bitmap = await createImageBitmap(file);
    const longest = Math.max(bitmap.width, bitmap.height);
    if (longest <= MAX_EDGE) { bitmap.close(); return file; }
    const scale = MAX_EDGE / longest;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/png';
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, type, 0.9));
    return new File([blob], file.name, { type });
  };
  // While a call is up the composer is hidden: a picture pasted, dropped
  // or picked then is shown on the call (voice.js), not staged.
  const onCall = () => document.getElementById('chat-call')?.hidden === false;
  // A PDF rides as itself and is read on the server; only an image is
  // shrunk, has a thumbnail, or can be shown on a call.
  const stage = async (file) => {
    const { types, images, kinds, max_bytes: maxBytes, max_files: maxFiles } = config().composer;
    const isImage = images.includes(file.type);
    const showing = onCall();
    if (showing && !isImage) { toast(`${file.name || 'That'} is not a picture: only a picture can be shown on a call.`, 'error'); return; }
    if (!types.includes(file.type)) { toast(`${file.name || 'That'} is not one of the ${kinds} this chat takes.`, 'error'); return; }
    if (file.size > maxBytes) { toast(`${file.name} is over ${formatValue(maxBytes, 'bytes')}.`, 'error'); return; }
    if (!showing && staged.length >= maxFiles) { toast(`Up to ${maxFiles} files per message.`, 'error'); return; }
    let payload = file;
    if (isImage) {
      try { payload = await shrink(file); } catch (_) { /* undecodable: send as pasted, the model will say so */ }
    }
    const reader = new FileReader();
    reader.onload = () => {
      const part = {
        name: file.name || (isImage ? 'image' : 'document'),
        media_type: payload.type,
        data_b64: String(reader.result).split(',')[1],
      };
      if (showing) return announce('chat:show', part);
      staged.push({ ...part, url: isImage ? URL.createObjectURL(payload) : '' });
      drawChips();
    };
    reader.readAsDataURL(payload);
  };
  document.addEventListener('change', (event) => {
    if (event.target.id !== 'chat-attach') return;
    [...event.target.files].forEach(stage);
    event.target.value = '';
  });
  document.addEventListener('paste', (event) => {
    if (!chatComposer()) return;
    const { types, paste_threshold: threshold } = config().composer;
    const files = [...(event.clipboardData?.files || [])].filter((f) => types.includes(f.type));
    if (files.length) { event.preventDefault(); files.forEach(stage); return; }
    // A wall of text is kept now and stands in the box as its marker: only
    // the browser knows a paste was a paste.
    const text = event.clipboardData?.getData('text') || '';
    const box = chatComposer().querySelector('textarea');
    if (threshold && text.length > threshold && event.target === box) {
      event.preventDefault();
      keepPaste(box, text);
    }
  });
  // The marker replaces the selection, so two pages pasted are two markers.
  // A refusal puts the text in as text: the paste must land somewhere.
  const keepPaste = async (box, text) => {
    const at = box.selectionStart ?? box.value.length;
    const to = box.selectionEnd ?? at;
    const body = new FormData();
    body.append('text', text);
    let marker = text;
    try {
      const answer = await fetch(`${config().path}/pastes`, { method: 'POST', body });
      if (answer.status === 401 && window.reopenedSignedOut?.(box)) return;
      if (answer.ok) marker = (await answer.json()).marker;
    } catch (_) { /* offline: the text goes in as text */ }
    box.value = box.value.slice(0, at) + marker + box.value.slice(to);
    box.selectionStart = box.selectionEnd = at + marker.length;
    // Alpine's copy of the box (x-model) hears only an input event.
    box.dispatchEvent(new Event('input', { bubbles: true }));
  };
  document.addEventListener('drop', (event) => {
    if (!event.target.closest?.('#chat')) return;
    event.preventDefault();
    [...(event.dataTransfer?.files || [])].forEach(stage);
  });
  document.addEventListener('dragover', (event) => { if (event.target.closest?.('#chat')) event.preventDefault(); });
  // The composer's post carries only the names (for the note under the
  // bubble); the bytes go with the stream request.
  document.body.addEventListener('htmx:configRequest', (event) => {
    if (event.detail.elt.id !== 'chat-composer') return;
    event.detail.parameters.attachment_names = staged.map((f) => f.name);
  });

  // --- The turn -------------------------------------------------------------
  const setStreaming = (on) => {
    const form = chatComposer();
    if (!form) return;
    form.querySelector('textarea').disabled = on;
    document.getElementById('chat-send').hidden = on;
    document.getElementById('chat-stop').hidden = !on;
    if (!on) form.querySelector('textarea').focus();
  };

  async function run(bubble) {
    const { path } = config();
    const body = bubble.querySelector('[data-body]');
    const trail = bubble.querySelector('[data-trail]');
    const busy = bubble.querySelector('[data-busy]');
    // A quiet stretch names itself (the server's words); anything arriving
    // clears it.
    const waiting = bubble.querySelector('[data-waiting]');
    const answered = () => { waiting.hidden = true; };
    const writer = typewriter(body);
    const ids = { conversation: bubble.dataset.conversationId || null, message: null };
    const addTrail = (label) => {
      const li = document.createElement('li');
      li.textContent = label;
      trail.appendChild(li);
      trail.hidden = false;
    };
    const attachments = staged.map(({ name, media_type, data_b64 }) => ({ name, media_type, data_b64 }));
    controller = new AbortController();
    setStreaming(true);
    thread().querySelector('#chat-empty')?.remove();
    follow(true);
    let failed = null;
    try {
      // Who the turn is for and what it is about are the server's to say
      // (the mount's bind): the body carries only the turn.
      const resp = await fetch(`${path}/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          message: bubble.dataset.text,
          conversation_id: ids.conversation,
          attachments,
          heard: 'heard' in chatComposer().dataset, // read out (voice.js)
          page: chatPage(), // what it declares is the mount's to say
        }),
      });
      if (resp.status === 401 && window.reopenedSignedOut?.(bubble)) return;
      if (!resp.ok || !resp.body) throw new Error(`bad response ${resp.status}`);
      for await (const { event, data } of frames(resp.body)) {
        if (event === 'waiting') {
          waiting.textContent = data.label;
          waiting.hidden = false;
        } else if (event === 'chunk') {
          answered();
          busy.hidden = true;
          if (data.conversation_id) ids.conversation = data.conversation_id;
          writer.add(data.content || '');
          announce('chat:text', data.content || '');
        } else if (event === 'tool') {
          announce('chat:tool');
          // Fold the narration so far into the trail, then the call itself;
          // the answer is whatever follows the last tool call.
          const said = note(writer.text);
          if (said) addTrail(said);
          addTrail(data.label || 'working...');
          writer.reset();
          answered();
          busy.hidden = false;
        } else if (event === 'page') {
          pageAction(data);
        } else if (event === 'final') {
          ids.conversation = data.conversation_id || ids.conversation;
          ids.message = data.message_id;
        } else if (event === 'error') {
          failed = data.detail || data.error || 'Something went wrong answering that.';
        }
      }
      await writer.drain();
    } catch (e) {
      writer.flush();
      failed = e.name === 'AbortError' ? null : 'Something went wrong answering that.';
    } finally {
      controller = null;
      busy.hidden = true;
      setStreaming(false);
      announce('chat:end');
      setConversation(ids.conversation);
    }
    if (!failed && attachments.length) {
      // Sent: the bytes rode this turn. A failed turn keeps them staged so
      // a retry does not lose its images.
      for (const f of staged) URL.revokeObjectURL(f.url);
      staged = [];
      drawChips();
    }
    if (failed) {
      const p = document.createElement('p');
      p.className = 'text-sm text-error mt-2';
      p.textContent = failed;
      bubble.appendChild(p);
    } else if (ids.message && ids.conversation) {
      htmx.ajax('GET', `${path}/messages/${ids.conversation}/${ids.message}`, { target: bubble, swap: 'outerHTML' });
    }
    delete bubble.dataset.stream;
    follow();
  }

  // A streaming bubble the composer's post just appended starts its turn;
  // any other swap into the thread (a loaded conversation) lands at its
  // newest message.
  document.body.addEventListener('htmx:afterSwap', (event) => {
    if (event.detail.target?.id !== 'chat-thread') return;
    watchGrowth();
    const bubble = thread().querySelector('[data-stream]');
    if (bubble && !controller) run(bubble);
    else follow(true);
  });
  document.body.addEventListener('htmx:load', (event) => {
    const elt = event.detail.elt;
    if (!(elt.querySelector?.('#chat-thread') || elt.id === 'chat-thread')) return;
    watchGrowth();
    follow(true);
  });

  // The Chat section can arrive WITH the document rather than through a
  // swap, so the cold path arms itself; `load` is when everything the
  // thread carries has finished taking up room.
  const arm = () => {
    if (!thread()) return;
    watchGrowth();
    follow(true);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', arm);
  else arm();
  window.addEventListener('load', () => follow());

  // --- The drawer (components/chat_drawer.html) ---------------------------
  // The AI page's Chat section IS the surface, so while it shows the drawer
  // empties and its button steps aside: one surface per document.
  document.addEventListener('alpine:init', () => {
    Alpine.data('chatDrawer', (entry) => ({
      open: false,
      onChat: false,
      init() { this.settled(); },
      settled() {
        this.onChat = !!document.querySelector('#app-content #chat');
        if (this.onChat) { this.open = false; this.$refs.body.innerHTML = ''; }
      },
      show() {
        this.open = true;
        if (!this.$refs.body.children.length) htmx.ajax('GET', entry, { target: this.$refs.body, swap: 'innerHTML' });
      },
      // Its visitor's session went (reopenedSignedOut, auth.js): back to
      // the entry, a notice they read before starting again.
      reopen() {
        this.$refs.body.innerHTML = '';
        this.show();
      },
    }));
  });
})();
