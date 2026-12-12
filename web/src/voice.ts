import {messageTooLong} from './live.js';

type Recorder = EventTarget & {
  processLocally: boolean;
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start(): void;
  stop(): void;
  abort(): void;
};

type Recognition = {
  new(): Recorder;
  available(options:{langs:string[], processLocally:true}): Promise<string>;
};

type Capture = { recorder:Recorder; started:boolean; ended:boolean; finishing:boolean; text:string; timer:number };
type VoiceState = 'idle' | 'starting' | 'listening' | 'ready' | 'transcribing' | 'speaking';
type VoiceControls = {
  input:HTMLTextAreaElement; mic:HTMLButtonElement; read:HTMLButtonElement;
  language:HTMLSelectElement; status:HTMLElement;
  allowed:()=>boolean; reply:()=>string; stateChanged:(state:VoiceState)=>void;
};

const languages:Record<string,string[]> = {en:['en-US', 'en-GB', 'en'], bn:['bn-BD', 'bn-IN', 'bn']};
const isHoldKey = (key:string) => key === ' ' || key === 'Enter';

export class ChatVoice {
  private recognition = (window as Window & {SpeechRecognition?:Recognition}).SpeechRecognition;
  private synth = window.speechSynthesis;
  private localLanguage = '';
  private check = 0;
  private checking = false;
  private capture:Capture|null = null;
  private pointer:number|null = null;
  private heldKey = '';
  private playback:SpeechSynthesisUtterance|null = null;
  private feedback = '';
  private controls:VoiceControls;

