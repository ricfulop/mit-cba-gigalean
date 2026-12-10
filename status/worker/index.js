const UPSTREAM = "https://gigalean-status.fly.dev";

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type",
          "Access-Control-Max-Age": "86400",
        },
      });
    }

    const inUrl = new URL(request.url);
    const targetUrl = new URL(inUrl.pathname + inUrl.search, UPSTREAM);
    const upstreamReq = new Request(targetUrl.toString(), {
      method: request.method,
      headers: request.headers,
      redirect: "follow",
    });

    const resp = await fetch(upstreamReq);
    const headers = new Headers(resp.headers);
    headers.set("Access-Control-Allow-Origin", "*");
    headers.set("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS");
    if (inUrl.pathname.startsWith("/api/")) {
      headers.set("Cache-Control", "public, max-age=15, s-maxage=15");
    }

    return new Response(resp.body, {
      status: resp.status,
      statusText: resp.statusText,
      headers,
    });
  },
};
