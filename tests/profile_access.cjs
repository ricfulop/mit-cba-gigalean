const { JSDOM } = require("jsdom");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const docs = path.resolve(process.argv[2] || "docs");
const markup = fs.readFileSync(path.join(docs, "index.html"), "utf8");
const script = fs.readFileSync(path.join(docs, "assets/app.js"), "utf8");
const nextTick = () => new Promise((resolve) => setImmediate(resolve));
const tokenKey = "gigalean_session_token";
const handleKey = "gigalean_my_handle";
const followKey = "gigalean_following";
const profile = {
  handle: "alice", display_name: "Alice", claimed: true, following: [{ handle: "bob" }],
  connected_accounts: [{ provider: "website", external_url: "javascript:bad()" }],
};
const key = "glk_test-only";
const json = (data, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => data });
const me = (hasKey = false) => json({ authenticated: true, profile, has_login_key: hasKey, can_create_login_key: true });
const guest = () => json({ authenticated: false }, 401);
const offline = () => { throw Error("offline"); };

async function scenario(name, { token = "", url = "/#researchers", routes = {} }, run) {
  const dom = new JSDOM(markup, { url: `https://gigalean.org${url}`, runScripts: "outside-only" });
  const { window: w } = dom;
  const $ = (selector) => w.document.querySelector(selector);
  const requests = [];
  const errors = [];
  const storage = w.localStorage;
  w.matchMedia = () => ({ matches: false });
  w.scrollTo = () => {};
  w.HTMLDialogElement.prototype.showModal ??= function () { this.open = true; };
  w.HTMLDialogElement.prototype.close ??= function () { this.open = false; };
  w.AbortSignal.timeout ??= () => new w.AbortController().signal;
  w.addEventListener("error", (e) => errors.push(e.message));
  storage.setItem("gigalean_api_base", "https://untrusted.example");
  storage.setItem(handleKey, "remembered");
  storage.setItem(followKey, '["mallory"]');
  storage.setItem("gigalean_saved", "[]");
  if (token) storage.setItem(tokenKey, token);
  w.fetch = async (href, options = {}) => {
    const u = new URL(href, w.location.href);
    const resource = u.pathname.replace(/^\/api\/v1\//, "");
    const method = options.method || "GET";
    const entry = { resource, method, origin: u.origin, headers: options.headers || {}, body: JSON.parse(options.body || "null"), href, cache: options.cache, redirect: options.redirect };
    requests.push(entry);
    const route = routes[`${method} ${resource}`];
    if (route) return route(entry);
    if (resource === "auth/me") return me();
    if (resource === "auth/login") return json({ ok: true, profile, session_token: "fresh-token" });
    if (resource === "auth/logout") return json({ ok: true });
    if (resource === "auth/key") return json({ ok: true, handle: "alice", login_key: key });
    if (resource === "profiles" && method === "POST") return json({ ok: true, profile });
    if (resource === "profiles/alice") return json({ profile });
    if (resource === "profiles/bob") return json({ profile: { ...profile, handle: "bob" } });
    if (resource === "profiles") return json({ profiles: [profile, { ...profile, handle: "bob" }], total: 2 });
    if (resource === "/api/repos.json") return json({ repositories: [] });
    if (resource === "/api/taxonomy.json") return json({ domains: [] });
    if (resource === "/api/profiles.json") return json({ profiles: [] });
    if (resource === "health") return json({ status: "ok" });
    return json({});
  };
  const click = async (selector) => {
    const button = $(selector);
    assert.ok(button && !button.disabled && !button.closest("[hidden]"), `Missing or disabled ${selector}`);
    button.click();
    await nextTick();
  };
  const send = async (selector) => {
    $(selector).dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
    await nextTick();
  };
  try {
    w.eval(script);
    await nextTick();
    await run({ $, w, storage, requests, routes, click, send });
    for (const r of requests) {
      if (r.resource.startsWith("auth/") || r.headers.Authorization || r.method === "POST") {
        assert.equal(r.origin, "https://api.gigalean.org");
        assert.equal(r.cache, "no-store");
        assert.equal(r.redirect, "error");
      }
      assert.equal(r.href.includes(key), false);
    }
    assert.equal(JSON.stringify(storage).includes(key), false);
    assert.equal(w.document.documentElement.innerHTML.includes(key), false);
    assert.equal(w.location.href.includes(key), false);
    assert.deepEqual(errors, []);
    console.log(`PASS ${name}`);
  } finally {
    w.close();
  }
}

async function runTests() {
  const paper = {
    role: "paper_author", paper_id: "mit-cba:gigalean", repo: "",
    title: "GigaLean: Toward a Global Library of Formal Knowledge",
    authors: "Ric Fulop and Neil Gershenfeld", url: "https://gigalean.org/paper/gigalean_paper.pdf",
  };
  const neil = { handle: "neil-gershenfeld", display_name: "Neil Gershenfeld", attributions: [paper] };
  for (const source of ["static", "API"]) {
    await scenario(`paper-only profile via ${source}`, { url: "/@neil-gershenfeld", routes: {
      "GET /api/profiles.json": () => json({ profiles: [neil] }),
      "GET profiles/neil-gershenfeld": source === "static" ? offline
        : () => json({ profile: { ...neil, repositories: [], papers: [{ ...paper, roles: [paper.role] }] } }),
    } }, async ({ $, click }) => {
      const root = $("#profile-detail-root");
      assert.equal(root.querySelector(".card-title a")?.href, paper.url);
      assert.ok(root.textContent.includes(paper.authors));
      assert.equal(root.querySelector("[data-open-shard]"), null);
      assert.equal(root.querySelector("[data-profile-tab=papers]").textContent, "Papers (1)");
      await click("#profile-detail-root [data-profile-tab=repos]");
      assert.match(root.textContent, /No attributed Lean 4 repositories/);
    });
  }

  await scenario("no identity from a saved handle or URL fragment", { url: "/@alice#auth_token=untrusted&auth_handle=alice" }, async ({ $, storage, requests, w }) => {
    assert.equal($("[data-access]").textContent.trim(), "Sign in");
    assert.equal(storage.getItem(tokenKey), null);
    assert.equal($("#profile-detail-root [data-edit-profile]"), null);
    assert.equal($("#profile-detail-root [data-open-claim-proof]"), null);
    assert.equal($("#view-researchers [data-backup-emails]").hidden, true);
    assert.equal($("#profile-detail-root [data-backup-emails]"), null);
    assert.equal($("a[href^='javascript:']"), null);
    assert.equal(requests.some((r) => r.headers.Authorization), false);
    assert.equal(w.location.hash, "");
  });
  await scenario("restored session confirmed by server and early logout warning", { token: "real-token", url: "/@alice" }, async ({ $, requests, storage, click }) => {
    assert.equal(requests.find((r) => r.resource === "auth/me").headers.Authorization, "Bearer real-token");
    assert.equal($("#rail-profile-label").textContent, "@alice");
    assert.ok($("#profile-detail-root [data-edit-profile]"));
    await click("#view-profile [data-access]");
    assert.match($("#access-hint").textContent, /before signing out/);
    await click("#make-key");
    assert.equal(requests.find((r) => r.resource === "auth/key").headers.Authorization, "Bearer real-token");
    assert.equal($("#issued-key").value, key);
    assert.equal($("#sign-out").hidden, true);
    await click("#saved-key-done");
    assert.equal($("#issued-key").value, "");
    await click("#primary-left-rail [data-access]");
    await click("#sign-out");
    assert.equal(requests.find((r) => r.resource === "auth/logout").headers.Authorization, "Bearer real-token");
    for (const id of [tokenKey, handleKey, followKey]) assert.equal(storage.getItem(id), null);
    assert.equal(storage.getItem("gigalean_saved"), "[]");
    assert.equal($("#rail-profile-label").textContent, "Create Profile");
    assert.equal($("#profile-detail-root [data-edit-profile]"), null);
  });
  await scenario("login, rotate, edit and link a proof", { routes: { "GET auth/me": () => me(true) } }, async ({ $, click, send, storage, requests }) => {
    await click("#view-researchers [data-access]");
    $("#login-handle").value = "@Alice";
    $("#login-key").value = key;
    await send("#sign-in-form");
    const login = requests.find((r) => r.resource === "auth/login");
    assert.deepEqual(login.body, { handle: "alice", login_key: key });
    assert.equal(login.headers.Authorization, undefined);
    assert.equal($("#login-key").value, "");
    assert.equal(storage.getItem(tokenKey), "fresh-token");
    assert.equal($("#rail-profile-label").textContent, "@alice");
    await click("#view-profile [data-login-key]");
    assert.match($("#access-hint").textContent, /other sessions/);
    await click("#make-key");
    assert.equal($("#issued-key").value, key);
    await click("#close-access");
    await click("#profile-detail-root [data-edit-profile]");
    assert.ok($("#prof-handle").readOnly);
    await send("#profile-builder-form");
    await click("#profile-detail-root [data-open-claim-proof]");
    $("#claim-repo").value = "a/b";
    await send("#claim-proof-form");
    for (const endpoint of ["profiles", "profiles/alice/claim-proof"]) {
      assert.equal(requests.find((r) => r.method === "POST" && r.resource === endpoint).headers.Authorization, "Bearer fresh-token");
    }
    assert.equal(storage.getItem(tokenKey), "fresh-token");
  });
  await scenario("expired and revoked tokens", { token: "expired", routes: { "GET auth/me": guest } }, async ({ $, storage }) => {
    assert.equal(storage.getItem(tokenKey), null);
    assert.equal($("#researchers-my-profile-btn").hidden, true);
  });
  await scenario("legacy claim cannot create a key, retains revocation", { token: "legacy", url: "/@alice", routes: { "GET auth/me": () => json({ authenticated: false, recovery_required: true, recovery_handle: "alice", recovery_reference: "f0123456789abcdef0123456" }, 401) } }, async ({ $, storage, click, requests }) => {
    assert.equal($("#make-key").hidden, true);
    assert.match($("#access-hint").textContent, /verification/);
    assert.equal($("#profile-detail-root [data-edit-profile]"), null);
    assert.equal(storage.getItem(tokenKey), "legacy");
    await click("#sign-out");
    assert.equal(requests.find((r) => r.resource === "auth/logout").headers.Authorization, "Bearer legacy");
    assert.equal(storage.getItem(tokenKey), null);
  });
  const pending = () => json({ authenticated: false, recovery_required: true,
    recovery_handle: "alice", recovery_reference: "f0123456789abcdef0123456" }, 401);
  const approved = (hasKey = false) => json({ authenticated: true, can_create_login_key: true,
    has_login_key: hasKey, profile: { ...profile, session_provider: "recovered" } });
  await scenario("check approval in place, create a key only by explicit click", {
    token: "legacy", routes: { "GET auth/me": pending },
  }, async ({ $, routes, requests, click, storage }) => {
    assert.equal($("#sign-in-form").hidden, true);
    await click("#check-approval");
    assert.match($("#access-status").textContent, /pending/);
    routes["GET auth/me"] = offline;
    await click("#check-approval");
    assert.match($("#access-status").textContent, /online/);
    assert.equal($("#recovery-reference").value, "f0123456789abcdef0123456");
    assert.equal($("#make-key").hidden, true);
    assert.equal(storage.getItem(tokenKey), "legacy");
    routes["GET auth/me"] = () => approved();
    await click("#check-approval");
    assert.equal($("#access-dialog").open, true);
    assert.equal($("#make-key").hidden, false);
    assert.equal($("#sign-out").hidden, true);
    assert.equal($("#recovery-reference").value, "");
    assert.equal(requests.filter(r => r.resource === "auth/key").length, 0);
    await click("#make-key");
    assert.equal($("#issued-key").value, key);
    assert.equal(requests.filter(r => r.resource === "auth/key").length, 1);
  });
  await scenario("approved browser prompts at startup once, never replaces a key automatically", {
    url: "/", token: "approved", routes: { "GET auth/me": () => approved() },
  }, async ({ $, routes, requests, w }) => {
    assert.equal($("#access-dialog").open, true);
    assert.equal($("#make-key").hidden, false);
    assert.equal($("#sign-in-form").hidden, true);
    routes["GET auth/me"] = () => approved(true);
    w.dispatchEvent(new w.PageTransitionEvent("pageshow", { persisted: true }));
    await nextTick();
    assert.equal($("#access-dialog").open, false);
    assert.ok(!requests.some(r => r.resource === "auth/key"));
  });
  await scenario("pending focus check cannot reopen a dismissed dialog", {
    token: "legacy", routes: { "GET auth/me": pending },
  }, async ({ $, routes, w, click }) => {
    let complete;
    routes["GET auth/me"] = () => new Promise(res => { complete = res; });
    w.dispatchEvent(new w.Event("focus"));
    await click("#close-access");
    complete(approved());
    await nextTick();
    assert.equal($("#access-dialog").open, false);
    await click("[data-access]");
    await click("#use-saved-key");
    assert.equal($("#sign-in-form").hidden, false);
    assert.equal($("#legacy-recovery").hidden, true);
  });
  await scenario("login failure never signs in or leaks the key", { routes: { "POST auth/login": () => json({ ok: false, error: key }, 401) } }, async ({ $, storage, click, send }) => {
    await click("[data-access]");
    $("#login-key").value = key;
    $("#login-handle").value = "alice";
    await send("#sign-in-form");
    assert.match($("#access-status").textContent, /Check your handle/);
    assert.equal($("#login-key").value, "");
    assert.equal(storage.getItem(tokenKey), null);
  });
  await scenario("network failures preserve sessions, explicit offline logout clears locally", { token: "saved", routes: { "GET auth/me": offline, "POST auth/logout": offline } }, async ({ $, storage, click, routes }) => {
    assert.equal(storage.getItem(tokenKey), "saved");
    await click("[data-access]");
    assert.equal($("#retry-session").hidden, false);
    routes["GET auth/me"] = () => me(true);
    await click("#retry-session");
    assert.equal($("#rail-profile-label").textContent, "@alice");
    await click("[data-access]");
    await click("#sign-out");
    assert.match($("#toast").textContent, /locally/);
    assert.equal(storage.getItem(tokenKey), null);
  });
  await scenario("claim opens key setup, edits preserve existing token", { routes: { "POST profiles": () => json({ ok: true, profile, session_token: "new" }, 201) } }, async ({ $, click, send, storage }) => {
    await click("#view-researchers [data-open-profile-modal]");
    $("#prof-handle").value = "alice";
    await send("#profile-builder-form");
    assert.equal(storage.getItem(tokenKey), "new");
    assert.ok($("#access-dialog").open);
    assert.equal($("#make-key").hidden, false);
  });
  await scenario("verified recovery reference is not proof of control", { token: "legacy", routes: { "GET auth/me": () => json({ authenticated: false, recovery_required: true, recovery_handle: "alice", recovery_reference: "f0123456789abcdef0123456" }, 401) } }, async ({ $, storage, w, click, routes }) => {
    assert.equal($("#access-title").textContent, "Recover @alice");
    assert.equal($("#view-researchers [data-backup-emails]").hidden, true);
    assert.equal($("#legacy-recovery").hidden, false);
    assert.equal($("#recovery-reference").value, "f0123456789abcdef0123456");
    assert.equal($("#login-key").value, "");
    assert.equal($("#make-key").hidden, true);
    assert.match($("#access-hint").textContent, /Signing out cancels/);
    let copied;
    w.navigator.clipboard = { writeText: async (text) => { copied = text; } };
    await click("#copy-reference");
    assert.equal(copied, "f0123456789abcdef0123456");
    await click("#view-public-profile");
    assert.equal(w.location.pathname, "/@alice");
    assert.equal($("#recovery-reference").value, "");
    assert.equal($("#profile-detail-root [data-edit-profile]"), null);
    assert.equal(storage.getItem(tokenKey), "legacy");
    routes["GET auth/me"] = () => me(false);
    w.dispatchEvent(new w.PageTransitionEvent("pageshow", { persisted: true }));
    await nextTick();
    assert.equal($("#rail-profile-label").textContent, "@alice");
    assert.ok($("#profile-detail-root [data-edit-profile]"));
    assert.equal($("#view-profile [data-login-key]").hidden, false);
  });
  await scenario("failed external lookup preserves the first session and key setup", { routes: {
    "POST profiles": (req) => req.headers.Authorization ? offline()
      : json({ ok: true, profile, session_token: "new", enrichment_pending: true }, 201),
  } }, async ({ $, click, send, storage, requests }) => {
    await click("#view-researchers [data-open-profile-modal]");
    $("#prof-handle").value = "alice";
    $("#prof-github").value = "example";
    await send("#profile-builder-form");
    const posts = requests.filter((r) => r.method === "POST" && r.resource === "profiles");
    assert.equal(posts.length, 2);
    assert.equal(posts[1].headers.Authorization, "Bearer new");
    assert.equal(storage.getItem(tokenKey), "new");
    assert.ok($("#access-dialog").open);
    assert.equal($("#make-key").hidden, false);
    assert.match($("#toast").textContent, /profile is saved/);
  });
  let finish;
  await scenario("cross-tab sign-out while auth check is pending", { token: "old", routes: { "GET auth/me": () => new Promise((res) => { finish = res; }) } }, async ({ $, storage, w }) => {
    assert.equal($("#researchers-my-profile-btn").hidden, true);
    storage.removeItem(tokenKey);
    w.dispatchEvent(new w.StorageEvent("storage", { key: tokenKey }));
    finish(me());
    await nextTick();
    assert.equal($("#researchers-my-profile-btn").hidden, true);
    assert.equal(storage.getItem(tokenKey), null);
  });
  const backup = { id: "1234567890abcdef12345678", email: "alice+home@example.net", verified: false };
  const emails = (...entries) => json({ ok: true, emails: entries, limit: 5 });
  await scenario("private backup email add, verify and removal", {
    url: "/@alice", token: "saved", routes: {
      "GET auth/backup-emails": () => emails(),
      "POST auth/backup-emails": () => emails(backup),
      "POST auth/backup-emails/verify": () => emails({ ...backup, verified: true }),
      "POST auth/backup-emails/remove": () => emails(),
    },
  }, async ({ $, storage, requests, click, send, w }) => {
    assert.equal(requests.some(r => r.resource.includes("backup-emails")), false);
    await click("#profile-detail-root [data-backup-emails]");
    assert.ok($("#backup-dialog").open);
    assert.equal($("#backup-controls").disabled, false);
    $("#backup-address").value = backup.email;
    await send("#backup-add");
    assert.equal($("#backup-list strong").textContent, backup.email);
    assert.equal($("#backup-list .tag").textContent, "Pending");
    assert.ok($("#backup-list details").open);
    const link = new URL($("#backup-list a").href);
    assert.equal(link.protocol, "mailto:");
    assert.equal(link.pathname, "ricfulop@mit.edu");
    assert.ok(link.searchParams.get("body").includes(backup.id));
    assert.equal(decodeURIComponent(link.href).includes(backup.email), false);
    const code = "private-verification-code";
    $("#backup-list input").value = code;
    await send("#backup-list form");
    assert.equal($("#backup-list .tag").textContent, "Verified");
    assert.equal($("#backup-list form"), null);
    assert.equal($("#profile-detail-root").textContent.includes(backup.email), false);
    w.confirm = () => false;
    await click("[data-remove-email]");
    assert.ok($("#backup-list li"));
    w.confirm = () => true;
    await click("[data-remove-email]");
    assert.equal($("#backup-list li"), null);
    const calls = requests.filter(r => r.resource.includes("backup-emails"));
    assert.deepEqual(calls.map(r => r.body), [null, { email: backup.email }, { id: backup.id, code }, { id: backup.id }]);
    for (const r of calls) assert.equal(r.headers.Authorization, "Bearer saved");
    for (const secret of [backup.email, code]) {
      assert.equal(JSON.stringify(storage).includes(secret), false);
      assert.equal(requests.some(r => decodeURIComponent(r.href).includes(secret)), false);
    }
    await click("#close-backup");
    assert.equal($("#backup-dialog").open, false);
  });
  await scenario("backup email failures, stale responses and cross-tab logout", {
    token: "saved", routes: { "GET auth/backup-emails": offline },
  }, async ({ $, routes, click, storage, w }) => {
    await click("#view-researchers [data-backup-emails]");
    assert.ok($("#backup-controls").disabled);
    routes["GET auth/backup-emails"] = () => emails(backup);
    await click("#backup-retry");
    assert.equal($("#backup-list strong").textContent, backup.email);
    $("#backup-address").value = "not-saved@example.org";
    await click("#close-backup");
    assert.equal($("#backup-address").value, "");
    assert.equal($("#backup-list").textContent, "");
    routes["GET auth/backup-emails"] = () => new Promise(res => { finish = res; });
    await click("#view-researchers [data-backup-emails]");
    storage.removeItem(tokenKey);
    w.dispatchEvent(new w.StorageEvent("storage", { key: tokenKey }));
    finish(emails(backup));
    await nextTick();
    assert.equal($("#backup-dialog").open, false);
    assert.equal(w.document.body.innerHTML.includes(backup.email), false);
    assert.ok($("#view-researchers [data-backup-emails]").hidden);
  });
  await scenario("email revalidation after session expiry", {
    token: "saved", url: "/@bob", routes: { "GET auth/backup-emails": guest },
  }, async ({ $, routes, click, storage }) => {
    assert.equal($("#profile-detail-root [data-backup-emails]"), null);
    routes["GET auth/me"] = guest;
    await click("#view-researchers [data-backup-emails]");
    assert.equal($("#backup-dialog").open, false);
    assert.equal(storage.getItem(tokenKey), null);
  });
  await scenario("late follow result after logout cannot restore the old session", { token: "saved", routes: { "POST profiles/bob/unfollow": () => new Promise((res) => { finish = res; }) } }, async ({ $, storage, requests, click }) => {
    await click("[data-follow-handle=bob]");
    const follow = requests.find((r) => r.resource === "profiles/bob/unfollow");
    assert.equal(follow.headers.Authorization, "Bearer saved");
    await click("[data-access]");
    await click("#sign-out");
    finish(json({ ok: true, following: false }));
    await nextTick();
    assert.equal(storage.getItem(tokenKey), null);
    assert.equal(storage.getItem(followKey), null);
    assert.equal($("#rail-profile-label").textContent, "Create Profile");
  });
}
runTests().catch((e) => { console.error(e); process.exitCode = 1; });
