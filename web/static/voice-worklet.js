/* SSOT E-VOICE-1: AudioWorklet PCM capture.
   Buffers 1024 mono float samples (~21ms at 48k) and posts them to the main
   thread, which downsamples to 16 kHz s16le and streams over the local
   voice WebSocket. No file is written and no sample leaves this machine. */
class AidogPcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = new Float32Array(1024);
    this._n = 0;
    this._live = true;
    this.port.onmessage = (ev) => {
      if (ev && ev.data && ev.data.type === "stop") this._live = false;
    };
  }
  process(inputs) {
    if (!this._live) return false;
    const ch = inputs && inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this._buf[this._n++] = ch[i];
      if (this._n >= this._buf.length) {
        const out = this._buf;
        this.port.postMessage(out, [out.buffer]);
        this._buf = new Float32Array(1024);
        this._n = 0;
      }
    }
    return true;
  }
}
registerProcessor("aidog-pcm-capture", AidogPcmCapture);
