import assert from 'node:assert/strict';

// Installed before app.js. These doubles never request a microphone or synthesis service.
export function installVoiceFixture() {
  const qa = window.voiceFixture = {
    installed:new Set(), checks:[], starts:[], played:[], stops:0, aborts:0, cancels:0,
    failStart:false, delayStart:false, text:'dictated fixture',
    voices:[{name:'Remote fixture', lang:'en-US', localService:false}],
  };
  class Recorder extends EventTarget {
    static async available(options) {
      qa.checks.push(options);
      return qa.installed.has(options.langs[0]) ? 'available' : 'downloadable';
    }
    start() {
      if (this.processLocally !== true) throw new Error('Remote recognition selected');
      qa.starts.push(this.lang);
      qa.recorder = this;
      if (qa.failStart) this.dispatchEvent(Object.assign(new Event('error'),{error:'not-allowed'}));
      else if (!qa.delayStart) this.dispatchEvent(new Event('start'));
    }
    stop() { qa.stops++; this.complete(); }
    abort() { qa.aborts++; }
    complete() {
      const results = [Object.assign([{transcript:'interim fixture'}], {isFinal:false}),
        Object.assign([{transcript:qa.text}], {isFinal:true})];
      this.dispatchEvent(Object.assign(new Event('result'),{results}));
      this.dispatchEvent(new Event('end'));
    }
  }
  Recorder.prototype.processLocally = false;
  Object.defineProperty(window,'SpeechRecognition',{configurable:true,value:Recorder});
  const synth = new EventTarget();
  synth.getVoices = () => qa.voices;
  synth.speak = utterance => {
    if (utterance.voice?.localService !== true) throw new Error('Remote synthesis selected');
    qa.played.push({text:utterance.text, lang:utterance.lang});
    qa.utterance = utterance;
  };
  synth.cancel = () => { qa.cancels++; qa.utterance?.onerror?.(); };
  Object.defineProperty(window,'speechSynthesis',{configurable:true,value:synth});
  Object.defineProperty(window,'SpeechSynthesisUtterance',{configurable:true,value:class {
    constructor(text) { this.text = text; }
  }});
}

