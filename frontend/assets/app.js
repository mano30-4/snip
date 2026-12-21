const app = document.querySelector("#app");
const accessKey = "snip_access";
const setupKey = "snip_password_setup";
const roleNames = { admin: "Admin", coordinator: "Coordinator", member: "Member", viewer: "Viewer" };

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

async function api(path, { method = "GET", body, token = sessionStorage.getItem(accessKey), image = false } = {}) {
  const headers = { Accept: image ? "image/png" : "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body && !(body instanceof URLSearchParams)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }

  const response = await fetch(path, { method, headers, body });
  if (response.status === 204) return;
  if (image && response.ok) return response.blob();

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
    location.replace("/home");
  } catch (error) {
    authScreen("Google sign-in failed", `
      <h1>Google sign-in couldn’t finish</h1>
      <p class="intro">${escapeHtml(error.message)}</p>
      ${linking ? "" : '<p class="subtle">If this is your first time using Google, sign in with your work account and link Google from Home.</p>'}
      <a class="button primary full" href="${linking ? "/home" : "/sign-in"}">${linking ? "Back to Home" : "Back to sign in"}</a>`);
  }
}

function workspaceScreen(account, title, content) {
  const { user, workspace_name } = account;
  const admin = user.role === "admin";
  const home = admin ? "/admin" : "/home";
  document.title = `${title} · Snip`;
  app.innerHTML = `
    <div class="workspace ${admin ? "admin-workspace" : ""}">
      <aside class="sidebar">
        <header>${brand(home)}${admin ? '<span class="brand-label">Admin console</span>' : ""}</header>
        <div class="workspace-name"><span class="workspace-avatar" aria-hidden="true">${escapeHtml(workspace_name.slice(0, 1).toUpperCase())}</span><strong>${escapeHtml(workspace_name)}</strong></div>
        <nav aria-label="Workspace">
          <a href="${home}" ${title === (admin ? "Users" : "Home") ? 'aria-current="page"' : ""}>${admin ? "Users" : "Home"}</a>
          ${admin ? `<a href="/admin/links" ${title === "Links" ? 'aria-current="page"' : ""}>Links</a>` : ""}
          ${admin ? `<a href="/admin/workspaces" ${title === "Workspaces" ? 'aria-current="page"' : ""}>Workspaces</a>` : ""}
          ${["coordinator", "member"].includes(user.role) ? '<a href="/home#workspace-browser">Workspaces</a>' : ""}
          ${user.role === "coordinator" ? `<a href="/team/add-user" ${title === "Add user" ? 'aria-current="page"' : ""}>Add user</a>` : ""}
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
    location.replace(admin ? "/admin/sign-in" : "/sign-in");
  });
}

function homeScreen(account) {
  const { user, workspace_name, google_linked } = account;
  const canBrowseWorkspaces = ["coordinator", "member"].includes(user.role);
  workspaceScreen(account, "Home", `
    <header class="page-head"><div>
      <p class="page-context">${escapeHtml(workspace_name)}</p>
      <h1>Welcome, ${escapeHtml(user.name.split(" ")[0])}</h1>
      <p class="intro">You’re signed in as a ${roleNames[user.role].toLowerCase()}.</p>
    </div>${user.role === "coordinator" ? '<a class="button primary" href="/team/add-user">+ Add user</a>' : ""}</header>
    ${canBrowseWorkspaces ? workspaceBrowser(account) : ""}
    <div class="home-grid">
      <section class="card home-card">
        <h2>Your account</h2>
        <dl><div><dt>Work email</dt><dd>${escapeHtml(user.email)}</dd></div><div><dt>Role</dt><dd>${roleNames[user.role]}</dd></div></dl>
      </section>
      <section class="card home-card">
        <h2>Google sign-in</h2>
        ${google_linked
          ? '<p><span class="badge active">Connected</span></p><p class="subtle">You can sign in to Snip with your linked Google account.</p>'
          : '<p class="subtle">Link the Google account that uses your work email.</p><button class="button google" id="google" type="button"><img src="/assets/google-g.png" alt="">Link Google account</button><p id="google-error" class="form-error" role="alert"></p>'}
      </section>
    </div>`);
  if (!google_linked) bindGoogle("/auth/google/link", "POST");
  if (canBrowseWorkspaces) setupWorkspaceLinks(user, document.getElementById("browse-workspace"));
}

function workspaceBrowser(account) {
  const admin = account.user.role === "admin";
  const coordinator = account.user.role === "coordinator";
  const canCreate = admin || coordinator;
  return `
    <section id="workspace-browser" class="workspace-browser" aria-labelledby="workspace-browser-title">
      <header class="page-head">
        ${admin ? `<div><p class="page-context">${escapeHtml(account.workspace_name)}</p><h1 id="workspace-browser-title">Workspaces</h1></div>`
          : '<h2 id="workspace-browser-title">Workspaces</h2>'}
        ${canCreate ? '<button id="create-workspace-button" class="button primary" type="button" disabled>Create workspace</button>' : ""}
      </header>
      <div class="workspace-selection">
        <div class="workspace-picker">
          <label for="browse-workspace">Workspace</label>
          <select id="browse-workspace" class="workspace-select" disabled><option value="">Loading workspaces…</option></select>
        </div>
        ${coordinator ? '<button id="add-workspace-member-button" class="button secondary" type="button" hidden>Add member</button>' : ""}
      </div>
      <p id="link-status" class="subtle field-note" role="status"></p>
      ${linkTable()}
      ${canCreate ? `
        <dialog id="create-workspace-dialog" class="card action-dialog" aria-labelledby="create-workspace-title">
          <h2 id="create-workspace-title">Create workspace</h2>
          <form id="create-workspace-form">
            <label>Workspace name<input name="name" maxlength="150" required autofocus></label>
            <p class="form-error" role="alert"></p>
            <div class="form-actions">
              <button id="cancel-workspace-create" class="button secondary" type="button">Cancel</button>
              <button class="button primary" type="submit">Create workspace</button>
            </div>
          </form>
        </dialog>` : ""}
      ${coordinator ? `
        <dialog id="add-workspace-member-dialog" class="card action-dialog" aria-labelledby="add-workspace-member-title">
          <h2 id="add-workspace-member-title">Add member</h2>
          <p id="add-member-workspace-name" class="subtle field-note"></p>
          <form id="add-workspace-member-form">
            <label>User ID<input name="user_id" type="number" min="1" step="1" required autofocus></label>
            <p class="form-error" role="alert"></p>
            <div class="form-actions">
              <button id="cancel-workspace-member" class="button secondary" type="button">Cancel</button>
              <button class="button primary" type="submit">Add member</button>
            </div>
          </form>
        </dialog>` : ""}
    </section>`;
}

async function adminWorkspacesScreen(account) {
  workspaceScreen(account, "Workspaces", workspaceBrowser(account));
  await setupWorkspaceLinks(account.user, document.getElementById("browse-workspace"));
}

function bindWorkspaceCreation(button, picker) {
  const dialog = document.getElementById("create-workspace-dialog");
  const form = document.getElementById("create-workspace-form");
  button.addEventListener("click", () => {
    form.reset();
    form.querySelector(".form-error").textContent = "";
    dialog.showModal();
  });
  document.getElementById("cancel-workspace-create").addEventListener("click", () => dialog.close());
  bindForm("create-workspace-form", async fields => {
    const workspace = await api("/create/createworkspace", { method: "POST", body: fields });
    if (picker.disabled) picker.replaceChildren(new Option("Select a workspace", ""));
    picker.add(new Option(workspace.name, String(workspace.id)));
    picker.disabled = false;
    picker.value = String(workspace.id);
    dialog.close();
    picker.dispatchEvent(new Event("change"));
    document.getElementById("link-status").textContent = "Workspace created.";
  });
  button.disabled = false;
}

function bindWorkspaceMembership(button, picker) {
  const dialog = document.getElementById("add-workspace-member-dialog");
  const form = document.getElementById("add-workspace-member-form");
  let workspaceId;

  button.addEventListener("click", () => {
    workspaceId = Number(picker.value);
    document.getElementById("add-member-workspace-name").textContent = picker.selectedOptions[0].textContent;
    form.reset();
    form.querySelector(".form-error").textContent = "";
    dialog.showModal();
  });
  document.getElementById("cancel-workspace-member").addEventListener("click", () => dialog.close());
  bindForm("add-workspace-member-form", async fields => {
    await api("/workspace/add_member", {
      method: "POST",
      body: { workspace_id: workspaceId, user_id: Number(fields.user_id) },
    });
    dialog.close();
    document.getElementById("link-status").textContent = "Member added.";
  });
}

function linkTable() {
  return `
    <div class="card table-scroll" tabindex="0" role="region" aria-label="Workspace links">
      <table class="links-table">
        <thead><tr><th scope="col">Short link</th><th scope="col">Destination URL</th><th scope="col">Owner</th><th scope="col">Clicks</th><th scope="col" class="actions-head">Actions</th></tr></thead>
        <tbody id="link-rows"><tr><td colspan="5" class="empty">Choose a workspace to see its links.</td></tr></tbody>
      </table>
    </div>
    <dialog id="link-dialog" class="card action-dialog" aria-labelledby="link-dialog-title"></dialog>`;
}

function renderLinkRows(rows, links, user) {
  rows.innerHTML = links.length ? links.map(link => `<tr>
      <td><a href="/s/${encodeURIComponent(link.short_url)}" target="_blank" rel="noopener">${escapeHtml(location.host + "/s/" + link.short_url)}</a></td>
      <td class="link-destination">${escapeHtml(link.original_url)}</td>
      <td>${escapeHtml(link.owner_name)}</td>
      <td>${link.clicks.toLocaleString()}</td>
      <td><div class="row-actions">
        ${user.role !== "member" || link.created_by === user.id ? `<button class="button secondary small" type="button" data-link-action="edit" data-link-id="${link.id}">Edit</button>` : ""}
        <button class="button secondary small" type="button" data-link-action="qr" data-link-id="${link.id}">QR code</button>
        ${user.role === "admin" ? `<button class="button secondary small" type="button" data-link-action="viewer" data-link-id="${link.id}">Add viewer</button>` : ""}
      </div></td>
    </tr>`).join("") : '<tr><td colspan="5" class="empty">No links yet.</td></tr>';
}

async function loadWorkspaceOptions(select) {
  const workspaces = await api("/workspaces");
  select.innerHTML = workspaces.length
    ? '<option value="">Select a workspace</option>' + workspaces.map(workspace =>
        `<option value="${workspace.id}">${escapeHtml(workspace.name)}</option>`
      ).join("")
    : '<option value="">No workspaces yet</option>';
  select.disabled = workspaces.length === 0;
}

async function setupWorkspaceLinks(user, picker) {
  const rows = document.getElementById("link-rows");
  const feedback = document.getElementById("link-status");
  const dialog = document.getElementById("link-dialog");
  const form = document.getElementById("create-link");
  const createButton = form?.querySelector('[type="submit"]');
  const memberButton = document.getElementById("add-workspace-member-button");
  let links = [];
  let requestNumber = 0;

  function renderRows() {
    renderLinkRows(rows, links, user);
  }

  if (form) {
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
        renderRows();
        feedback.textContent = "Link created.";
      } finally {
        picker.disabled = false;
      }
    });
  }

  rows.addEventListener("click", event => {
    const button = event.target.closest("[data-link-action]");
    if (!button) return;
    const link = links.find(item => item.id === Number(button.dataset.linkId));
    if (button.dataset.linkAction === "qr") {
      showLinkQr(dialog, link);
      return;
    }
    if (button.dataset.linkAction === "viewer") {
      showAddViewer(dialog, link);
      return;
    }

    editLinkDialog(dialog, link, "/links", () => {
      if (!links.includes(link)) return;
      renderRows();
      feedback.textContent = "Link updated.";
    });
  });

  picker.addEventListener("change", async () => {
    const workspaceId = picker.value;
    if (memberButton) memberButton.hidden = !workspaceId;
    const currentRequest = ++requestNumber;
    feedback.textContent = "";
    links = [];
    if (createButton) createButton.disabled = true;
    rows.innerHTML = `<tr><td colspan="5" class="empty">${workspaceId ? "Loading links…" : "Choose a workspace to see its links."}</td></tr>`;
    if (!workspaceId) return;

    try {
      const result = await api(`/workspaces/${encodeURIComponent(workspaceId)}/links`);
      if (currentRequest !== requestNumber) return;
      links = result;
      renderRows();
      if (createButton) createButton.disabled = false;
    } catch (error) {
      if (currentRequest === requestNumber) {
        rows.innerHTML = '<tr><td colspan="5" class="empty">Couldn’t load links.</td></tr>';
        feedback.textContent = error.message;
      }
    }
  });

  try {
    await loadWorkspaceOptions(picker);
    if (picker.disabled) rows.innerHTML = '<tr><td colspan="5" class="empty">No workspaces yet.</td></tr>';
  } catch (error) {
    picker.innerHTML = '<option value="">Couldn’t load workspaces</option>';
    rows.innerHTML = '<tr><td colspan="5" class="empty">Couldn’t load workspaces.</td></tr>';
    feedback.textContent = error.message;
  }

  const workspaceButton = document.getElementById("create-workspace-button");
  if (workspaceButton) bindWorkspaceCreation(workspaceButton, picker);
  if (memberButton) bindWorkspaceMembership(memberButton, picker);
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

async function adminLinksScreen(account) {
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
          <input id="short-link-alias" name="short_url" placeholder="team-docs" maxlength="255" required>
        </span>
      </div>
      <label>Workspace<select name="workspace_id" class="workspace-select" required disabled><option>Loading workspaces…</option></select></label>
      <button class="button primary" type="submit" disabled>Create link</button>
      <p class="form-error" role="alert"></p>
    </form>
    <p class="subtle field-note" id="link-status" role="status"></p>
    ${linkTable()}`);
  await setupWorkspaceLinks(account.user, document.getElementById("create-link").elements.workspace_id);
}

