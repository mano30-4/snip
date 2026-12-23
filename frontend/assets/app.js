const app = document.querySelector("#app");
const accessKey = "snip_access";
const setupKey = "snip_password_setup";
const workspaceKey = "snip_workspace";
const roleNames = { admin: "Admin", coordinator: "Coordinator", member: "Member", viewer: "Viewer" };

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

async function api(path, { method = "GET", body, token = sessionStorage.getItem(accessKey), image = false, download = false } = {}) {
  const headers = { Accept: image ? "image/png" : download ? "*/*" : "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body && !(body instanceof URLSearchParams)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }

  const response = await fetch(path, { method, headers, body });
  if (response.status === 204) return;
  if ((image || download) && response.ok) return response.blob();

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
    const error = new Error(detail?.replace(/^Value error, /, "") || "Something went wrong. Try again.");
    error.status = response.status;
    throw error;
  }
  return data;
}

function brand(href = "/") {
  return `<a class="brand" href="${href}"><span class="brand-mark" aria-hidden="true">s/</span>snip<span class="brand-dot" aria-hidden="true">.</span></a>`;
}

function notice(message, tone = "info") {
  return `<div class="notice ${tone}">${escapeHtml(message)}</div>`;
}

function authScreen(title, body, footer = "", theme = "") {
  document.title = `${title} · Snip`;
  app.innerHTML = `
    <main class="auth-page ${theme}">
      <header class="auth-brand">${brand()}${theme === "admin-auth" ? '<span class="brand-label">Admin console</span>' : ""}</header>
      <section class="card auth-card">${body}</section>
      ${footer ? `<footer class="auth-footer">${footer}</footer>` : ""}
    </main>`;
}

