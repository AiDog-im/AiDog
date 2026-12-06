/**
 * aidog TG relay — a minimal Telegram Bot API reverse proxy for deployers
 * whose network cannot reach api.telegram.org directly.
 *
 * Deploy with a plain-text var ALLOWED_BOT_ID (comma-separated numeric bot
 * ids) so the relay only ever serves your own bots. The operator then points
 * the product at it with AIDOG_TG_API_URL (deploy/tgapi.local on this
 * machine, any env on a user's machine); absent that override the product
 * talks to api.telegram.org directly. Nothing machine-specific lives here.
 */
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method !== "POST" && request.method !== "GET") {
      return new Response("method not allowed", { status: 405 });
    }
    // file downloads: /file/bot<token>/<path> (inbound images/documents)
    const mf = url.pathname.match(/^\/file\/bot(\d+):([\w-]+)\/(.+)$/);
    if (mf) {
      if (env.ALLOWED_BOT_ID && !String(env.ALLOWED_BOT_ID).split(",").map(s => s.trim()).includes(mf[1])) {
        return new Response("forbidden", { status: 403 });
      }
      const rf = await fetch(`https://api.telegram.org/file/bot${mf[1]}:${mf[2]}/${mf[3]}${url.search}`, { method: request.method });
      return new Response(rf.body, {
        status: rf.status,
        headers: { "content-type": rf.headers.get("content-type") || "application/octet-stream" },
      });
    }
    // bot api: /bot<token>/<method>
    const m = url.pathname.match(/^\/bot(\d+):([\w-]+)\/(.+)$/);
    if (!m) return new Response("not found", { status: 404 });
    if (env.ALLOWED_BOT_ID && !String(env.ALLOWED_BOT_ID).split(",").map(s => s.trim()).includes(m[1])) {
      return new Response("forbidden", { status: 403 });
    }
    const upstream = `https://api.telegram.org/bot${m[1]}:${m[2]}/${m[3]}${url.search}`;
    const init = {
      method: request.method,
      headers: { "Content-Type": request.headers.get("Content-Type") || "application/json" },
    };
    if (request.method === "POST") init.body = await request.arrayBuffer();
    const resp = await fetch(upstream, init);
    const out = new Response(resp.body, resp);
    out.headers.set("Access-Control-Allow-Origin", "*");
    return out;
  },
};