async function showAddViewer(dialog, link) {
  dialog.innerHTML = `
    <h2 id="link-dialog-title">Add viewer</h2>
    <p class="subtle field-note">${escapeHtml(link.short_url)}</p>
    <label for="link-viewer">Viewer</label>
    <select class="link-viewer-select" id="link-viewer" disabled><option>Loading viewers…</option></select>
    <p class="subtle field-note" id="viewer-share-status" role="status">Viewer sharing is coming soon.</p>
    <form method="dialog" class="form-actions">
      <button class="button secondary" type="submit">Close</button>
      <button class="button primary" type="button" disabled>Add viewer</button>
    </form>`;
  const select = dialog.querySelector("#link-viewer");
  const status = dialog.querySelector("#viewer-share-status");
  dialog.showModal();

  try {
    const users = await api("/admin/users");
    const viewers = users.filter(user => user.role === "viewer" && user.status === "active");
    select.innerHTML = viewers.length
      ? '<option value="">Select a viewer</option>' + viewers.map(viewer =>
          `<option value="${viewer.id}">${escapeHtml(viewer.name)} (${escapeHtml(viewer.email)})</option>`
        ).join("")
      : "<option>No active viewers</option>";
    select.disabled = viewers.length === 0;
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
      && `${user.name} ${user.email}`.toLowerCase().includes(query));
    rows.innerHTML = visible.length ? visible.map(user => {
      const status = userStatus(user);
      const isEmployee = user.role !== "admin";
      return `<tr>
        <td><strong>${escapeHtml(user.name)}</strong>${user.id === account.user.id ? ' <span class="subtle">(you)</span>' : ""}<small>${escapeHtml(user.email)}</small></td>
        <td><span class="badge role-${user.role}">${roleNames[user.role]}</span></td>
        <td><span class="badge ${status}">${userStatuses[status]}</span>
          ${["waiting", "expired"].includes(status) ? `<small>${status === "expired" ? "Expired" : "Expires"} ${localDate(user.temporary_password_expires_at)}</small>` : ""}</td>
        <td>${localDate(user.last_sign_in_time)}</td>
        <td><div class="row-actions">
          ${isEmployee && status === "active" ? `<button class="button secondary small" type="button" data-action="reset" data-user="${user.id}">Send reset link</button>` : ""}
          ${isEmployee && status === "expired" ? `<button class="button secondary small" type="button" data-action="reissue" data-user="${user.id}">Issue new password</button>` : ""}
          ${isEmployee && status !== "disabled" ? `<button class="button danger-outline small" type="button" data-action="disable" data-user="${user.id}">Disable</button>` : ""}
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
    } else if (action === "disable") {
      await usersScreen(account, `${user.name} was disabled.`);
    } else {
      document.getElementById("user-feedback").innerHTML = notice("Password reset email queued.", "success");
    }
  });
  dialog.showModal();
}

function addUserScreen(account) {
  const admin = account.user.role === "admin";
  const back = admin ? "/admin" : "/home";
  const roles = admin ? ["coordinator", "member", "viewer"] : ["member", "viewer"];
  workspaceScreen(account, "Add user", `
    <a class="back-link" href="${back}">← ${admin ? "Users" : "Home"}</a>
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
  const back = account.user.role === "admin" ? "/admin" : "/home";
  workspaceScreen(account, title, `
    <section class="card receipt">
      <span class="status-mark active" aria-hidden="true">✓</span>
      <h1>${escapeHtml(title)}</h1>
      <p class="intro">${escapeHtml(user.email)} · ${roleNames[user.role]}</p>
      <h2>Temporary password</h2>
      <div class="code"><code id="temporary-password"></code><button id="copy-password" class="button primary small" type="button">Copy</button></div>
      <p id="copy-status" class="subtle field-note" role="status"></p>
      ${notice(`Shown once. Expires ${localDate(user.temporary_password_expires_at)}.`, "waiting")}
      <p class="subtle">Share the password and the <a href="/sign-in">employee sign-in link</a> directly with the employee.</p>
      <div class="form-actions">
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

async function protectedScreen(path) {
  const adminPage = ["/admin", "/admin/links", "/admin/workspaces"].includes(path);
  try {
    const account = await api("/me");
    if (adminPage) {
      if (account.user.role !== "admin") return location.replace("/home");
      if (path === "/admin/links") await adminLinksScreen(account);
      else if (path === "/admin/workspaces") await adminWorkspacesScreen(account);
      else await usersScreen(account);
    } else if (path === "/team/add-user" && ["admin", "coordinator"].includes(account.user.role)) {
      addUserScreen(account);
    } else if (account.user.role === "admin") {
      location.replace("/admin");
    } else {
      homeScreen(account);
    }
  } catch (error) {
    if (error.status === 401) {
      sessionStorage.removeItem(accessKey);
      location.replace(adminPage ? "/admin/sign-in" : "/sign-in");
      return;
    }
    authScreen("Couldn’t load workspace", `<h1>Couldn’t load workspace</h1><p class="intro">${escapeHtml(error.message)}</p><a class="button secondary full" href="${path}">Try again</a>`);
  }
}

const path = location.pathname;
if (path === "/admin/sign-in") loginScreen(true);
else if (path === "/setup") setupScreen();
else if (path === "/set-password" || path === "/reset-password") passwordScreen(path === "/reset-password");
else if (path === "/auth/callback") googleCallbackScreen();
else if (["/admin", "/admin/links", "/admin/workspaces", "/home", "/team/add-user"].includes(path)) protectedScreen(path);
else loginScreen();