function bindForm(id, submit) {
  const form = document.getElementById(id);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    const errorBox = form.querySelector(".form-error");
    errorBox.textContent = "";
    button.disabled = true;
    try {
      await submit(Object.fromEntries(new FormData(form)));
    } catch (error) {
      errorBox.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function saveSession(token) {
  sessionStorage.removeItem(setupKey);
  sessionStorage.setItem(accessKey, token.access_token);
}

function linksPage(user, workspaceId, linkId) {
  const params = new URLSearchParams();
  if (workspaceId) params.set("workspace", workspaceId);
  if (linkId) params.set("link", linkId);
  const path = user.role === "admin" ? "/admin/links" : "/links/dashboard";
  return `${path}${params.size ? `?${params}` : ""}`;
}

function canManageLink(user, link) {
  return user.role === "admin" || user.role === "coordinator" || (user.role === "member" && link.created_by === user.id);
}

function workspaceSelection(workspaces) {
  const requested = new URLSearchParams(location.search).get("workspace") || sessionStorage.getItem(workspaceKey);
  return workspaces.some(workspace => String(workspace.id) === requested) ? requested : String(workspaces[0]?.id || "");
}

function downloadCsv(filename, headings, rows) {
  const cell = value => {
    const text = String(value ?? "");
    const safe = /^\s*[=+@-]|^[\t\r]/.test(text) ? `'${text}` : text;
    return `"${safe.replaceAll('"', '""')}"`;
  };
  const csv = [headings, ...rows].map(row => row.map(cell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function startGoogle(path, method = "GET") {
  const { authorization_url } = await api(path, { method });
  const redirect = new URL(authorization_url);
  const callback = new URL(redirect.searchParams.get("redirect_uri"));
  if (callback.origin !== location.origin) {
    throw new Error(`Open Snip at ${callback.origin} to use Google sign-in.`);
  }
  location.assign(redirect);
}

function bindGoogle(path, method) {
  const button = document.getElementById("google");
  button.addEventListener("click", async () => {
    const errorBox = document.getElementById("google-error");
    errorBox.textContent = "";
    button.disabled = true;
    try {
      await startGoogle(path, method);
    } catch (error) {
      errorBox.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function loginScreen(admin = false, message = "", email = "") {
  const title = admin ? "Admin sign in" : "Sign in to Snip";
  const footer = admin
    ? 'Setting up Snip? <a href="/setup">Register your company</a> <span>·</span> <a href="/sign-in">Employee sign in</a>'
    : 'Workspace admin? <a href="/admin/sign-in">Admin sign in</a>';
  authScreen(title, `
    <h1>${title}</h1>
    <p class="intro">${admin ? "Use your administrator account to manage your workspace." : "Use your work email to access your workspace."}</p>
    ${message ? notice(message, "success") : ""}
    ${admin ? "" : notice("First time here? Use the temporary password your admin gave you.")}
    <form id="login">
      <label>${admin ? "Admin email" : "Work email"}
        <input name="email" type="email" autocomplete="username" placeholder="you@company.com" required value="${escapeHtml(email)}">
      </label>
      <label>Password
        <input name="password" type="password" autocomplete="current-password" maxlength="64" required>
      </label>
      <p class="form-error" role="alert"></p>
      <button class="button primary full" type="submit">${admin ? "Sign in to admin console" : "Sign in"}</button>
    </form>
    ${admin ? '<p class="subtle centered footnote">Admin sessions expire after 30 minutes.</p>' : `
      <div class="divider"><span>or</span></div>
      <button id="google" class="button google full" type="button"><img src="/assets/google-g.png" alt="">Sign in with Google</button>
      <p id="google-error" class="form-error" role="alert"></p>
      <button id="email-code" class="text-button centered" type="button">Email me a sign-in code</button>
    `}`, footer, admin ? "admin-auth" : "");

  bindForm("login", async fields => {
    const credentials = new URLSearchParams({ username: fields.email.trim(), password: fields.password });
    let token;
    try {
      token = await api(admin ? "/admin/login" : "/login", { method: "POST", body: credentials, token: null });
    } catch (error) {
      if (error.status === 403 && ["Temporary password has expired", "Account is disabled"].includes(error.message)) {
        loginStatusScreen(error.message, admin);
        return;
      }
      throw error;
    }
    if (token.password_change_required) {
      sessionStorage.removeItem(accessKey);
      sessionStorage.setItem(setupKey, token.access_token);
      location.assign("/set-password");
      return;
    }
    saveSession(token);
    location.assign(admin ? "/admin" : "/home");
  });

  if (!admin) {
    bindGoogle("/login/google?authorization_url=true");
    document.getElementById("email-code").addEventListener("click", () => otpScreen(document.querySelector('#login [name="email"]').value));
  }
}

function loginStatusScreen(title, admin) {
  const expired = title === "Temporary password has expired";
  authScreen(title, `
    <span class="status-mark ${expired ? "expired" : "disabled"}" aria-hidden="true">!</span>
    <h1>${title}</h1>
    <p class="intro">${expired ? "Ask your workspace admin to issue a new temporary password." : "Contact your workspace admin if you need access restored."}</p>
    <a class="button secondary full" href="${admin ? "/admin/sign-in" : "/sign-in"}">Back to sign in</a>`);
}

function otpScreen(email, codeRequested = false) {
  const title = codeRequested ? "Check your inbox" : "Sign in with an email code";
  authScreen(title, `
    <h1>${title}</h1>
    <p class="intro">${codeRequested
      ? `If your account is eligible, we sent a six-digit code to <strong>${escapeHtml(email)}</strong>. It expires in 10 minutes.`
      : "Enter your work email to request a code for your active account."}</p>
    <form id="otp">
      ${codeRequested
        ? '<label>Sign-in code<input name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>'
        : `<label>Work email<input type="email" name="email" autocomplete="username" value="${escapeHtml(email)}" placeholder="you@company.com" required></label>`}
      <p class="form-error" role="alert"></p>
      <button class="button primary full" type="submit">${codeRequested ? "Verify and sign in" : "Send sign-in code"}</button>
    </form>
    ${codeRequested ? '<button id="resend-code" class="text-button centered footnote" type="button">Request a new code</button><p id="resend-status" class="subtle centered" role="status"></p>' : ""}
  `, '<a href="/sign-in">Back to password sign in</a>');

  bindForm("otp", async fields => {
    if (codeRequested) {
      saveSession(await api("/login/otp/verify", { method: "POST", body: { email, code: fields.code }, token: null }));
      location.assign("/home");
      return;
    }
    const address = fields.email.trim();
    await api("/login/otp", { method: "POST", body: { email: address }, token: null });
    otpScreen(address, true);
  });

  if (codeRequested) {
    const resend = document.getElementById("resend-code");
    resend.addEventListener("click", async () => {
      resend.disabled = true;
      const feedback = document.getElementById("resend-status");
      try {
        await api("/login/otp", { method: "POST", body: { email }, token: null });
        document.querySelector('[name="code"]').value = "";
        document.querySelector(".form-error").textContent = "";
        feedback.textContent = "If your account is eligible, a new code is on its way.";
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        resend.disabled = false;
      }
    });
  }
}

function setupScreen() {
  document.title = "Register your company · Snip";
  app.innerHTML = `
    <main class="setup-page">
      <aside class="setup-aside">
        ${brand()}
        <div>
          <h1>Set up Snip<br>for your team</h1>
          <p>Register your company to become its first admin. You can then add teammates with the same work email domain.</p>
        </div>
        <p class="setup-footer">Already have a workspace? <a href="/admin/sign-in">Admin sign in</a></p>
      </aside>
      <div class="setup-content">
        <section class="card setup-card">
          <h2>Register your company</h2>
          <p class="intro">Enter your details and choose a password for your admin account.</p>
          <form id="setup">
            <label>Your full name<input name="name" autocomplete="name" maxlength="150" placeholder="Priya Raman" required></label>
            <label>Work email<input name="email" type="email" autocomplete="email" placeholder="priya@company.com" required></label>
            <label>Tenant name<input name="tenant_name" autocomplete="organization" maxlength="150" placeholder="Your company name" required></label>
            <label>Company email domain<input id="domain" value="" placeholder="From your work email" readonly></label>
            <label>Password<input name="password" type="password" autocomplete="new-password" maxlength="64" required></label>
            <p class="form-error" role="alert"></p>
            <button class="button primary full" type="submit">Register company</button>
          </form>
        </section>
      </div>
    </main>`;
  document.querySelector('#setup [name="email"]').addEventListener("input", event => {
    const email = event.target.value.trim();
    document.getElementById("domain").value = email.includes("@") ? email.split("@").at(-1).toLowerCase() : "";
  });
  bindForm("setup", async fields => {
    if (new TextEncoder().encode(fields.password).length > 72) throw new Error("Password must be at most 72 bytes.");
    await api("/company_registration", { method: "POST", body: fields, token: null });
    history.replaceState(null, "", "/admin/sign-in");
    loginScreen(true, "Company registered. Sign in with your new admin account.", fields.email);
  });
}

function passwordScreen(reset) {
  const hash = new URLSearchParams(location.hash.slice(1));
  const token = reset ? hash.get("token") : sessionStorage.getItem(setupKey);
  if (reset && location.hash) history.replaceState(null, "", location.pathname);

  if (!token) {
    authScreen("Password link unavailable", `
      <h1>${reset ? "Password link unavailable" : "Sign in to set your password"}</h1>
      <p class="intro">${reset ? "Open the link in your reset email or ask your workspace admin for a new one." : "Use the temporary password your workspace admin gave you."}</p>
      <a class="button primary full" href="/sign-in">Go to sign in</a>`);
    return;
  }

  const title = reset ? "Reset your password" : "Set your password";
  const intro = reset ? "Choose a new password for your work account." : "Choose your own password to finish signing in. Your temporary password stops working once you save.";
  authScreen(title, `
    <h1>${title}</h1><p class="intro">${intro}</p>
    <form id="password">
      <label>New password<input type="password" name="new_password" autocomplete="new-password" minlength="9" maxlength="63" aria-describedby="password-rules" required></label>
      <p class="subtle field-note" id="password-rules">Use 9–63 characters, including a lowercase letter, an uppercase letter, and a number.</p>
      <label>Confirm password<input type="password" name="confirm" autocomplete="new-password" required></label>
      <p class="form-error" role="alert"></p>
      <button class="button primary full" type="submit">${reset ? "Save new password" : "Save password and continue"}</button>
    </form>`, '<a id="cancel-password" href="/sign-in">Back to sign in</a>');
  document.getElementById("cancel-password").addEventListener("click", () => sessionStorage.removeItem(setupKey));
  bindForm("password", async fields => {
    if (fields.new_password !== fields.confirm) throw new Error("The passwords do not match.");
    let result;
    try {
      result = await api("/change_password", { method: "POST", body: { new_password: fields.new_password }, token });
    } catch (error) {
      if (error.status === 401) {
        throw new Error(reset ? "This reset link has expired or already been used. Ask your workspace admin for a new link." : "Your setup session expired. Sign in again with your temporary password.");
      }
      throw error;
    }
    if (reset) {
      sessionStorage.removeItem(accessKey);
      sessionStorage.removeItem(setupKey);
      history.replaceState(null, "", "/sign-in");
      loginScreen(false, "Password saved. Sign in with your new password.");
      return;
    }
    saveSession(result);
    location.replace("/home");
  });
}

async function googleCallbackScreen() {
  const query = location.search;
  const linking = new URLSearchParams(query).get("state")?.startsWith("link-");
  history.replaceState(null, "", location.pathname);
  authScreen("Google sign in", '<h1>Connecting to Snip</h1><p class="intro" role="status">Finishing Google sign-in…</p>');
  try {
    saveSession(await api(`/auth/callback${query}`, { token: null }));
    location.replace(linking ? "/account" : "/home");
  } catch (error) {
    authScreen("Google sign-in failed", `
      <h1>Google sign-in couldn’t finish</h1>
      <p class="intro">${escapeHtml(error.message)}</p>
      ${linking ? "" : '<p class="subtle">If this is your first time using Google, sign in with your work account and link Google from Home.</p>'}
      <a class="button primary full" href="${linking ? "/account" : "/sign-in"}">${linking ? "Back to account" : "Back to sign in"}</a>`);
  }
}

function workspaceScreen(account, title, content) {
  const { user, workspace_name } = account;
  const admin = user.role === "admin";
  const home = admin ? "/admin" : "/home";
  const pages = admin
    ? [["Users", "/admin"], ["Workspaces", "/admin/workspaces"], ["Links", "/admin/links"]]
    : user.role === "viewer"
      ? [["Shared with me", "/shared-links/dashboard"]]
      : [["Workspaces", "/workspaces/dashboard"], ["Links", "/links/dashboard"]];
  if (user.role === "coordinator") pages.push(["People", "/people"]);
  if (user.role !== "viewer") pages.push(["Trash", "/trash"]);
  pages.push(["Reports", "/reports/dashboard"], ["Notifications", "/notifications/dashboard"]);
  if (admin) pages.push(["Email log", "/admin/email-log"]);
  pages.push(["Account", "/account"]);
  document.title = `${title} · Snip`;
  app.innerHTML = `
    <div class="workspace ${admin ? "admin-workspace" : ""}">
      <aside class="sidebar">
        <header>${brand(home)}${admin ? '<span class="brand-label">Admin console</span>' : ""}</header>
        <div class="workspace-name"><span class="workspace-avatar" aria-hidden="true">${escapeHtml(workspace_name.slice(0, 1).toUpperCase())}</span><div><strong>${escapeHtml(workspace_name)}</strong><small>@${escapeHtml(account.domain)}</small></div></div>
        <nav aria-label="Workspace">
          ${pages.map(([label, href]) => `<a href="${href}" ${title === label || (title === "Add user" && label === "People") || (title === "Link details" && label === "Links") ? 'aria-current="page"' : ""}>${label}${label === "Notifications" ? '<span id="nav-unread" class="nav-unread" hidden></span>' : ""}</a>`).join("")}
        </nav>
        <footer class="sidebar-footer">
          <div><strong>${escapeHtml(user.name)}</strong><span>${roleNames[user.role]}</span></div>
          <button id="sign-out" class="text-button" type="button">Sign out</button>
        </footer>
      </aside>
      <main class="workspace-main">${content}</main>
    </div>`;
  document.getElementById("sign-out").addEventListener("click", () => {
    sessionStorage.removeItem(accessKey);
    sessionStorage.removeItem(setupKey);
    sessionStorage.removeItem(workspaceKey);
    location.replace(admin ? "/admin/sign-in" : "/sign-in");
  });
  if (title !== "Notifications") {
    const unread = document.getElementById("nav-unread");
    api("/notifications").then(data => updateUnread(data.unread_count, unread)).catch(() => {});
  }
}

function updateUnread(count, badge = document.getElementById("nav-unread")) {
  if (!badge) return;
  badge.hidden = !count;
  badge.textContent = count > 99 ? "99+" : count;
}

function accountScreen(account) {
  const { user, workspace_name, google_linked } = account;
  workspaceScreen(account, "Account", `
    <header class="page-head"><div>
      <p class="page-context">${escapeHtml(workspace_name)}</p>
      <h1>Your account</h1>
    </div></header>
    <div class="home-grid">
      <section class="card home-card">
        <h2>${escapeHtml(user.name)}</h2>
        <dl><div><dt>Work email</dt><dd>${escapeHtml(user.email)}</dd></div><div><dt>Role</dt><dd>${roleNames[user.role]}</dd></div><div><dt>Employee ID</dt><dd>${user.id}</dd></div></dl>
      </section>
      ${user.role === "admin" ? "" : `<section class="card home-card">
        <h2>Google sign-in</h2>
        ${google_linked
          ? '<p><span class="badge active">Connected</span></p><p class="subtle">You can sign in to Snip with your linked Google account.</p>'
          : '<p class="subtle">Link the Google account that uses your work email.</p><button class="button google" id="google" type="button"><img src="/assets/google-g.png" alt="">Link Google account</button><p id="google-error" class="form-error" role="alert"></p>'}
      </section>`}
    </div>`);
  if (user.role !== "admin" && !google_linked) bindGoogle("/auth/google/link", "POST");
}

async function sharedLinksScreen(account) {
  workspaceScreen(account, "Shared with me", `
    <header class="page-head"><div><h1>Shared with me</h1><p class="intro">Links you have access to, with their click counts and expiration dates.</p></div></header>
    <section class="card">
      <div class="table-controls"><input id="shared-search" type="search" placeholder="Search shared links" aria-label="Search shared links"><button id="export-shared" class="button secondary small" type="button" disabled>Export CSV</button></div>
      <p id="shared-feedback" class="field-note page-feedback" role="status"></p>
      <div class="table-scroll"><table><thead><tr><th>Short link</th><th>Destination URL</th><th>Total clicks</th><th>Access ends</th></tr></thead><tbody id="shared-link-rows"><tr><td colspan="4" class="empty">Loading shared links…</td></tr></tbody></table></div>
    </section>`);
  const rows = document.getElementById("shared-link-rows");
  const search = document.getElementById("shared-search");
  const exportButton = document.getElementById("export-shared");
  let links = [];
  const visibleLinks = () => links.filter(link => `${link.short_url} ${link.original_url}`.toLowerCase().includes(search.value.trim().toLowerCase()));
  function render() {
    const visible = visibleLinks();
    rows.innerHTML = visible.length ? visible.map(link => `<tr><td><a href="/s/${encodeURIComponent(link.short_url)}" target="_blank" rel="noopener">${escapeHtml(location.host + "/s/" + link.short_url)}</a></td>
      <td class="link-destination">${escapeHtml(link.original_url)}</td><td>${link.clicks.toLocaleString()}</td><td>${escapeHtml(localDate(link.end_date))}</td></tr>`).join("") : `<tr><td colspan="4" class="empty">${links.length ? "No links match your search." : "No links have been shared with you."}</td></tr>`;
    exportButton.disabled = !visible.length;
  }
  search.addEventListener("input", render);
  exportButton.addEventListener("click", () => downloadCsv("shared-links.csv", ["Short link", "Destination URL", "Total clicks", "Access ends"], visibleLinks().map(link => [location.origin + "/s/" + link.short_url, link.original_url, link.clicks, link.end_date])));
  try {
    links = await api("/shared-links");
    render();
  } catch (error) {
    rows.innerHTML = '<tr><td colspan="4" class="empty">Couldn’t load shared links.</td></tr>';
    document.getElementById("shared-feedback").textContent = error.message;
  }
}

async function workspacesScreen(account) {
  const { user } = account;
  const coordinator = user.role === "coordinator";
  const canCreate = user.role === "admin" || coordinator;
  workspaceScreen(account, "Workspaces", `
      <header class="page-head"><div><h1>Workspaces</h1><p id="workspace-summary" class="intro">${canCreate ? "Company workspaces" : "Your assigned workspaces"}</p></div>
        ${canCreate ? '<button id="create-workspace-button" class="button primary" type="button">+ New workspace</button>' : ""}</header>
      <p id="workspace-feedback" class="field-note page-feedback" role="status"></p>
      <div id="workspace-cards" class="workspace-cards" aria-live="polite"><p class="subtle">Loading workspaces…</p></div>
      ${canCreate ? `
        <dialog id="create-workspace-dialog" class="card action-dialog" aria-labelledby="create-workspace-title">
          <h2 id="create-workspace-title">New workspace</h2>
          <form id="create-workspace-form">
            <label>Workspace name<input name="name" maxlength="150" required autofocus></label>
            <p class="form-error" role="alert"></p>
            <div class="form-actions">
              <button id="cancel-workspace-create" class="button secondary" type="button">Cancel</button>
              <button class="button primary" type="submit">Create workspace</button>
            </div>
          </form>
        </dialog>` : ""}`);
  const cards = document.getElementById("workspace-cards");
  const feedback = document.getElementById("workspace-feedback");
  let renderVersion = 0;
  async function refresh() {
    const version = ++renderVersion;
    const workspaces = await api("/workspaces");
    if (version !== renderVersion) return;
    document.getElementById("workspace-summary").textContent = `${workspaces.length} ${workspaces.length === 1 ? "workspace" : "workspaces"}${canCreate ? ` in ${account.workspace_name}` : " assigned to you"}`;
    cards.innerHTML = workspaces.length ? workspaces.map(workspace => `<article class="card workspace-card">
      <a class="workspace-card-name" href="${escapeHtml(linksPage(user, workspace.id))}">${escapeHtml(workspace.name)}</a>
      <span class="subtle" data-workspace-count="${workspace.id}">Loading links…</span>
      <div class="workspace-card-actions"><a class="text-button" href="${escapeHtml(linksPage(user, workspace.id))}">View links →</a>
      ${coordinator ? `<a class="text-button" href="/people?workspace=${workspace.id}">Add member</a>` : ""}</div>
    </article>`).join("") : '<div class="card empty">No workspaces yet.</div>';
    await Promise.all(workspaces.map(async workspace => {
      const count = cards.querySelector(`[data-workspace-count="${workspace.id}"]`);
      try {
        const links = await api(`/workspaces/${workspace.id}/links`);
        if (version === renderVersion && count) count.textContent = `${links.length} ${links.length === 1 ? "link" : "links"}`;
      } catch {
        if (version === renderVersion && count) count.textContent = "Link count unavailable";
      }
    }));
  }
  if (canCreate) {
    const dialog = document.getElementById("create-workspace-dialog");
    const form = document.getElementById("create-workspace-form");
    document.getElementById("create-workspace-button").addEventListener("click", () => {
      form.reset();
      form.querySelector(".form-error").textContent = "";
      dialog.showModal();
    });
    document.getElementById("cancel-workspace-create").addEventListener("click", () => dialog.close());
    bindForm("create-workspace-form", async fields => {
      const workspace = await api("/create/createworkspace", { method: "POST", body: fields });
      sessionStorage.setItem(workspaceKey, String(workspace.id));
      dialog.close();
      feedback.textContent = `${workspace.name} created.`;
      await refresh();
    });
  }
  await refresh();
}

async function peopleScreen(account) {
  workspaceScreen(account, "People", `
    <header class="page-head"><div><h1>People</h1><p class="intro">Invite employees and add them to workspaces.</p></div><a class="button primary" href="/team/add-user">+ Add user</a></header>
    <div class="add-layout"><section class="card add-card"><h2>Add existing employee</h2>
      <form id="add-workspace-member-form">
        <label>Workspace<select name="workspace_id" class="workspace-select" required disabled><option>Loading workspaces…</option></select></label>
        <label>Employee ID<input name="user_id" type="number" min="1" step="1" required></label>
        <p class="form-error" role="alert"></p>
        <p id="people-feedback" class="field-note page-feedback" role="status"></p>
        <div class="form-actions"><button class="button primary" type="submit" disabled>Add to workspace</button></div>
      </form></section><section class="card next-card"><h2>Invite someone new</h2><p>Create a Member or Viewer account first, then use their employee ID to add them to a workspace.</p><a class="button secondary" href="/team/add-user">Add user</a></section></div>`);
  const form = document.getElementById("add-workspace-member-form");
  const picker = form.elements.workspace_id;
  await loadWorkspaceOptions(picker);
  form.elements.user_id.value = new URLSearchParams(location.search).get("employee") || "";
  form.querySelector('[type="submit"]').disabled = picker.disabled;
  picker.addEventListener("change", () => sessionStorage.setItem(workspaceKey, picker.value));
  bindForm("add-workspace-member-form", async fields => {
    await api("/workspace/add_member", { method: "POST", body: { workspace_id: Number(fields.workspace_id), user_id: Number(fields.user_id) } });
    document.getElementById("people-feedback").textContent = "Employee added to workspace.";
    form.elements.user_id.value = "";
  });
}

function linkTable(user) {
  const bulk = ["admin", "coordinator"].includes(user.role);
  return `
    <section class="card links-panel">
      <div class="table-controls"><div class="filters" id="link-filters"><button type="button" data-link-filter="all" aria-pressed="true">All <span id="all-link-count"></span></button><button type="button" data-link-filter="mine" aria-pressed="false">Created by me <span id="mine-link-count"></span></button></div><div class="table-tools"><input id="link-search" type="search" placeholder="Search URLs and owners" aria-label="Search links"><button class="button secondary small" id="export-links" type="button" disabled>Export CSV</button></div></div>
      ${bulk ? '<div id="bulk-actions" class="bulk-actions" hidden><span id="selected-link-count"></span><button id="bulk-trash" class="button secondary small" type="button">Move to Trash</button></div>' : ""}
    <div class="table-scroll" tabindex="0" role="region" aria-label="Workspace links">
      <table class="links-table">
        <thead><tr>${bulk ? '<th class="checkbox-cell"><input id="select-all-links" class="link-checkbox" type="checkbox" aria-label="Select all visible links"></th>' : ""}<th scope="col">Short link</th><th scope="col">Destination URL</th><th scope="col">Owner</th><th scope="col">Total clicks</th><th scope="col" class="actions-head">Actions</th></tr></thead>
        <tbody id="link-rows"><tr><td colspan="${bulk ? 6 : 5}" class="empty">Choose a workspace to see its links.</td></tr></tbody>
      </table>
    </div>
    </section>
    <dialog id="link-dialog" class="card action-dialog" aria-labelledby="link-dialog-title"></dialog>`;
}

function renderLinkRows(rows, links, user, selected, bulk) {
  rows.innerHTML = links.length ? links.map(link => `<tr class="${user.role === "member" && link.created_by === user.id ? "own-link" : ""}${selected.has(link.id) ? " selected-link" : ""}">
      ${bulk ? `<td class="checkbox-cell"><input class="link-checkbox" type="checkbox" data-select-link="${link.id}" ${selected.has(link.id) ? "checked" : ""} aria-label="Select ${escapeHtml(link.short_url)}"></td>` : ""}
      <td><a href="${escapeHtml(linksPage(user, link.workspace_id, link.id))}">${escapeHtml(location.host + "/s/" + link.short_url)}</a></td>
      <td class="link-destination">${escapeHtml(link.original_url)}</td>
      <td>${escapeHtml(link.owner_name)}${link.created_by === user.id ? ' <span class="badge active">You</span>' : ""}</td>
      <td>${link.clicks.toLocaleString()}</td>
      <td><div class="row-actions">
        ${canManageLink(user, link) ? `<button class="button secondary small" type="button" data-link-action="edit" data-link-id="${link.id}">Edit</button>` : ""}
        <a class="button secondary small" href="${escapeHtml(linksPage(user, link.workspace_id, link.id))}">${canManageLink(user, link) ? "Details" : "View stats"}</a>
        <button class="button secondary small" type="button" data-link-action="qr" data-link-id="${link.id}">QR code</button>
        ${user.role === "admin" ? `<button class="button secondary small" type="button" data-link-action="viewer" data-link-id="${link.id}">Add viewer</button>` : ""}
        ${canManageLink(user, link) ? `<button class="button danger-outline small" type="button" data-link-action="trash" data-link-id="${link.id}">Trash</button>` : ""}
      </div></td>
    </tr>`).join("") : `<tr><td colspan="${bulk ? 6 : 5}" class="empty">No links match this view.</td></tr>`;
}

async function loadWorkspaceOptions(select) {
  const workspaces = await api("/workspaces");
  select.innerHTML = workspaces.length
    ? workspaces.map(workspace =>
        `<option value="${workspace.id}">${escapeHtml(workspace.name)}</option>`
      ).join("")
    : '<option value="">No workspaces yet</option>';
  select.disabled = workspaces.length === 0;
  if (workspaces.length) {
    select.value = workspaceSelection(workspaces);
    sessionStorage.setItem(workspaceKey, select.value);
  }
  return workspaces;
}

async function setupWorkspaceLinks(user, picker) {
  const rows = document.getElementById("link-rows");
  const feedback = document.getElementById("link-status");
  const dialog = document.getElementById("link-dialog");
  const form = document.getElementById("create-link");
  const createButton = form.querySelector('[type="submit"]');
  const search = document.getElementById("link-search");
  const filters = document.getElementById("link-filters");
  const exportButton = document.getElementById("export-links");
  const selectAll = document.getElementById("select-all-links");
  const bulk = Boolean(selectAll);
  const selected = new Set();
  let filter = "all";
  let links = [];
  let requestNumber = 0;
  const visibleLinks = () => links.filter(link => (filter === "all" || link.created_by === user.id) && `${link.short_url} ${link.original_url} ${link.owner_name}`.toLowerCase().includes(search.value.trim().toLowerCase()));

  function updateBulkSelection() {
    if (!bulk) return;
    const visible = visibleLinks();
    selectAll.disabled = !visible.length;
    selectAll.checked = visible.length > 0 && visible.every(link => selected.has(link.id));
    selectAll.indeterminate = selected.size > 0 && !selectAll.checked;
    document.getElementById("bulk-actions").hidden = !selected.size;
    document.getElementById("selected-link-count").textContent = `${selected.size} selected`;
    rows.querySelectorAll("[data-select-link]").forEach(checkbox => {
      checkbox.checked = selected.has(Number(checkbox.dataset.selectLink));
      checkbox.closest("tr").classList.toggle("selected-link", checkbox.checked);
    });
  }

  function renderRows() {
    const visible = visibleLinks();
    renderLinkRows(rows, visible, user, selected, bulk);
    document.getElementById("all-link-count").textContent = links.length;
    document.getElementById("mine-link-count").textContent = links.filter(link => link.created_by === user.id).length;
    exportButton.disabled = !visible.length;
    updateBulkSelection();
  }

  bindForm("create-link", async fields => {
      feedback.textContent = "";
      if (!fields.workspace_id) throw new Error("Select a workspace");
      picker.disabled = true;
      try {
        const link = await api("/links", {
          method: "POST",
          body: { ...fields, workspace_id: Number(fields.workspace_id) },
        });
        links.unshift({ ...link, owner_name: user.name, clicks: 0 });
        form.elements.short_url.value = "";
        form.elements.long_url.value = "";
        selected.clear();
        renderRows();
        feedback.textContent = "Link created.";
      } finally {
        picker.disabled = false;
      }
  });

  search.addEventListener("input", () => { selected.clear(); renderRows(); });
  filters.addEventListener("click", event => {
    const button = event.target.closest("[data-link-filter]");
    if (!button) return;
    filter = button.dataset.linkFilter;
    filters.querySelector('[aria-pressed="true"]').setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    selected.clear();
    renderRows();
  });
  exportButton.addEventListener("click", () => downloadCsv("links.csv", ["Short link", "Destination URL", "Owner", "Total clicks"], visibleLinks().map(link => [location.origin + "/s/" + link.short_url, link.original_url, link.owner_name, link.clicks])));

  if (bulk) {
    selectAll.addEventListener("change", () => {
      selected.clear();
      if (selectAll.checked) visibleLinks().forEach(link => selected.add(link.id));
      updateBulkSelection();
    });
    rows.addEventListener("change", event => {
      const checkbox = event.target.closest("[data-select-link]");
      if (!checkbox) return;
      const id = Number(checkbox.dataset.selectLink);
      if (checkbox.checked) selected.add(id);
      else selected.delete(id);
      updateBulkSelection();
    });
    document.getElementById("bulk-trash").addEventListener("click", () => {
      const chosen = links.filter(link => selected.has(link.id));
      dialog.innerHTML = `<h2 id="link-dialog-title">Move ${chosen.length} links to Trash?</h2><p>These links stop redirecting until restored.</p><form id="bulk-trash-form"><p class="form-error" role="alert"></p><div class="form-actions"><button id="cancel-bulk-trash" class="button secondary" type="button">Cancel</button><button class="button danger" type="submit">Move to Trash</button></div></form>`;
      document.getElementById("cancel-bulk-trash").addEventListener("click", () => dialog.close());
      bindForm("bulk-trash-form", async () => {
        const successes = new Set();
        const failures = [];
        for (const item of chosen) {
          try {
            await api(`/links/${item.id}`, { method: "DELETE" });
            successes.add(item.id);
          } catch (error) { failures.push(`${item.short_url}: ${error.message}`); }
        }
        links = links.filter(item => !successes.has(item.id));
        selected.clear();
        dialog.close();
        renderRows();
        feedback.textContent = `${successes.size} links moved to Trash.${failures.length ? ` ${failures.join(" · ")}` : ""}`;
      });
      dialog.showModal();
    });
  }

  rows.addEventListener("click", event => {
    const button = event.target.closest("[data-link-action]");
    if (!button) return;
    const link = links.find(item => item.id === Number(button.dataset.linkId));
    if (!link) return;
    if (button.dataset.linkAction === "qr") {
      showLinkQr(dialog, link);
      return;
    }
    if (button.dataset.linkAction === "viewer") {
      showAddViewer(dialog, link);
      return;
    }
    if (button.dataset.linkAction === "trash") {
      trashLinkDialog(dialog, link, () => {
        links = links.filter(item => item.id !== link.id);
        selected.delete(link.id);
        renderRows();
        feedback.textContent = "Link moved to Trash.";
      });
      return;
    }

    editLinkDialog(dialog, link, "/links", () => {
      if (!links.includes(link)) return;
      renderRows();
      feedback.textContent = "Link updated.";
    });
  });

  async function loadLinks() {
    const workspaceId = picker.value;
    const currentRequest = ++requestNumber;
    feedback.textContent = "";
    links = [];
    selected.clear();
    createButton.disabled = true;
    renderRows();
    rows.innerHTML = `<tr><td colspan="${bulk ? 6 : 5}" class="empty">${workspaceId ? "Loading links…" : "No workspaces yet."}</td></tr>`;
    if (!workspaceId) return;
    sessionStorage.setItem(workspaceKey, workspaceId);
    history.replaceState(null, "", linksPage(user, workspaceId));

    try {
      const result = await api(`/workspaces/${encodeURIComponent(workspaceId)}/links`);
      if (currentRequest !== requestNumber) return;
      links = result;
      renderRows();
      createButton.disabled = false;
    } catch (error) {
      if (currentRequest === requestNumber) {
        rows.innerHTML = `<tr><td colspan="${bulk ? 6 : 5}" class="empty">Couldn’t load links.</td></tr>`;
        feedback.textContent = error.message;
      }
    }
  }
  picker.addEventListener("change", loadLinks);

  try {
    await loadWorkspaceOptions(picker);
    await loadLinks();
  } catch (error) {
    picker.innerHTML = '<option value="">Couldn’t load workspaces</option>';
    rows.innerHTML = `<tr><td colspan="${bulk ? 6 : 5}" class="empty">Couldn’t load workspaces.</td></tr>`;
    feedback.textContent = error.message;
  }

}

function editLinkDialog(dialog, link, endpoint, onSave) {
  dialog.innerHTML = `
    <h2 id="link-dialog-title">Edit short link</h2>
    <p class="subtle field-note">${escapeHtml(link.short_url)}</p>
    <form id="edit-link">
      <label>Destination URL<input name="long_url" type="url" value="${escapeHtml(link.original_url)}" maxlength="2083" required></label>
      <p class="form-error" role="alert"></p>
      <div class="form-actions">
        <button id="cancel-link-edit" class="button secondary" type="button">Cancel</button>
        <button class="button primary" type="submit">Save link</button>
      </div>
    </form>`;
  const form = document.getElementById("edit-link");
  document.getElementById("cancel-link-edit").addEventListener("click", () => dialog.close());
  bindForm("edit-link", async fields => {
    const updated = await api(endpoint, { method: "PUT", body: { short_url: link.short_url, ...fields } });
    link.original_url = updated.original_url;
    if (dialog.contains(form)) dialog.close();
    onSave();
  });
  dialog.showModal();
}

function trashLinkDialog(dialog, link, onSave) {
  dialog.innerHTML = `
    <h2 id="link-dialog-title">Move link to Trash?</h2>
    <p class="subtle field-note">${escapeHtml(link.short_url)}</p>
    <p>The link will stop redirecting. You can restore it from Trash before permanent deletion.</p>
    <form id="trash-link-form">
      <p class="form-error" role="alert"></p>
      <div class="form-actions">
        <button id="cancel-trash-link" class="button secondary" type="button">Cancel</button>
        <button class="button danger" type="submit">Move to Trash</button>
      </div>
    </form>`;
  document.getElementById("cancel-trash-link").addEventListener("click", () => dialog.close());
  bindForm("trash-link-form", async () => {
    await api(`/links/${link.id}`, { method: "DELETE" });
    dialog.close();
    onSave();
  });
  dialog.showModal();
}

async function linksScreen(account) {
  const params = new URLSearchParams(location.search);
  if (params.has("link")) {
    await linkDetailScreen(account, Number(params.get("workspace")), Number(params.get("link")));
    return;
  }
  workspaceScreen(account, "Links", `
    <header class="page-head"><div>
      <p class="page-context">${escapeHtml(account.workspace_name)}</p>
      <h1>Links</h1>
    </div></header>
    <form id="create-link" class="card link-create">
      <label>Destination URL<input name="long_url" type="url" placeholder="https://example.com/team/docs" maxlength="2083" required></label>
      <div>
        <label for="short-link-alias">Short link</label>
        <span class="link-alias">
          <span aria-hidden="true">${escapeHtml(location.host)}/s/</span>
          <input id="short-link-alias" name="short_url" placeholder="team-docs" maxlength="10" pattern="[A-Za-z0-9_\\-]+" required>
        </span>
      </div>
      <label>Workspace<select name="workspace_id" class="workspace-select" required disabled><option>Loading workspaces…</option></select></label>
      <button class="button primary" type="submit" disabled>Create link</button>
      <p class="form-error" role="alert"></p>
    </form>
    <p class="subtle field-note" id="link-status" role="status"></p>
    ${linkTable(account.user)}`);
  await setupWorkspaceLinks(account.user, document.getElementById("create-link").elements.workspace_id);
}

async function linkDetailScreen(account, workspaceId, linkId) {
  const { user } = account;
  if (!Number.isInteger(workspaceId) || workspaceId <= 0 || !Number.isInteger(linkId) || linkId <= 0) {
    location.replace(linksPage(user));
    return;
  }
  const [workspaces, links] = await Promise.all([api("/workspaces"), api(`/workspaces/${workspaceId}/links`)]);
  const link = links.find(item => item.id === linkId);
  const workspace = workspaces.find(item => item.id === workspaceId);
  sessionStorage.setItem(workspaceKey, String(workspaceId));
  const back = linksPage(user, workspaceId);
  if (!link) {
    workspaceScreen(account, "Link details", `<a class="back-link" href="${escapeHtml(back)}">← Links</a><section class="card empty">Link is unavailable.</section>`);
    return;
  }
  const canManage = canManageLink(user, link);
  const shortUrl = `${location.origin}/s/${link.short_url}`;
  workspaceScreen(account, "Link details", `
    <a class="back-link" href="${escapeHtml(back)}">← Links</a>
    <header class="page-head detail-heading"><div><p class="page-context">${escapeHtml(workspace?.name || account.workspace_name)}</p><h1>${escapeHtml(link.short_url)}</h1>
      <p class="detail-url"><a href="/s/${encodeURIComponent(link.short_url)}" target="_blank" rel="noopener">${escapeHtml(location.host + "/s/" + link.short_url)}</a> <span class="subtle">→</span> <span id="link-destination">${escapeHtml(link.original_url)}</span></p><p class="subtle">Owner: ${escapeHtml(link.owner_name)}${link.created_by === user.id ? " (you)" : ""}</p></div>
      <div class="detail-actions"><button id="copy-link" class="button secondary small" type="button">Copy link</button><button id="detail-export" class="button secondary small" type="button">Export CSV</button><button id="detail-qr" class="button secondary small" type="button">QR code</button>
      ${user.role === "admin" ? '<button id="detail-share" class="button secondary small" type="button">Add viewer</button>' : ""}
      ${canManage ? '<button id="detail-edit" class="button primary small" type="button">Edit</button><button id="detail-trash" class="button danger-outline small" type="button">Trash</button>' : ""}</div></header>
    ${!canManage ? notice("You have view access to this link.") : ""}
    <p id="detail-feedback" class="field-note page-feedback" role="status"></p>
    <section class="status-grid detail-stats" aria-label="Link analytics">
      <div class="status-card"><span>Total clicks</span><strong>${link.clicks.toLocaleString()}</strong></div>
      <div class="status-card"><span>Top source · 30 days</span><strong class="source-value" id="detail-top-source">—</strong></div>
      <div class="status-card"><span>Clicks from top source · 30 days</span><strong id="detail-source-clicks">—</strong></div>
    </section>
    ${canManage ? '<section class="card home-card activity-card"><h2>Edit history</h2><div id="detail-history" aria-live="polite">Loading history…</div></section>' : ""}
    <dialog id="link-dialog" class="card action-dialog" aria-labelledby="link-dialog-title"></dialog>`);

  const feedback = document.getElementById("detail-feedback");
  const dialog = document.getElementById("link-dialog");
  let analytics;
  const loadAnalytics = async () => {
    try {
      analytics = await api(`/links/${link.id}/analytics`);
      document.getElementById("detail-top-source").textContent = analytics.top_source_clicks ? analytics.top_source : "No clicks yet";
      document.getElementById("detail-source-clicks").textContent = analytics.top_source_clicks.toLocaleString();
    } catch (error) { feedback.textContent = error.message; }
  };
  const loadHistory = async () => {
    const container = document.getElementById("detail-history");
    if (!container) return;
    try {
      const edits = await api(`/links/${link.id}/edit-history`);
      container.innerHTML = edits.length ? `<ul class="activity-list">${edits.map(edit => `<li>
        <time class="subtle">${escapeHtml(localDate(edit.edited_at))}</time><div><strong>${escapeHtml(edit.editor_name)}</strong> changed the destination<div class="activity-change"><span>${escapeHtml(edit.old_url)}</span><span aria-hidden="true">→</span><span>${escapeHtml(edit.new_url)}</span></div></div>
      </li>`).join("")}</ul>` : '<p class="subtle">No edits yet.</p>';
    } catch (error) { container.textContent = error.message; }
  };
  document.getElementById("copy-link").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(shortUrl); feedback.textContent = "Link copied."; }
    catch { feedback.textContent = "Select the short link to copy it."; }
  });
  document.getElementById("detail-export").addEventListener("click", () => downloadCsv(`${link.short_url}.csv`, ["Short link", "Destination URL", "Owner", "Total clicks", "Top source (30 days)", "Clicks from top source"], [[shortUrl, link.original_url, link.owner_name, link.clicks, analytics?.top_source_clicks ? analytics.top_source : "", analytics?.top_source_clicks ?? ""]]));
  document.getElementById("detail-qr").addEventListener("click", () => showLinkQr(dialog, link));
  document.getElementById("detail-share")?.addEventListener("click", () => showAddViewer(dialog, link));
  document.getElementById("detail-edit")?.addEventListener("click", () => editLinkDialog(dialog, link, "/links", () => {
    document.getElementById("link-destination").textContent = link.original_url;
    feedback.textContent = "Link updated.";
    loadHistory();
  }));
  document.getElementById("detail-trash")?.addEventListener("click", () => trashLinkDialog(dialog, link, () => location.assign(back)));
  await Promise.all([loadAnalytics(), loadHistory()]);
}

async function showAddViewer(dialog, link) {
  dialog.innerHTML = `
    <h2 id="link-dialog-title">Add viewer</h2>
    <p class="subtle field-note">${escapeHtml(link.short_url)}</p>
    <form id="share-link">
      <label>Find a viewer<input id="viewer-search" type="search" placeholder="Search name or email" disabled></label>
      <label for="link-viewer">Viewer</label>
      <select class="link-viewer-select" id="link-viewer" name="viewer_id" required disabled><option>Loading viewers…</option></select>
      <label>Access ends<input type="date" name="end_date" min="${dateAfter(0)}" value="${dateAfter(30)}" required></label>
      <div class="date-presets"><button class="button secondary small" type="button" data-share-days="7">In 7 days</button><button class="button secondary small" type="button" data-share-days="30">In 30 days</button></div>
      <p class="form-error" role="alert"></p>
      <p class="subtle field-note" id="viewer-share-status" role="status"></p>
      <div class="form-actions">
        <button id="cancel-share" class="button secondary" type="button">Close</button>
        <button class="button primary" type="submit" disabled>Add viewer</button>
      </div>
    </form>`;
  const select = dialog.querySelector("#link-viewer");
  const search = dialog.querySelector("#viewer-search");
  const status = dialog.querySelector("#viewer-share-status");
  const submit = dialog.querySelector('[type="submit"]');
  dialog.showModal();
  document.getElementById("cancel-share").addEventListener("click", () => dialog.close());
  const date = dialog.querySelector('[name="end_date"]');
  dialog.querySelectorAll("[data-share-days]").forEach(button => button.addEventListener("click", () => { date.value = dateAfter(Number(button.dataset.shareDays)); }));
  bindForm("share-link", async fields => {
    const end_date = new Date(`${fields.end_date}T23:59:59`).toISOString();
    await api("/admin/add_user/linkshare", { method: "POST", body: {
      link_id: link.id, viewer_id: Number(fields.viewer_id), end_date
    } });
    status.textContent = "Link shared. Notification and email queued.";
  });

  try {
    const users = await api("/admin/users");
    const viewers = users.filter(user => user.role === "viewer" && user.status === "active");
    function renderViewers() {
      const visible = viewers.filter(viewer => `${viewer.name} ${viewer.email}`.toLowerCase().includes(search.value.trim().toLowerCase()));
      select.innerHTML = visible.length ? '<option value="">Select a viewer</option>' + visible.map(viewer => `<option value="${viewer.id}">${escapeHtml(viewer.name)} (${escapeHtml(viewer.email)})</option>`).join("") : '<option value="">No matching active viewers</option>';
      select.disabled = !visible.length;
      submit.disabled = !visible.length;
    }
    search.disabled = !viewers.length;
    search.addEventListener("input", renderViewers);
    renderViewers();
  } catch (error) {
    select.innerHTML = "<option>Couldn’t load viewers</option>";
    status.textContent = error.message;
  }
}

async function showLinkQr(dialog, link) {
  dialog.innerHTML = `
    <h2 id="link-dialog-title">QR code</h2>
    <p class="subtle field-note">${escapeHtml(link.short_url)}</p>
    <div class="qr-preview" aria-live="polite">Loading QR code…</div>
    <div class="form-actions">
      <form method="dialog"><button class="button secondary" type="submit">Close</button></form>
    </div>`;
  const preview = dialog.querySelector(".qr-preview");
  dialog.showModal();

  try {
    const image = await api(`/images/${encodeURIComponent(link.short_url)}`, { image: true });
    if (!dialog.open || !dialog.contains(preview)) return;
    const imageUrl = URL.createObjectURL(image);
    dialog.addEventListener("close", () => URL.revokeObjectURL(imageUrl), { once: true });
    preview.innerHTML = `
      <img src="${imageUrl}" alt="QR code for ${escapeHtml(link.short_url)}">
      <a href="${imageUrl}" download="${escapeHtml(link.short_url)}.png">Download PNG</a>`;
  } catch (error) {
    preview.textContent = error.message;
  }
}

const userStatuses = {
  active: "Active",
  waiting: "Waiting for first sign-in",
  expired: "Temporary password expired",
  disabled: "Disabled",
};

function userStatus(user) {
  if (user.status !== "inactive") return user.status;
  return Date.parse(user.temporary_password_expires_at) <= Date.now() ? "expired" : "waiting";
}

function localDate(value) {
  return value ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Never";
}

function dateAfter(days) {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

async function usersScreen(account, message = "") {
  const users = await api("/admin/users");
  const counts = Object.fromEntries(Object.keys(userStatuses).map(status => [
    status, users.filter(user => userStatus(user) === status).length,
  ]));
  workspaceScreen(account, "Users", `
    <header class="page-head"><div>
      <p class="page-context">${escapeHtml(account.workspace_name)}</p>
      <h1>Users</h1>
      <p class="intro">Manage accounts for @${escapeHtml(account.domain)}. New users start with a temporary password.</p>
    </div><a class="button primary" href="/team/add-user">+ Add user</a></header>
    <div id="user-feedback" role="status">${message ? notice(message, "success") : ""}</div>
    <div class="status-grid">${Object.entries(userStatuses).map(([key, label]) =>
      `<div class="status-card ${key}"><span>${label}</span><strong>${counts[key]}</strong></div>`).join("")}</div>
    <section class="card table-card" aria-label="Workspace users">
      <div class="table-controls">
        <div id="role-filters" class="filters" aria-label="Filter by role">
          <button type="button" data-role="" aria-pressed="true">All <span>${users.length}</span></button>
          ${["coordinator", "member", "viewer"].map(role => `<button type="button" data-role="${role}" aria-pressed="false">${roleNames[role]}s <span>${users.filter(user => user.role === role).length}</span></button>`).join("")}
        </div>
        <input id="user-search" type="search" aria-label="Search users" placeholder="Search name or email">
      </div>
      <div class="table-scroll" tabindex="0" role="region" aria-label="Users table">
        <table>
          <thead><tr><th scope="col">User</th><th scope="col">Role</th><th scope="col">Status</th><th scope="col">Last sign-in</th><th scope="col" class="actions-head">Actions</th></tr></thead>
          <tbody id="users"></tbody>
        </table>
      </div>
    </section>
    <dialog id="user-dialog" class="card action-dialog" aria-labelledby="dialog-title"></dialog>`);

  const search = document.getElementById("user-search");
  const filters = document.getElementById("role-filters");
  const rows = document.getElementById("users");
  let roleFilter = "";

  function renderRows() {
    const query = search.value.trim().toLowerCase();
    const visible = users.filter(user => (!roleFilter || roleFilter === user.role)
      && `${user.name} ${user.email} ${user.id}`.toLowerCase().includes(query));
    rows.innerHTML = visible.length ? visible.map(user => {
      const status = userStatus(user);
      const isEmployee = user.role !== "admin";
      return `<tr>
        <td><strong>${escapeHtml(user.name)}</strong>${user.id === account.user.id ? ' <span class="subtle">(you)</span>' : ""}<small>${escapeHtml(user.email)} · ID ${user.id}</small></td>
        <td><span class="badge role-${user.role}">${roleNames[user.role]}</span></td>
        <td><span class="badge ${status}">${userStatuses[status]}</span>
          ${["waiting", "expired"].includes(status) ? `<small>${status === "expired" ? "Expired" : "Expires"} ${localDate(user.temporary_password_expires_at)}</small>` : ""}</td>
        <td>${localDate(user.last_sign_in_time)}</td>
        <td><div class="row-actions">
          ${isEmployee && status === "active" ? `<button class="button secondary small" type="button" data-action="reset" data-user="${user.id}">Send reset link</button>` : ""}
          ${isEmployee && status === "expired" ? `<button class="button secondary small" type="button" data-action="reissue" data-user="${user.id}">Issue new password</button>` : ""}
          ${isEmployee && status === "active" ? `<button class="button danger-outline small" type="button" data-action="disable" data-user="${user.id}">Disable</button>` : ""}
          ${isEmployee && status === "disabled" ? `<button class="button secondary small" type="button" data-action="enable" data-user="${user.id}">Enable</button>` : ""}
        </div></td>
      </tr>`;
    }).join("") : '<tr><td colspan="5" class="empty">No users match your search.</td></tr>';
  }

  filters.addEventListener("click", event => {
    const button = event.target.closest("[data-role]");
    if (!button) return;
    roleFilter = button.dataset.role;
    filters.querySelector('[aria-pressed="true"]').setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    renderRows();
  });
  search.addEventListener("input", renderRows);
  rows.addEventListener("click", event => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const user = users.find(user => user.id === Number(button.dataset.user));
    confirmUserAction(account, user, button.dataset.action);
  });
  renderRows();
}

function confirmUserAction(account, user, action) {
  const { title, detail, button, endpoint, method } = {
    disable: {
      title: `Disable ${user.name}?`, detail: "They’ll be signed out of Snip and can no longer sign in.",
      button: "Disable user", endpoint: "disable", method: "PATCH",
    },
    enable: {
      title: `Enable ${user.name}?`, detail: "They will be able to sign in again.",
      button: "Enable user", endpoint: "enable", method: "PATCH",
    },
    reset: {
      title: "Send a password reset link?", detail: "The email link expires after 15 minutes.",
      button: "Send reset link", endpoint: "password_reset", method: "POST",
    },
    reissue: {
      title: "Issue a new temporary password?", detail: "The new password will be valid for 48 hours.",
      button: "Issue new password", endpoint: "temporary_password", method: "POST",
    },
  }[action];
  const dialog = document.getElementById("user-dialog");
  dialog.innerHTML = `
    <h2 id="dialog-title">${escapeHtml(title)}</h2>
    <p class="subtle field-note">${escapeHtml(user.email)} · ${roleNames[user.role]}</p>
    <p>${detail}</p>
    <form id="user-action">
      <p class="form-error" role="alert"></p>
      <div class="form-actions">
        <button id="cancel-action" class="button secondary" type="button" autofocus>Cancel</button>
        <button class="button ${action === "disable" ? "danger" : "primary"}" type="submit">${button}</button>
      </div>
    </form>`;
  document.getElementById("cancel-action").addEventListener("click", () => dialog.close());
  bindForm("user-action", async () => {
    const result = await api(`/admin/users/${user.id}/${endpoint}`, { method });
    dialog.close();
    if (action === "reissue") {
      temporaryPasswordScreen(account, result, true);
    } else if (action === "disable" || action === "enable") {
      await usersScreen(account, `${user.name} was ${action === "disable" ? "disabled" : "enabled"}.`);
    } else {
      document.getElementById("user-feedback").innerHTML = notice("Password reset email queued.", "success");
    }
  });
  dialog.showModal();
}

function addUserScreen(account) {
  const admin = account.user.role === "admin";
  const back = admin ? "/admin" : "/people";
  const roles = admin ? ["coordinator", "member", "viewer"] : ["member", "viewer"];
  workspaceScreen(account, "Add user", `
    <a class="back-link" href="${back}">← ${admin ? "Users" : "People"}</a>
    <header class="page-head"><div><h1>Add user</h1><p class="intro">Create an account for someone in your workspace.</p></div></header>
    <div class="add-layout">
      <section class="card add-card">
        <form id="add-user">
          <h2>Employee details</h2>
          <div class="fields-row">
            <label>Full name<input name="name" autocomplete="off" maxlength="150" required></label>
            <label>Work email<input name="email" type="email" placeholder="name@${escapeHtml(account.domain)}" autocomplete="off" required></label>
          </div>
          <p class="subtle field-note">Use an @${escapeHtml(account.domain)} address.</p>
          <fieldset>
            <legend>Role</legend>
            <div class="role-options">${roles.map(role => `
              <label class="role-option"><input type="radio" name="role" value="${role}" required><span>${roleNames[role]}</span></label>`).join("")}
            </div>
          </fieldset>
          <p class="form-error" role="alert"></p>
          <div class="form-actions"><a class="button secondary" href="${back}">Cancel</a><button class="button primary" type="submit">Create user</button></div>
        </form>
      </section>
      <aside class="card next-card">
        <h2>Temporary password</h2>
        <p>Snip generates a password valid for 48 hours. Share it directly with the employee so they can set their own on first sign-in.</p>
      </aside>
    </div>`);

  bindForm("add-user", async fields => {
    const result = await api(admin ? "/admin/add_user" : "/coordinator/add_user", { method: "POST", body: fields });
    temporaryPasswordScreen(account, result);
  });
}

function temporaryPasswordScreen(account, { user, temporary_password }, reissued = false) {
  const title = reissued ? "New temporary password" : `${user.name} was added`;
  const back = account.user.role === "admin" ? "/admin" : "/people";
  workspaceScreen(account, title, `
    <section class="card receipt">
      <span class="status-mark active" aria-hidden="true">✓</span>
      <h1>${escapeHtml(title)}</h1>
      <p class="intro">${escapeHtml(user.email)} · ${roleNames[user.role]} · Employee ID ${user.id}</p>
      <h2>Temporary password</h2>
      <div class="code"><code id="temporary-password"></code><button id="copy-password" class="button primary small" type="button">Copy</button></div>
      <p id="copy-status" class="subtle field-note" role="status"></p>
      ${notice(`Shown once. Expires ${localDate(user.temporary_password_expires_at)}.`, "waiting")}
      <p class="subtle">Share the password and the <a href="/sign-in">employee sign-in link</a> directly with the employee.</p>
      <div class="form-actions">
        ${!reissued && account.user.role === "coordinator" ? `<a class="button secondary" href="/people?employee=${user.id}">Add to workspace</a>` : ""}
        ${reissued ? "" : '<a class="button secondary" href="/team/add-user">Add another</a>'}
        <a class="button primary" href="${back}">Done</a>
      </div>
    </section>`);
  document.getElementById("temporary-password").textContent = temporary_password;
  document.getElementById("copy-password").addEventListener("click", async () => {
    const status = document.getElementById("copy-status");
    try {
      await navigator.clipboard.writeText(temporary_password);
      status.textContent = "Password copied.";
    } catch {
      status.textContent = "Select the password to copy it.";
    }
  });
}

async function reportsScreen(account) {
  const workspaces = await api("/reports/workspaces");
  const workspaceNames = new Map(workspaces.map(workspace => [workspace.id, workspace.name]));
  workspaceScreen(account, "Reports", `
    <header class="page-head"><div><h1>Reports</h1><p class="intro">Generate click analytics for a workspace.</p></div></header>
    <form id="create-report" class="card add-card report-form">
      <h2>New report</h2>
      <label>Workspace<select name="workspace_id" class="workspace-select" required>
        <option value="">Select a workspace</option>
        ${workspaces.map(workspace => `<option value="${workspace.id}">${escapeHtml(workspace.name)}</option>`).join("")}
      </select></label>
      <div class="fields-row">
        <label>Start date<input name="start_date" type="date" value="${dateAfter(-29)}" required></label>
        <label>End date<input name="end_date" type="date" value="${dateAfter(0)}" required></label>
      </div>
      <label>Format<select name="format" class="workspace-select"><option value="pdf">PDF</option><option value="csv">CSV</option></select></label>
      <button type="submit" class="button primary" ${workspaces.length ? "" : "disabled"}>Generate report</button>
      <p class="subtle field-note">Reports run in the background. Ready reports remain available for seven days.</p>
      <p class="form-error" role="alert"></p>
    </form>
    <p class="subtle field-note" id="report-feedback" role="status"></p>
    <h2 class="section-title">Recent reports</h2>
    <div class="card table-scroll">
      <table><thead><tr><th>Workspace</th><th>Date range</th><th>Format</th><th>Status</th><th>Requested</th><th>Expires</th><th>Actions</th></tr></thead>
        <tbody id="report-rows"></tbody>
      </table>
    </div>`);

  const rows = document.getElementById("report-rows");
  const feedback = document.getElementById("report-feedback");
  let reports = [];
  let refreshTimer;
  let renderedReports;
  if (workspaces.length) document.querySelector('#create-report [name="workspace_id"]').value = workspaceSelection(workspaces);
  async function refreshReports() {
    clearTimeout(refreshTimer);
    reports = await api("/reports");
    const signature = JSON.stringify(reports.map(report => [report, Boolean(report.expires_at && Date.parse(report.expires_at) <= Date.now())]));
    if (signature !== renderedReports) {
      renderedReports = signature;
      rows.innerHTML = reports.length ? reports.map(report => {
      const expired = report.expires_at && Date.parse(report.expires_at) <= Date.now();
      const status = expired ? "expired" : report.status;
      return `<tr><td>${escapeHtml(workspaceNames.get(report.workspace_id) || `Workspace ${report.workspace_id}`)}</td>
        <td><span class="date-range-part">${escapeHtml(report.start_date)}</span> – <span class="date-range-part">${escapeHtml(report.end_date)}</span></td><td>${escapeHtml(report.format.toUpperCase())}</td>
        <td><span class="badge ${status === "ready" ? "active" : status === "failed" || status === "expired" ? "expired" : "waiting"}">${escapeHtml(status)}</span></td>
        <td>${escapeHtml(localDate(report.created_at))}</td>
        <td>${report.expires_at ? escapeHtml(localDate(report.expires_at)) : "—"}</td>
        <td>${status === "ready" ? `<button class="button secondary small" data-report="${report.id}" data-action="download">Download</button>` : status === "failed" ? `<button class="button secondary small" data-report="${report.id}" data-action="retry">Try again</button>` : "—"}</td></tr>`;
      }).join("") : '<tr><td colspan="7" class="empty">No reports yet.</td></tr>';
    }
    if (reports.some(report => ["queued", "running"].includes(report.status))) {
      refreshTimer = setTimeout(() => refreshReports().catch(error => { feedback.textContent = error.message; }), 2000);
    }
  }

  bindForm("create-report", async fields => {
    if (fields.end_date < fields.start_date) throw new Error("End date must be on or after start date.");
    await api("/reports", { method: "POST", body: { ...fields, workspace_id: Number(fields.workspace_id) } });
    feedback.textContent = "Report queued.";
    await refreshReports();
  });

  rows.addEventListener("click", async event => {
    const button = event.target.closest("[data-report]");
    if (!button) return;
    const report = reports.find(item => item.id === Number(button.dataset.report));
    button.disabled = true;
    try {
      if (button.dataset.action === "retry") {
        const { workspace_id, start_date, end_date, format } = report;
        await api("/reports", { method: "POST", body: { workspace_id, start_date, end_date, format } });
        feedback.textContent = "Report queued.";
        await refreshReports();
      } else {
        const blob = await api(`/reports/${report.id}/download`, { download: true });
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = `report-${report.id}.${report.format}`;
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  await refreshReports();
}

async function notificationsScreen(account) {
  workspaceScreen(account, "Notifications", `
    <header class="page-head"><div><h1>Notifications</h1><p class="intro" id="notification-count">Loading notifications…</p></div>
      <button class="button secondary" id="read-all" type="button" disabled>Mark all as read</button>
    </header>
    <p class="form-error" id="notification-error" role="alert"></p>
    <div class="card home-card" id="notification-feed" aria-live="polite"></div>`);

  const feed = document.getElementById("notification-feed");
  const count = document.getElementById("notification-count");
  const button = document.getElementById("read-all");
  const errorBox = document.getElementById("notification-error");

  async function refresh() {
    const data = await api("/notifications");
    count.textContent = `${data.unread_count} unread`;
    updateUnread(data.unread_count);
    button.disabled = !data.unread_count;
    feed.innerHTML = data.notifications.length ? `<ul class="notification-list">${data.notifications.map(item => `
      <li class="${item.read_at ? "" : "notification-unread"}"><div class="notification-heading"><strong>${escapeHtml(item.title)}</strong> ${item.read_at ? "" : '<span class="badge active">New</span>'}</div>
        <span class="subtle">${escapeHtml(localDate(item.created_at))}</span>
        <p>${escapeHtml(item.body)}</p>
        ${item.link?.startsWith("/") && !item.link.startsWith("//") ? `<a href="${escapeHtml(item.link)}">View details</a>` : ""}</li>`).join("")}</ul>` : '<p class="subtle">No notifications yet.</p>';
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    errorBox.textContent = "";
    try {
      await api("/notifications/read-all", { method: "POST" });
      await refresh();
    } catch (error) {
      errorBox.textContent = error.message;
      button.disabled = false;
    }
  });
  await refresh();
}

async function emailsScreen(account) {
  workspaceScreen(account, "Email log", `
    <header class="page-head"><div><h1>Email log</h1><p class="intro">Track email delivery and retry failed messages.</p></div>
      <button class="button primary" id="retry-all-emails" type="button" disabled>Retry all failed</button>
    </header>
    <p id="email-feedback" class="subtle field-note" role="status"></p>
    <section class="status-grid detail-stats" id="email-stats" aria-label="Email delivery summary"></section>
    <section class="card"><div class="table-controls"><div id="email-filters" class="filters">${["all", "sent", "retrying", "failed"].map(status => `<button data-email-filter="${status}" aria-pressed="${status === "all"}" type="button">${status[0].toUpperCase() + status.slice(1)}</button>`).join("")}</div><input id="email-search" type="search" placeholder="Search recipient or template" aria-label="Search emails"></div><div class="table-scroll"><table>
      <thead><tr><th>Recipient</th><th>Template</th><th>Status</th><th>Attempt</th><th>Last SMTP response</th><th>Next retry</th><th>Action</th></tr></thead>
      <tbody id="email-rows"></tbody>
    </table></div></section>`);

  const rows = document.getElementById("email-rows");
  const feedback = document.getElementById("email-feedback");
  const retryAll = document.getElementById("retry-all-emails");
  const search = document.getElementById("email-search");
  const filters = document.getElementById("email-filters");
  let emails = [];
  let filter = "all";
  let refreshTimer;
  let renderedEmails;

  function render() {
    const matching = emails.filter(email => (filter === "all" || email.status === filter) && `${email.recipient} ${email.template}`.toLowerCase().includes(search.value.trim().toLowerCase()));
    rows.innerHTML = matching.length ? matching.map(email => `<tr>
      <td>${escapeHtml(email.recipient)}</td><td>${escapeHtml(email.template)}</td>
      <td><span class="badge ${email.status === "sent" ? "active" : email.status === "failed" ? "expired" : "waiting"}">${escapeHtml(email.status)}</span></td>
      <td>${email.attempt}/4</td><td class="link-destination">${escapeHtml(email.last_response || "—")}</td>
      <td>${email.next_try_at ? escapeHtml(localDate(email.next_try_at)) : "—"}</td>
      <td>${email.can_retry ? `<button class="button secondary small" data-retry-email="${email.id}">Retry now</button>` : "—"}</td>
    </tr>`).join("") : '<tr><td colspan="7" class="empty">No matching email deliveries.</td></tr>';
  }

  async function refresh() {
    clearTimeout(refreshTimer);
    emails = await api("/admin/emails");
    retryAll.disabled = !emails.some(email => email.can_retry);
    const sentLastDay = emails.filter(email => email.status === "sent" && Date.parse(email.sent_at) >= Date.now() - 86400000).length;
    const signature = JSON.stringify([emails, sentLastDay]);
    if (signature !== renderedEmails) {
      renderedEmails = signature;
      document.getElementById("email-stats").innerHTML = `<div class="status-card"><span>Sent · 24 hours</span><strong>${sentLastDay}</strong></div><div class="status-card waiting"><span>Retrying</span><strong>${emails.filter(email => email.status === "retrying").length}</strong></div><div class="status-card expired"><span>Failed</span><strong>${emails.filter(email => email.status === "failed").length}</strong></div>`;
      render();
    }
    if (emails.some(email => email.status === "retrying")) {
      refreshTimer = setTimeout(() => refresh().catch(error => { feedback.textContent = error.message; }), 2000);
    }
  }

  search.addEventListener("input", render);
  filters.addEventListener("click", event => {
    const button = event.target.closest("[data-email-filter]");
    if (!button) return;
    filter = button.dataset.emailFilter;
    filters.querySelector('[aria-pressed="true"]').setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    render();
  });

  rows.addEventListener("click", async event => {
    const button = event.target.closest("[data-retry-email]");
    if (!button) return;
    button.disabled = true;
    try {
      await api(`/admin/emails/${button.dataset.retryEmail}/retry`, { method: "POST" });
      feedback.textContent = "Email queued for retry.";
      await refresh();
    } catch (error) {
      feedback.textContent = error.message;
      button.disabled = false;
    }
  });

  retryAll.addEventListener("click", async () => {
    retryAll.disabled = true;
    try {
      const result = await api("/admin/emails/retry-failed", { method: "POST" });
      feedback.textContent = `${result.queued} email(s) queued for retry.`;
      await refresh();
    } catch (error) {
      feedback.textContent = error.message;
      retryAll.disabled = false;
    }
  });

  await refresh();
}

async function trashScreen(account) {
  workspaceScreen(account, "Trash", `
    <header class="page-head"><div><h1>Trash</h1><p class="intro">Trashed links can be restored before their scheduled deletion.</p></div></header>
    <p id="trash-feedback" class="subtle field-note" role="status"></p>
    <section class="card"><div class="table-controls"><div class="table-tools"><select id="trash-workspace" class="workspace-select" aria-label="Filter by workspace"><option value="">All workspaces</option></select><input id="trash-search" type="search" placeholder="Search trashed links" aria-label="Search trashed links"></div></div><div class="table-scroll"><table>
      <thead><tr><th>Short link</th><th>Destination URL</th><th>Workspace</th><th>Owner</th><th>Trashed on</th><th>Action</th></tr></thead>
      <tbody id="trash-rows"></tbody>
    </table></div></section>`);
  const rows = document.getElementById("trash-rows");
  const feedback = document.getElementById("trash-feedback");
  const picker = document.getElementById("trash-workspace");
  const search = document.getElementById("trash-search");
  const workspaces = await api("/workspaces");
  const workspaceNames = new Map(workspaces.map(workspace => [workspace.id, workspace.name]));
  workspaces.forEach(workspace => picker.add(new Option(workspace.name, workspace.id)));
  const requested = new URLSearchParams(location.search).get("workspace");
  if (workspaces.some(workspace => String(workspace.id) === requested)) picker.value = requested;
  let links = [];

  function render() {
    const matching = links.filter(link => (!picker.value || link.workspace_id === Number(picker.value)) && `${link.short_url} ${link.original_url} ${link.owner_name}`.toLowerCase().includes(search.value.trim().toLowerCase()));
    rows.innerHTML = matching.length ? matching.map(link => `<tr>
      <td>${escapeHtml(location.host + "/s/" + link.short_url)}</td>
      <td class="link-destination">${escapeHtml(link.original_url)}</td>
      <td>${escapeHtml(workspaceNames.get(link.workspace_id) || `Workspace ${link.workspace_id}`)}</td>
      <td>${escapeHtml(link.owner_name)}</td><td>${escapeHtml(localDate(link.trashed_at))}</td>
      <td><button class="button secondary small" data-restore-link="${link.id}">Restore</button></td>
    </tr>`).join("") : `<tr><td colspan="6" class="empty">${links.length ? "No matching trashed links." : "Trash is empty."}</td></tr>`;
  }
  async function refresh() {
    links = await api("/links/trash");
    render();
  }
  picker.addEventListener("change", render);
  search.addEventListener("input", render);

  rows.addEventListener("click", async event => {
    const button = event.target.closest("[data-restore-link]");
    if (!button) return;
    button.disabled = true;
    try {
      await api(`/links/${button.dataset.restoreLink}/restore`, { method: "POST" });
      feedback.textContent = "Link restored.";
      await refresh();
    } catch (error) {
      feedback.textContent = error.message;
      button.disabled = false;
    }
  });
  await refresh();
}

async function protectedScreen(path) {
  const adminPage = ["/admin", "/admin/links", "/admin/workspaces", "/admin/email-log"].includes(path);
  try {
    const account = await api("/me");
    const role = account.user.role;
    const landing = role === "admin" ? "/admin" : role === "viewer" ? "/shared-links/dashboard" : "/workspaces/dashboard";
    if (path === "/notifications/dashboard") {
      await notificationsScreen(account);
    } else if (path === "/reports/dashboard") {
      await reportsScreen(account);
    } else if (path === "/trash" && account.user.role !== "viewer") {
      await trashScreen(account);
    } else if (adminPage) {
      if (role !== "admin") return location.replace(landing);
      if (path === "/admin/links") await linksScreen(account);
      else if (path === "/admin/workspaces") await workspacesScreen(account);
      else if (path === "/admin/email-log") await emailsScreen(account);
      else await usersScreen(account);
    } else if (path === "/team/add-user" && ["admin", "coordinator"].includes(account.user.role)) {
      addUserScreen(account);
    } else if (path === "/workspaces/dashboard" && role !== "viewer") {
      await workspacesScreen(account);
    } else if (path === "/links/dashboard" && role !== "viewer") {
      await linksScreen(account);
    } else if (path === "/people" && role === "coordinator") {
      await peopleScreen(account);
    } else if (path === "/shared-links/dashboard" && role === "viewer") {
      await sharedLinksScreen(account);
    } else if (path === "/account") {
      accountScreen(account);
    } else {
      location.replace(landing);
    }
  } catch (error) {
    if (error.status === 401) {
      sessionStorage.removeItem(accessKey);
      location.replace(adminPage ? "/admin/sign-in" : "/sign-in");
      return;
    }
    authScreen("Couldn’t load workspace", `<h1>Couldn’t load workspace</h1><p class="intro">${escapeHtml(error.message)}</p><a class="button secondary full" href="${escapeHtml(path + location.search)}">Try again</a>`);
  }
}

const path = location.pathname;
if (path === "/admin/sign-in") loginScreen(true);
else if (path === "/setup") setupScreen();
else if (path === "/set-password" || path === "/reset-password") passwordScreen(path === "/reset-password");
else if (path === "/auth/callback") googleCallbackScreen();
else if (["/admin", "/admin/links", "/admin/workspaces", "/admin/email-log", "/home", "/account", "/workspaces/dashboard", "/links/dashboard", "/people", "/shared-links/dashboard", "/team/add-user", "/reports/dashboard", "/notifications/dashboard", "/trash"].includes(path)) protectedScreen(path);
else loginScreen();