export async function checkVoice({cmd, js, until, click, fill, navigate, messagePosts}) {
  const mic = "document.querySelector('#voice-input')";
  const read = "document.querySelector('#voice-read')";
  const draft = "document.querySelector('#input')";
  const startKey = async (key=' ') => {
    await js(`${mic}.focus()`);
    await cmd('Input.dispatchKeyEvent',{type:'rawKeyDown',key,windowsVirtualKeyCode:key===' '?32:13});
  };
  const releaseKey = (key=' ') => cmd('Input.dispatchKeyEvent',{type:'keyUp',key,windowsVirtualKeyCode:key===' '?32:13});
  const select = language => fill('#voice-language',language);
  const pending = messagePosts();
  await until("document.querySelector('#voice-status').textContent.includes('Local dictation unavailable')");
  assert(await js(`${mic}.disabled && ${read}.disabled`));
  assert.deepEqual(await js('voiceFixture.starts'),[]);
  await js(`voiceFixture.installed.add('en-US'); voiceFixture.installed.add('bn-IN');
    voiceFixture.voices.push({name:'English local',lang:'en-US',localService:true});
    speechSynthesis.dispatchEvent(new Event('voiceschanged'))`);
  await select('en');
  await until(`!${mic}.disabled && !${read}.disabled`);
  assert(await js('voiceFixture.checks.every(check=>check.processLocally===true)'));
  // Synthetic DOM events do not start capture. Real key and pointer holds do.
  await click('#voice-input');
  await js(`${mic}.dispatchEvent(new KeyboardEvent('keydown',{key:' ',bubbles:true}))`);
  assert.deepEqual(await js('voiceFixture.starts'),[]);
  await fill('#input','Existing draft');
  await startKey();
  assert(await js("document.querySelector('#send').disabled && document.querySelector('#orb-status').textContent==='Listening'"));
  assert.equal(await js(`${draft}.value`),'Existing draft');
  await releaseKey();
  await until(`${draft}.value==='Existing draft dictated fixture'`);
  assert.equal(messagePosts(),pending);

  const point = await js(`(() => { const r=${mic}.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2}; })()`);
  await cmd('Input.dispatchMouseEvent',{type:'mousePressed',...point,button:'left',buttons:1,clickCount:1});
  await until('voiceFixture.starts.length===2');
  await cmd('Input.dispatchMouseEvent',{type:'mouseReleased',...point,button:'left',buttons:0,clickCount:1});
  await until('voiceFixture.stops===2');
  assert.equal(messagePosts(),pending);

  await select('bn');
  await until(`!${mic}.disabled && ${read}.disabled`);
  await js(`voiceFixture.text='বাংলা নমুনা';
    voiceFixture.voices.push({name:'Bengali local',lang:'bn-IN',localService:true});
    speechSynthesis.dispatchEvent(new Event('voiceschanged'))`);
  await startKey('Enter');
  await releaseKey('Enter');
  await until(`${draft}.value.endsWith('বাংলা নমুনা')`);
  assert.deepEqual(await js('voiceFixture.starts'),['en-US','en-US','bn-IN']);
  assert.equal(messagePosts(),pending);

  await js('voiceFixture.delayStart=true');
  await startKey();
  await releaseKey();
  await js('voiceFixture.recorder.complete(); voiceFixture.delayStart=false');
  assert.equal(await js('voiceFixture.aborts'),1);
  assert.equal(await js(`${draft}.value.match(/বাংলা নমুনা/g).length`),1);

  await js('voiceFixture.failStart=true');
  await startKey();
  await releaseKey();
  await until("document.querySelector('#voice-status').textContent==='Microphone permission denied.'");
  await js('voiceFixture.failStart=false');
  await startKey();
  await navigate('dashboard');
  await releaseKey();
  await js('voiceFixture.recorder.complete()');
  await navigate('chat');
  await until(`!${mic}.disabled && !${read}.disabled`);
  assert.equal(await js('voiceFixture.aborts'),3);
  assert.equal(await js(`${draft}.value.match(/বাংলা নমুনা/g).length`),1);
  assert.equal(messagePosts(),pending);

  await startKey();
  await js(`Object.defineProperty(document,'hidden',{configurable:true,value:true});
    document.dispatchEvent(new Event('visibilitychange')); voiceFixture.recorder.complete()`);
  assert(await js(`${mic}.disabled && ${read}.disabled`));
  assert.equal(await js('voiceFixture.aborts'),4);
  await releaseKey();
  await js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))");
  await until(`!${mic}.disabled && !${read}.disabled`);
  assert.equal(await js(`${draft}.value.match(/বাংলা নমুনা/g).length`),1);

  await startKey('Enter');
  await js('voiceFixture.recorder.complete()');
  await cmd('Input.dispatchKeyEvent',{type:'rawKeyDown',key:'Enter',windowsVirtualKeyCode:13,autoRepeat:true});
  assert.equal(await js(`${draft}.value.match(/বাংলা নমুনা/g).length`),1);
  assert.equal(messagePosts(),pending);
  await releaseKey('Enter');
  await until(`${draft}.value.match(/বাংলা নমুনা/g).length===2`);
  await fill('#input','x'.repeat(3999));
  await startKey();
  await releaseKey();
  await until("document.querySelector('#voice-status').textContent.includes('remaining draft space')");
  assert.equal(await js(`${draft}.value.length`),3999);

  assert.deepEqual(await js('voiceFixture.played'),[]);
  await click('#voice-read');
  assert.equal(await js(`${read}.getAttribute('aria-label')`),'Stop playback');
  assert.equal(await js('voiceFixture.played[0].lang'),'bn-IN');
  assert.equal(await js('voiceFixture.played[0].text'),'Reconnect prefix and tail');
  await click('#voice-read');
  assert.equal(await js('voiceFixture.cancels'),1);
  assert.equal(await js(`${read}.getAttribute('aria-label')`),'Read last reply');
  await click('#voice-read');
  await navigate('dashboard');
  assert.equal(await js('voiceFixture.cancels'),2);
  await navigate('chat');
  await select('en');
  await fill('#input','Edited voice draft');
  await click('#send');
  await until("[...document.querySelectorAll('#stream .msg.me .message-text')].some(el=>el.textContent==='Edited voice draft') && !document.querySelector('#new').disabled");
  assert.equal(messagePosts(),pending+1);
  assert.equal(await js('voiceFixture.played.length'),2);
  await click('#voice-read');
  assert(await js("voiceFixture.played[2].text.includes('Long fixture reply') && !/[<>]/.test(voiceFixture.played[2].text)"));
  await js('voiceFixture.utterance.onend()');
  assert.equal(await js('voiceFixture.played.length'),4);
  await click('#voice-read');
  await js('voiceFixture.utterance.onend()');
  assert.equal(await js('voiceFixture.played.length'),4);
}