  constructor(controls:VoiceControls) {
    this.controls = controls;
    const {mic, read, language} = controls;
    mic.addEventListener('pointerdown', event => {
      if (!event.isTrusted || !event.isPrimary || event.button !== 0 || this.capture) return;
      try { mic.setPointerCapture(event.pointerId); } catch { return; }
      this.pointer = event.pointerId;
      this.start();
    });
    window.addEventListener('pointerup', event => {
      if (event.pointerId !== this.pointer) return;
      this.pointer = null;
      this.release();
    }, true);
    for (const event of ['lostpointercapture','pointercancel']) {
      mic.addEventListener(event, e => {
        if ((e as PointerEvent).pointerId === this.pointer) this.cancel();
      });
    }
    mic.addEventListener('contextmenu', event => event.preventDefault());
    mic.addEventListener('keydown', event => {
      if (!event.isTrusted || !isHoldKey(event.key)) return;
      event.preventDefault();
      if (event.repeat || this.capture) return;
      this.heldKey = event.key;
      this.start();
    });
    mic.addEventListener('keyup', event => {
      if (!event.isTrusted || event.key !== this.heldKey) return;
      event.preventDefault();
      this.heldKey = '';
      this.release();
    });
    mic.addEventListener('blur', () => {
      if (this.heldKey || this.pointer !== null) this.cancel();
    });
    read.addEventListener('click', () => this.play());
    language.addEventListener('change', () => { this.cancel(); void this.refresh(); });
    this.synth?.addEventListener('voiceschanged', () => this.sync());
    window.addEventListener('blur', () => this.cancel());
    window.addEventListener('pagehide', () => this.cancel());
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) this.cancel();
      else this.sync();
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && (this.capture || this.playback)) {
        event.preventDefault();
        this.cancel();
      }
    });
  }

  get capturing() { return this.capture !== null; }

  async refresh() {
    const check = ++this.check;
    this.localLanguage = '';
    const recognition = this.recognition;
    this.checking = window.isSecureContext && typeof recognition === 'function' && typeof recognition.available === 'function'
      && 'processLocally' in recognition.prototype;
    this.sync();
    if (!this.checking || !recognition) return;
    try {
      for (const lang of languages[this.controls.language.value] ?? []) {
        const state = await recognition.available({langs:[lang], processLocally:true});
        if (check !== this.check) return;
        if (state === 'available') {
          this.localLanguage = lang;
          break;
        }
      }
    } catch { /* A blocked or unavailable capability stays disabled. */ }
    if (check === this.check) {
      this.checking = false;
      this.sync();
    }
  }

  private voice() {
    if (!window.isSecureContext || typeof this.synth?.getVoices !== 'function'
      || typeof window.SpeechSynthesisUtterance !== 'function') return;
    const code = this.controls.language.value;
    try {
      const matching = this.synth.getVoices().filter(voice => voice.localService === true
        && voice.lang.toLowerCase().split(/[-_]/)[0] === code);
      const primary = languages[code]?.[0]?.toLowerCase();
      return matching.find(voice => voice.lang.toLowerCase() === primary) ?? matching[0];
    } catch { return; }
  }

  sync() {
    const {allowed, mic, read, reply, status} = this.controls;
    const voice = this.voice();
    const active = allowed();
    mic.disabled = !active || !this.localLanguage || this.capture?.finishing === true;
    mic.setAttribute('aria-pressed', String(this.capturing));
    read.disabled = !this.playback && (!active || this.capturing || !voice || !reply());
    read.setAttribute('aria-pressed', String(!!this.playback));
    const readLabel = this.playback ? 'Stop playback' : 'Read last reply';
    read.setAttribute('aria-label', readLabel);
    read.title = readLabel;
    const label = read.querySelector('span');
    if (label && label.textContent !== readLabel) label.textContent = readLabel;
    const availability = [
      this.checking ? 'Checking local dictation…' : !this.localLanguage ? 'Local dictation unavailable.' : '',
      !voice ? 'Local playback unavailable.' : '',
    ].filter(Boolean).join(' ');
    const text = this.feedback || availability;
    status.toggleAttribute('data-voice-feedback',!!this.feedback);
    if (status.textContent !== text) status.textContent = text;
  }

  private start() {
    if (!this.controls.allowed() || !this.localLanguage || !this.recognition || this.capture) return;
    this.cancelPlayback();
    let session:Capture|undefined;
    try {
      const recorder = new this.recognition();
      recorder.processLocally = true;
      if (recorder.processLocally !== true) throw new Error('Local recognition unavailable');
      recorder.lang = this.localLanguage;
      recorder.continuous = true;
      recorder.interimResults = false;
      const capture = {recorder, started:false, ended:false, finishing:false, text:'', timer:0};
      session = this.capture = capture;
      recorder.addEventListener('start', () => {
        if (this.capture !== capture) return;
        capture.started = true;
        this.controls.stateChanged('listening');
      });
      recorder.addEventListener('result', event => {
        if (this.capture !== capture) return;
        const results = (event as Event & {results:ArrayLike<{isFinal:boolean; 0:{transcript:string}}>}).results;
        capture.text = Array.from(results).filter(result => result.isFinal)
          .map(result => result[0].transcript.trim()).join(' ').trim();
      });
      recorder.addEventListener('end', () => {
        if (this.capture !== capture) return;
        capture.ended = true;
        // Keep the draft and focus unchanged until the user releases the hold.
        if (capture.finishing) this.finishCapture(capture);
        else this.controls.stateChanged('ready');
      });
      recorder.addEventListener('error', event => {
        if (this.capture !== capture) return;
        const error = (event as Event & {error?:string}).error;
        this.cancel(error === 'not-allowed' ? 'Microphone permission denied.' : 'Local dictation failed.');
      });
      capture.timer = window.setTimeout(() => this.cancel('Dictation reached the 30-second limit.'), 30_000);
      this.feedback = '';
      this.controls.stateChanged('starting');
      this.sync();
      recorder.start();
    } catch {
      if (!session) this.localLanguage = '';
      this.cancel('Local dictation could not start.');
    }
  }

  private release() {
    const capture = this.capture;
    if (!capture || capture.finishing) return;
    if (!capture.started) { this.cancel(); return; }
    if (capture.ended) { this.finishCapture(capture); return; }
    capture.finishing = true;
    window.clearTimeout(capture.timer);
    capture.timer = window.setTimeout(() => this.cancel('Local dictation timed out.'), 3_000);
    this.controls.stateChanged('transcribing');
    this.sync();
    try { capture.recorder.stop(); } catch { this.cancel('Local dictation failed.'); }
  }

  private finishCapture(capture:Capture) {
    if (this.capture !== capture) return;
    const text = capture.text;
    this.clearCapture(capture);
    const {input, allowed} = this.controls;
    const draft = input.value;
    const value = draft + (draft && !/\s$/.test(draft) ? ' ' : '') + text;
    if (!allowed() || !text) this.feedback = 'No speech recognized.';
    else if (messageTooLong(value)) this.feedback = 'The transcription exceeds the remaining draft space.';
    else {
      input.value = value;
      this.feedback = 'Transcription added to draft.';
      input.dispatchEvent(new Event('input', {bubbles:true}));
      input.focus();
    }
    this.sync();
  }

  private clearCapture(capture:Capture) {
    this.capture = null;
    capture.text = '';
    this.heldKey = '';
    this.pointer = null;
    window.clearTimeout(capture.timer);
    this.controls.stateChanged('idle');
  }

  private play() {
    if (this.playback) { this.cancel(); return; }
    const voice = this.voice();
    const {allowed, reply, stateChanged} = this.controls;
    // Supply plain text even if an untrusted reply contains a complete SSML document.
    const text = reply().replace(/[<>]/g, ' ').replace(/\s+/gu, ' ').trim();
    if (!allowed() || this.capture || !voice || !text) return;
    // Queue one short utterance at a time for engines with length limits.
    const chunks = text.match(/.{1,160}(?:\s|$)|.{1,160}/gu) ?? [];
    let index = 0;
    const done = (feedback:string) => {
      this.playback = null;
      this.feedback = feedback;
      stateChanged('idle');
      this.sync();
    };
    const next = () => {
      const chunk = chunks[index++];
      if (!chunk) { done(''); return; }
      const local = this.voice();
      if (!allowed() || !local || local.voiceURI !== voice.voiceURI || local.lang !== voice.lang) {
        done('Local playback unavailable.');
        return;
      }
      try {
        const utterance = new SpeechSynthesisUtterance(chunk.trim());
        utterance.voice = local;
        utterance.lang = local.lang;
        utterance.onend = () => { if (this.playback === utterance) next(); };
        utterance.onerror = () => { if (this.playback === utterance) done('Local playback failed.'); };
        this.playback = utterance;
        if (index === 1) {
          this.feedback = '';
          stateChanged('speaking');
        }
        this.synth.speak(utterance);
      } catch { done('Local playback failed.'); }
    };
    next();
  }

  private cancelPlayback() {
    if (!this.playback) return;
    this.playback = null;
    this.synth.cancel();
    this.controls.stateChanged('idle');
  }

  cancel(feedback = '') {
    this.pointer = null;
    this.heldKey = '';
    const capture = this.capture;
    if (capture) {
      this.clearCapture(capture);
      try { capture.recorder.abort(); } catch { /* Already stopped. */ }
    }
    this.cancelPlayback();
    this.feedback = feedback;
    this.sync();
  }
}
