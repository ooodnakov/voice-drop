/* VoiceDrop UI — vanilla JS, CSP: script-src 'self'. No imports, no bundler. */

const { invoke } = window.__TAURI__.core;
const tauriEvent = window.__TAURI__.event;
const tauriWebview = window.__TAURI__.webview;
const tauriWindow = window.__TAURI__.window;

const AUDIO_EXT = new Set([
  "3gp", "aac", "aif", "aiff", "amr", "caf", "flac", "m4a", "m4b", "mp3", "oga", "ogg", "opus", "wav", "wma",
]);

const VIDEO_EXT = new Set([
  "mp4", "m4v", "mov", "mkv", "webm", "avi", "flv", "wmv", "3gp", "mpeg", "mpg", "ts",
]);

const MAX_ROWS = 100;
const DEDUPE_MS = 500;

const el = (id) => document.getElementById(id);

const benchEl = document.querySelector(".bench");
const bannerEl = el("banner");
const accountSelect = el("account");
const addAccountBtn = el("addAccount");
const removeAccountBtn = el("removeAccount");
const chatSelect = el("chat");
const refreshBtn = el("refresh");
const zoneEl = el("zone");
const pickBtn = el("pick");
const winMinBtn = el("winMin");
const winCloseBtn = el("winClose");
const statusEl = el("status");
const ledgerHintEl = el("ledgerHint");
const retryFailedBtn = el("retryFailed");

const loginEl = el("login");
const loginErrorEl = el("loginError");
const phoneInput = el("phone");
const codeInput = el("code");
const passwordInput = el("password");
const sendCodeBtn = el("sendCode");
const signInBtn = el("signIn");
const confirmPasswordBtn = el("confirmPassword");
const loginCancelBtn = el("loginCancel");

const settingsEl = el("settings");
const settingsToggleBtn = el("settingsToggle");
const settingsCloseBtn = el("settingsClose");
const apiIdInput = el("apiId");
const apiHashInput = el("apiHash");
const saveApiBtn = el("saveApi");
const settingsErrorEl = el("settingsError");
const settingsSavedEl = el("settingsSaved");
const runtimeInfoEl = el("runtimeInfo");
const checkBtn = el("check");
const checksEl = el("checks");
const themesEl = el("themes");

const THEMES = [
  { id: "system", label: "System" },
  { id: "gruvbox-dark", label: "Gruvbox dark" },
  { id: "gruvbox-light", label: "Gruvbox light" },
  { id: "paper", label: "Paper" },
  { id: "slate", label: "Slate" },
];

const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

let themePreference = "gruvbox-dark";
let runtime = {};
let appState = { accounts: [], chats: {}, chat: "", account: "", api_id: 0, api_hash: "" };

let bannerOwner = "";
let loginPhone = "";
let phoneHash = "";
let loginSeq = 0;
let loginOpener = null;
let settingsOpener = null;
let targetsReqId = 0;
let setChatSeq = 0;
let pendingChatPromise = null;
let setAccountSeq = 0;
let pendingAccountPromise = null;
let accountCombobox = null;
let chatCombobox = null;
const comboboxes = [];

let queue = [];
let pumping = false;
let activeBatch = null;
let activeByPath = null;
let failedRows = [];
let lastDrop = { key: "", at: 0 };

/* ---------- small helpers ---------- */

function basename(path) {
  return String(path).split(/[\\/]/).pop() || String(path);
}

function fileExtension(path) {
  const base = basename(path);
  const dot = base.lastIndexOf(".");
  if (dot <= 0) return "";
  return base.slice(dot + 1).toLowerCase();
}

function looksVideo(path) {
  const ext = fileExtension(path);
  return ext !== "" && VIDEO_EXT.has(ext);
}

function looksAudio(path) {
  const ext = fileExtension(path);
  return ext !== "" && AUDIO_EXT.has(ext);
}

function errorText(error) {
  if (!error) return "unknown error";
  if (typeof error === "string") return error;
  return String(error.message || error);
}

function setBanner(text, isError, owner = "") {
  if (!text) {
    bannerEl.textContent = "";
    bannerEl.hidden = true;
    bannerEl.classList.remove("error");
    bannerOwner = "";
    return;
  }
  bannerEl.textContent = text;
  bannerEl.hidden = false;
  bannerEl.classList.toggle("error", Boolean(isError));
  bannerOwner = owner;
}

function clearBanner(owner) {
  if (!owner || bannerOwner === owner) setBanner("", false);
}

function isOverlayOpen() {
  return Boolean((settingsEl && !settingsEl.hidden) || (loginEl && !loginEl.hidden));
}

function syncOverlayInert() {
  if (benchEl) benchEl.inert = isOverlayOpen();
}

function closeAllMenus(except) {
  for (const box of comboboxes) {
    if (box && box !== except) box.closeMenu(false);
  }
}

/* ---------- status rows ---------- */

function trimRows() {
  let pruned = false;
  while (statusEl.children.length > MAX_ROWS) {
    const removed = statusEl.firstElementChild;
    removed.remove();
    const before = failedRows.length;
    failedRows = failedRows.filter((item) => item.row !== removed);
    if (failedRows.length !== before) pruned = true;
  }
  if (pruned) renderRetry();
}

function buildRow(text, tag, cls, dest) {
  const row = document.createElement("div");
  row.className = `row ${cls || "pending"}`;

  const name = document.createElement("div");
  name.className = "name";
  name.textContent = text;
  name.title = text;

  const target = document.createElement("div");
  target.className = "dest";
  target.textContent = dest || "";
  target.title = dest || "";
  target.hidden = !dest;

  const label = document.createElement("div");
  label.className = "tag";
  label.textContent = tag;

  row.append(name, target, label);
  statusEl.append(row);
  trimRows();

  if (typeof row.scrollIntoView === "function") row.scrollIntoView({ block: "nearest" });
  return {
    row,
    tag: label,
    path: "",
    base: "",
    account: "",
    chat: "",
    state: "queued",
  };
}

function addRow(text, tag, cls, dest) {
  return buildRow(text, tag, cls, dest);
}

function setRow(item, cls, text, title) {
  item.row.className = `row ${cls}`;
  item.tag.textContent = text;
  item.tag.title = title || text;
}

function refreshHint() {
  if (!ledgerHintEl) return;
  let queued = 0;
  let sending = 0;
  for (const batch of queue) queued += batch.rows.length;
  if (activeBatch) {
    for (const item of activeBatch.rows) {
      if (item.state === "sending") sending += 1;
      else if (item.state === "queued") queued += 1;
    }
  }
  if (!queued && !sending) {
    ledgerHintEl.textContent = "stamped on send";
    return;
  }
  const parts = [];
  if (queued) parts.push(`${queued} queued`);
  if (sending) parts.push(`${sending} sending`);
  ledgerHintEl.textContent = parts.join(" \u00b7 ");
}

/* ---------- accounts ---------- */

function accounts() {
  return Array.isArray(appState.accounts) ? appState.accounts : [];
}

function accountLabel(key) {
  const match = accounts().find((account) => account.key === key);
  if (!match) return String(key || "");
  return String(match.label || match.key || key || "");
}

function currentChat() {
  const chats = appState.chats;
  const perAccount = chats && typeof chats === "object" ? chats[appState.account] : "";
  return perAccount || appState.chat || "";
}

function destinationText(account, chat) {
  const label = accountLabel(account);
  if (label && chat) return `${label} · ${chat}`;
  return label || chat || "";
}

function renderAccounts() {
  const list = accounts();
  accountSelect.textContent = "";

  if (!list.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "— not logged in —";
    option.disabled = true;
    option.selected = true;
    accountSelect.append(option);
  } else {
    for (const account of list) {
      const option = document.createElement("option");
      option.value = account.key;
      option.textContent = account.label || account.key;
      accountSelect.append(option);
    }
    const wanted = appState.account && list.some((a) => a.key === appState.account)
      ? appState.account
      : list[0].key;
    accountSelect.value = wanted;
    appState.account = wanted;
  }

  removeAccountBtn.disabled = list.length === 0;
  if (accountCombobox) accountCombobox.syncLabel();
}

/* ---------- recipients ---------- */

function optionLabel(target) {
  const kind = target.kind && target.kind !== "user" ? ` [${target.kind}]` : "";
  return `${target.name || target.value} · ${target.value}${kind}`;
}

function renderPlaceholder(text) {
  chatSelect.textContent = "";
  const option = document.createElement("option");
  option.value = "";
  option.textContent = text || "— no recipients —";
  option.disabled = true;
  option.selected = true;
  chatSelect.append(option);
  if (chatCombobox) chatCombobox.syncLabel();
}

function renderSavedTarget(value) {
  chatSelect.textContent = "";
  const option = document.createElement("option");
  option.value = value;
  option.textContent = `${value} (saved)`;
  option.selected = true;
  chatSelect.append(option);
  chatSelect.value = value;
  if (chatCombobox) chatCombobox.syncLabel();
}

function syncChatSelect(value) {
  if (value) {
    const option = [...chatSelect.options].find((item) => !item.disabled && item.value === value);
    if (option) {
      option.selected = true;
      chatSelect.value = value;
      if (chatCombobox) chatCombobox.syncLabel();
      return;
    }
    renderSavedTarget(value);
    return;
  }

  const placeholder = [...chatSelect.options].find((item) => item.value === "");
  if (placeholder) {
    placeholder.selected = true;
    chatSelect.value = "";
    if (chatCombobox) chatCombobox.syncLabel();
    return;
  }

  const hasUsable = [...chatSelect.options].some((item) => !item.disabled && item.value !== "");
  if (hasUsable) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "— pick a recipient —";
    option.disabled = true;
    option.selected = true;
    chatSelect.prepend(option);
    chatSelect.value = "";
    if (chatCombobox) chatCombobox.syncLabel();
    return;
  }

  renderPlaceholder();
}

function renderTargets(targets, selected) {
  chatSelect.textContent = "";
  const list = targets.slice();

  if (selected && !list.some((target) => target.value === selected)) {
    list.unshift({ value: selected, name: selected, kind: "", saved: true });
  }

  if (!list.length) {
    renderPlaceholder();
    return;
  }

  if (!selected) {
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "— pick a recipient —";
    placeholder.disabled = true;
    placeholder.selected = true;
    chatSelect.append(placeholder);
  }

  for (const target of list) {
    const option = document.createElement("option");
    option.value = target.value;
    option.textContent = target.saved ? `${target.value} (saved)` : optionLabel(target);
    chatSelect.append(option);
  }

  if (selected) chatSelect.value = selected;
  if (chatCombobox) chatCombobox.syncLabel();
}

async function loadTargets() {
  const req = ++targetsReqId;
  const acct = appState.account;
  if (!acct) {
    renderPlaceholder();
    refreshBtn.disabled = false;
    return;
  }
  refreshBtn.disabled = true;
  try {
    const result = await invoke("list_targets");
    if (req !== targetsReqId || appState.account !== acct) return;
    if (!result || result.ok === false || !Array.isArray(result.targets)) {
      throw new Error((result && result.error) || "could not load recipients");
    }
    renderTargets(result.targets, currentChat());
    clearBanner("targets");
  } catch (error) {
    if (req !== targetsReqId || appState.account !== acct) return;
    const saved = currentChat();
    if (saved) {
      const hasSaved = [...chatSelect.options].some((item) => !item.disabled && item.value === saved);
      if (!hasSaved) renderSavedTarget(saved);
    } else {
      const hasUsable = [...chatSelect.options].some((item) => !item.disabled && item.value !== "");
      if (!hasUsable) renderPlaceholder();
    }
    addRow("recipients", errorText(error), "error");
  } finally {
    if (req === targetsReqId) refreshBtn.disabled = false;
  }
}

/* ---------- sending (serial batches) ---------- */

function renderRetry() {
  if (!retryFailedBtn) return;
  retryFailedBtn.hidden = failedRows.length === 0;
  retryFailedBtn.textContent = failedRows.length > 1
    ? `retry failed (${failedRows.length})`
    : "retry failed";
}

function canRetryItem(item) {
  return Boolean(item && item.path && item.account && item.chat);
}

function failRow(item, message) {
  setRow(item, "error", message);
  item.state = "failed";
  if (canRetryItem(item) && !failedRows.includes(item)) failedRows.push(item);
  renderRetry();
  refreshHint();
}

function okRow(item, text) {
  setRow(item, "ok", text);
  item.state = "done";
  const index = failedRows.indexOf(item);
  if (index >= 0) {
    failedRows.splice(index, 1);
    renderRetry();
  }
  refreshHint();
}

function applyResult(item, result) {
  if (result && result.error) {
    failRow(item, String(result.error));
    return;
  }
  const kind = result && result.circle ? "circle" : result && result.voice ? "voice" : "document";
  const id = result && result.id !== undefined && result.id !== null ? ` · #${result.id}` : "";
  okRow(item, `${kind}${id}`);
}

/* A ledger row remembers the frozen destination of its batch so a retry cannot drift. */
function buildItem(batch, path) {
  const base = basename(path);
  const item = buildRow(base, "queued", "pending", destinationText(batch.account, batch.chat));
  item.path = path;
  item.base = base;
  item.account = batch.account;
  item.chat = batch.chat;
  item.state = "queued";
  return item;
}

function queueBatch(batch) {
  for (const path of batch.paths) batch.rows.push(buildItem(batch, path));
  queue.push(batch);
  refreshHint();
  pump();
}

/* One `send-progress` payload: {event:"file",index,path,id,voice,circle} or the same with an error. */
function onProgress(payload) {
  if (!payload || typeof payload !== "object") return;
  if (payload.event && payload.event !== "file") return;
  const hasError = Boolean(payload.error);
  const hasId = payload.id !== undefined && payload.id !== null;
  if (!hasError && !hasId) return;
  if (!activeBatch) return;

  let item = null;
  if (Number.isInteger(payload.index)) {
    const candidate = activeBatch.rows[payload.index];
    if (candidate && candidate.state === "sending") {
      item = candidate;
      const pool = activeByPath && activeByPath.get(item.path);
      if (pool) {
        const idx = pool.indexOf(item);
        if (idx >= 0) pool.splice(idx, 1);
      }
    }
  } else if (typeof payload.path === "string" && activeByPath) {
    const pool = activeByPath.get(payload.path);
    while (pool && pool.length) {
      const candidate = pool.shift();
      if (candidate && candidate.state === "sending") {
        item = candidate;
        break;
      }
    }
  }

  if (!item) return;

  if (hasError) {
    failRow(item, String(payload.error));
    return;
  }
  const kind = payload.circle ? "circle" : payload.voice ? "voice" : "document";
  okRow(item, `${kind} · #${payload.id}`);
}

function reconcile(batch, result) {
  const results = result && Array.isArray(result.results) ? result.results : null;
  if (!results) {
    const message = (result && result.error) || "no results";
    for (const item of batch.rows) {
      if (item.state === "sending") failRow(item, message);
    }
    return;
  }

  const byIndex = new Map();
  const pending = new Map();
  for (const entry of results) {
    if (
      entry &&
      Number.isInteger(entry.index) &&
      entry.index >= 0 &&
      entry.index < batch.rows.length &&
      !byIndex.has(entry.index)
    ) {
      byIndex.set(entry.index, entry);
      continue;
    }
    const key = basename(entry && entry.file ? entry.file : "");
    if (!pending.has(key)) pending.set(key, []);
    pending.get(key).push(entry);
  }

  batch.rows.forEach((item, index) => {
    let entry = null;
    if (byIndex.has(index)) {
      entry = byIndex.get(index);
      byIndex.delete(index);
    } else {
      const pool = pending.get(item.base);
      entry = pool && pool.length ? pool.shift() : null;
    }
    if (!entry) {
      if (item.state === "sending") failRow(item, (result && result.error) || "no result");
      return;
    }
    if (item.state !== "sending") return;
    applyResult(item, entry);
  });

  for (const pool of pending.values()) {
    for (const entry of pool) {
      const item = addRow(
        basename(entry && entry.file ? entry.file : "?"),
        "",
        "pending",
        destinationText(batch.account, batch.chat),
      );
      applyResult(item, entry);
    }
  }
}

async function sendBatch(batch) {
  activeBatch = batch;
  activeByPath = new Map();

  try {
    for (const item of batch.rows) {
      item.state = "sending";
      const encoding = looksAudio(item.path) || looksVideo(item.path);
      setRow(item, "pending", encoding ? "encoding…" : "uploading…");
      const pool = activeByPath.get(item.path);
      if (pool) pool.push(item);
      else activeByPath.set(item.path, [item]);
    }
    refreshHint();

    let result = null;
    let failure = "";
    try {
      result = await invoke("send_files", {
        account: batch.account,
        chat: batch.chat,
        paths: batch.paths,
      });
    } catch (error) {
      failure = errorText(error);
    }

    if (failure) {
      for (const item of batch.rows) {
        if (item.state === "sending") failRow(item, failure);
      }
    } else {
      reconcile(batch, result);
    }
  } finally {
    activeBatch = null;
    activeByPath = null;
    refreshHint();
  }
}

async function pump() {
  if (pumping) return;
  pumping = true;
  try {
    while (queue.length) {
      await sendBatch(queue.shift());
    }
  } finally {
    pumping = false;
    refreshHint();
  }
}

async function waitForPendingSelection() {
  let ok = true;
  while (pendingAccountPromise || pendingChatPromise) {
    const pAcct = pendingAccountPromise;
    const pChat = pendingChatPromise;
    const results = await Promise.allSettled([
      pAcct || Promise.resolve(true),
      pChat || Promise.resolve(true),
    ]);
    for (const entry of results) {
      if (entry.status === "rejected" || entry.value === false) ok = false;
    }
    if (pAcct === pendingAccountPromise && pChat === pendingChatPromise) break;
  }
  return ok;
}

async function enqueue(paths) {
  const clean = (paths || []).filter((path) => typeof path === "string" && path.length > 0);
  if (!clean.length) return;

  const selectionOk = await waitForPendingSelection();
  if (!selectionOk) {
    setBanner("recipient change failed — drop again to confirm", true, "send");
    return;
  }
  if (isOverlayOpen()) return;

  if (!appState.account) {
    setBanner("log in with a Telegram account first", false, "send");
    return;
  }

  const chat = currentChat();
  if (!chat) {
    setBanner("pick a recipient first", false, "send");
    return;
  }

  queueBatch({
    paths: clean,
    account: appState.account,
    chat,
    rows: [],
  });
  clearBanner("send");
}

/* Re-send only the rows that failed, grouped by their frozen destination. */
function retryFailed() {
  if (!failedRows.length) return;
  const groups = new Map();
  for (const item of failedRows.slice()) {
    if (!canRetryItem(item)) continue;
    const key = [item.account, item.chat].join("\u0000");
    let group = groups.get(key);
    if (!group) {
      group = { paths: [], account: item.account, chat: item.chat, rows: [] };
      groups.set(key, group);
    }
    if (!group.paths.includes(item.path)) group.paths.push(item.path);
  }

  failedRows = [];
  renderRetry();
  for (const batch of groups.values()) queueBatch(batch);
}

function handleDrop(paths) {
  if (isOverlayOpen()) return;
  const clean = (paths || []).filter((path) => typeof path === "string" && path.length > 0);
  if (!clean.length) return;

  const key = clean.join("\n");
  const now = Date.now();
  if (key === lastDrop.key && now - lastDrop.at < DEDUPE_MS) return;
  lastDrop = { key, at: now };

  enqueue(clean).catch((error) => addRow("send", errorText(error), "error"));
}

/* ---------- login overlay ---------- */

function showStep(step) {
  for (const section of loginEl.querySelectorAll(".step")) {
    section.hidden = Number(section.dataset.step) !== step;
  }
}

function setLoginError(text) {
  loginErrorEl.textContent = text || "";
}

function clearLoginState() {
  loginPhone = "";
  phoneHash = "";
  if (phoneInput) phoneInput.value = "";
  if (codeInput) codeInput.value = "";
  if (passwordInput) passwordInput.value = "";
}

function resetLoginButtons() {
  if (sendCodeBtn) sendCodeBtn.disabled = false;
  if (signInBtn) signInBtn.disabled = false;
  if (confirmPasswordBtn) confirmPasswordBtn.disabled = false;
}

function openLogin(opener) {
  closeAllMenus();
  loginSeq += 1;
  const active = document.activeElement;
  loginOpener = opener || (
    active && active !== document.body && !loginEl.contains(active) && !settingsEl.contains(active)
      ? active
      : addAccountBtn
  );
  clearLoginState();
  resetLoginButtons();
  setLoginError("");
  showStep(1);
  loginEl.hidden = false;
  syncOverlayInert();
  if (phoneInput) phoneInput.focus();
}

function closeLogin({ restoreFocus = true } = {}) {
  loginSeq += 1;
  clearLoginState();
  resetLoginButtons();
  setLoginError("");
  if (loginEl.hidden) return;
  loginEl.hidden = true;
  syncOverlayInert();
  if (restoreFocus && !isOverlayOpen()) {
    const target = loginOpener && loginOpener.isConnected && !loginOpener.disabled
      ? loginOpener
      : addAccountBtn;
    if (target && typeof target.focus === "function") target.focus();
  }
  loginOpener = null;
}

async function attempt(button, task) {
  const seq = loginSeq;
  setLoginError("");
  button.disabled = true;
  try {
    await task(seq);
  } catch (error) {
    if (seq !== loginSeq || loginEl.hidden) return;
    setLoginError(errorText(error));
  } finally {
    if (seq === loginSeq) button.disabled = false;
  }
}

async function sendCode() {
  await attempt(sendCodeBtn, async (seq) => {
    const phone = phoneInput.value.trim();
    if (!phone) {
      setLoginError("enter a phone number");
      return;
    }
    const result = await invoke("login_start", { phone });
    if (seq !== loginSeq || loginEl.hidden) return;
    if (result && result.ok) {
      loginPhone = phone;
      phoneHash = result.phone_hash || "";
      showStep(2);
      codeInput.focus();
      return;
    }
    setLoginError((result && result.error) || "could not send code");
  });
}

async function applyLoginResult(result) {
  appState = result.state || appState;
  closeLogin();
  renderAccounts();
  renderSettingsFields();
  if (accounts().length) {
    const saved = currentChat();
    if (saved) renderSavedTarget(saved);
    else renderPlaceholder("— loading recipients —");
    await loadTargets();
  }
}

async function signIn() {
  await attempt(signInBtn, async (seq) => {
    const code = codeInput.value.trim();
    if (!code) {
      setLoginError("enter the code");
      return;
    }
    const result = await invoke("login_code", { phone: loginPhone, code, phoneHash });
    if (seq !== loginSeq || loginEl.hidden) return;
    if (result && result.ok) {
      await applyLoginResult(result);
      return;
    }
    if (result && result.needs_password) {
      showStep(3);
      passwordInput.focus();
      return;
    }
    setLoginError((result && result.error) || "sign in failed");
  });
}

async function confirmPassword() {
  await attempt(confirmPasswordBtn, async (seq) => {
    const password = passwordInput.value;
    if (!password) {
      setLoginError("enter the password");
      return;
    }
    const result = await invoke("login_password", { phone: loginPhone, password });
    if (seq !== loginSeq || loginEl.hidden) return;
    if (result && result.ok) {
      await applyLoginResult(result);
      return;
    }
    setLoginError((result && result.error) || "password rejected");
  });
}

/* ---------- settings overlay ---------- */

function setSettingsError(text) {
  if (settingsErrorEl) settingsErrorEl.textContent = text || "";
}

function setSettingsSaved(text) {
  if (settingsSavedEl) settingsSavedEl.textContent = text || "";
}

function renderRuntimeInfo() {
  const lines = [];
  if (runtime && runtime.python) lines.push(`python: ${runtime.python}`);
  if (runtime && runtime.ffmpeg) lines.push(`ffmpeg: ${runtime.ffmpeg}`);
  if (runtime && runtime.error) lines.push(`error: ${runtime.error}`);
  if (!lines.length) lines.push("runtime not initialized");
  runtimeInfoEl.textContent = lines.join("\n");
}

function resolvedTheme(preference) {
  if (preference === "system") {
    return darkQuery.matches ? "gruvbox-dark" : "gruvbox-light";
  }
  return THEMES.some((theme) => theme.id === preference) ? preference : "gruvbox-dark";
}

function applyTheme(preference) {
  const normalized = THEMES.some((theme) => theme.id === preference) ? preference : "system";
  themePreference = normalized;
  document.documentElement.dataset.theme = resolvedTheme(normalized);
  if (!themesEl) return;
  const buttons = [...themesEl.children].filter((node) => node.tagName === "BUTTON");
  if (!buttons.length) return;
  let anyChecked = false;
  for (const button of buttons) {
    const checked = button.dataset.theme === normalized;
    button.setAttribute("aria-checked", String(checked));
    button.tabIndex = checked ? 0 : -1;
    if (checked) anyChecked = true;
  }
  if (!anyChecked) buttons[0].tabIndex = 0;
}

async function chooseTheme(button) {
  if (!button || !button.dataset.theme) return;
  try {
    const next = await invoke("set_theme", { theme: button.dataset.theme });
    if (next) appState = next;
    applyTheme((next && next.theme) || button.dataset.theme);
  } catch (error) {
    addRow("theme", errorText(error), "error");
  }
}

function renderThemes() {
  if (!themesEl) return;
  if (!themesEl.children.length) {
    for (const theme of THEMES) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.theme = theme.id;
      button.textContent = theme.label;
      button.setAttribute("role", "radio");
      button.setAttribute("aria-checked", "false");
      themesEl.append(button);
    }
  }
  applyTheme(themePreference);
}

function renderCheck(label, result) {
  const row = document.createElement("div");
  const ok = Boolean(result && result.ok);
  row.className = `check-row ${ok ? "check-ok" : "check-err"}`;
  const nameEl = document.createElement("span");
  nameEl.className = "check-name";
  nameEl.textContent = label;
  const stateEl = document.createElement("span");
  stateEl.className = "check-state";
  stateEl.textContent = ok ? "ok" : "fail";
  const detailEl = document.createElement("span");
  detailEl.className = "check-detail";
  detailEl.textContent = (result && result.detail) || "unknown";
  row.append(nameEl, stateEl, detailEl);
  if (checksEl) checksEl.append(row);
}

async function runChecks() {
  if (!checkBtn || !checksEl) return;
  checkBtn.disabled = true;
  checksEl.textContent = "";
  const pending = document.createElement("div");
  pending.className = "check-row";
  pending.textContent = "checking…";
  checksEl.append(pending);
  try {
    const result = await invoke("diagnostics");
    checksEl.textContent = "";
    renderCheck("python", result.python);
    renderCheck("telegram", result.telegram);
    renderCheck("ffmpeg", result.ffmpeg);
  } catch (error) {
    checksEl.textContent = "";
    renderCheck("checks", { ok: false, detail: String(error) });
  } finally {
    checkBtn.disabled = false;
  }
}

function renderSettingsFields() {
  apiIdInput.value = appState.api_id ? String(appState.api_id) : "";
  apiHashInput.value = appState.api_hash || "";
  if (appState && appState.theme) applyTheme(appState.theme);
  renderThemes();
}

function openSettings(opener) {
  closeAllMenus();
  const active = document.activeElement;
  settingsOpener = opener || (
    active && active !== document.body && !settingsEl.contains(active)
      ? active
      : settingsToggleBtn
  );
  setSettingsError("");
  setSettingsSaved("");
  renderSettingsFields();
  renderRuntimeInfo();
  settingsEl.hidden = false;
  syncOverlayInert();
  if (checksEl && !checksEl.children.length) runChecks();
  apiIdInput.focus();
}

function closeSettings({ restoreFocus = true } = {}) {
  if (settingsEl.hidden) return;
  settingsEl.hidden = true;
  syncOverlayInert();
  if (restoreFocus && !isOverlayOpen()) {
    const target = settingsOpener && settingsOpener.isConnected && !settingsOpener.disabled
      ? settingsOpener
      : settingsToggleBtn;
    if (target && typeof target.focus === "function") target.focus();
  }
  settingsOpener = null;
}

async function saveApi() {
  setSettingsError("");
  setSettingsSaved("");
  const raw = apiIdInput.value.trim();
  const apiId = Number(raw);
  const apiHash = apiHashInput.value.trim();
  if (!/^\d+$/.test(raw) || !Number.isSafeInteger(apiId) || apiId <= 0) {
    setSettingsError("api_id must be a positive whole number");
    apiIdInput.focus();
    return;
  }
  if (!apiHash) {
    setSettingsError("enter api_hash");
    apiHashInput.focus();
    return;
  }
  saveApiBtn.disabled = true;
  try {
    appState = await invoke("set_api_credentials", { apiId, apiHash });
    renderSettingsFields();
    clearBanner("credentials");
    if (runtime.ok !== false && runtime.error && !bannerOwner) {
      setBanner(runtime.error, false, "runtime-advisory");
    }
    if (!accounts().length) {
      closeSettings({ restoreFocus: false });
      openLogin(addAccountBtn);
    } else {
      setSettingsSaved("saved");
    }
  } catch (error) {
    setSettingsError(errorText(error));
  } finally {
    saveApiBtn.disabled = false;
  }
}

/* ---------- custom listbox (formatted dropdown) ---------- */

let selectSeq = 0;

function parseOptionText(text) {
  const trimmed = String(text || "").trim();
  const kindMatch = trimmed.match(/\s\[([a-z]+)\]$/i);
  const kind = kindMatch ? kindMatch[1].toLowerCase() : "";
  const base = kindMatch ? trimmed.slice(0, kindMatch.index) : trimmed;
  const [name, ...rest] = base.split(" \u00b7 ");
  return { name: name || base, meta: rest.join(" \u00b7 "), kind };
}

function enhanceSelect(select) {
  const wrap = select.parentElement;
  if (!wrap || wrap.querySelector(".select-btn")) return null;

  const ariaLabel = select.getAttribute("aria-label");

  const button = document.createElement("button");
  button.type = "button";
  button.className = "select-btn";
  button.setAttribute("role", "combobox");
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  if (ariaLabel) button.setAttribute("aria-label", ariaLabel);

  const labelEl = document.createElement("span");
  labelEl.className = "select-label";
  const caret = document.createElement("span");
  caret.className = "select-caret";
  button.append(labelEl, caret);

  const menu = document.createElement("div");
  menu.className = "select-menu";
  menu.hidden = true;
  menu.setAttribute("role", "listbox");
  menu.id = `listbox-${++selectSeq}`;
  if (ariaLabel) menu.setAttribute("aria-label", ariaLabel);
  button.setAttribute("aria-controls", menu.id);

  const search = document.createElement("input");
  search.className = "select-search";
  search.type = "text";
  search.placeholder = "search…";
  search.spellcheck = false;
  search.autocomplete = "off";
  search.setAttribute("aria-label", "Search options");
  search.setAttribute("aria-controls", menu.id);
  search.setAttribute("aria-autocomplete", "list");
  search.hidden = true;

  const list = document.createElement("div");
  list.className = "select-list";
  menu.append(search, list);

  select.classList.add("select-native");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");

  wrap.append(button);
  document.body.append(menu);

  let activeIndex = -1;
  let typeahead = "";
  let typeaheadTimer = 0;

  const entries = () => [...list.querySelectorAll(".select-option")];
  const visibleEntries = () => entries().filter((item) => !item.hidden);
  const activeItem = () => visibleEntries()[activeIndex];

  function syncLabel() {
    const option = select.selectedOptions[0];
    labelEl.textContent = option ? option.textContent.trim() : "\u2014";
    const usable = [...select.options].some((item) => !item.disabled && item.value !== "");
    button.disabled = !usable;
  }

  function emptyNote(text) {
    const note = document.createElement("div");
    note.className = "select-empty";
    note.textContent = text;
    return note;
  }

  function choose(option) {
    select.value = option.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    syncLabel();
    closeMenu(true);
  }

  function rebuild() {
    list.textContent = "";
    search.value = "";
    const options = [...select.options].filter((item) => !item.disabled && item.value !== "");
    if (!options.length) {
      list.append(emptyNote("no options"));
      search.hidden = true;
      return;
    }
    options.forEach((option, index) => {
      const item = document.createElement("div");
      item.className = "select-option";
      item.id = `${menu.id}-opt-${index}`;
      item.dataset.value = option.value;
      item.setAttribute("role", "option");
      if (option.selected) {
        item.classList.add("is-selected");
        item.setAttribute("aria-selected", "true");
      }
      const { name, meta, kind } = parseOptionText(option.textContent);
      const nameEl = document.createElement("span");
      nameEl.className = "opt-name";
      nameEl.textContent = name;
      item.append(nameEl);
      const metaText = [meta, kind ? `[${kind}]` : ""].filter(Boolean).join(" ");
      if (metaText) {
        const metaEl = document.createElement("span");
        metaEl.className = "opt-meta";
        metaEl.textContent = metaText;
        item.append(metaEl);
      }
      item.addEventListener("mousedown", (event) => {
        event.preventDefault();
        choose(option);
      });
      list.append(item);
    });
    search.hidden = options.length < 8;
    activeIndex = -1;
  }

  function clearActive() {
    activeIndex = -1;
    entries().forEach((item) => item.classList.remove("is-active"));
    button.removeAttribute("aria-activedescendant");
    search.removeAttribute("aria-activedescendant");
  }

  function setActive(index) {
    const items = visibleEntries();
    entries().forEach((item) => item.classList.remove("is-active"));
    if (!items.length) {
      clearActive();
      return;
    }
    activeIndex = ((index % items.length) + items.length) % items.length;
    const current = items[activeIndex];
    current.classList.add("is-active");
    const owner = search.hidden ? button : search;
    const other = search.hidden ? search : button;
    other.removeAttribute("aria-activedescendant");
    owner.setAttribute("aria-activedescendant", current.id);
    current.scrollIntoView({ block: "nearest" });
  }

  function jumpByPrefix(char) {
    const items = visibleEntries();
    if (!items.length) return;
    clearTimeout(typeaheadTimer);
    typeaheadTimer = setTimeout(() => {
      typeahead = "";
    }, 500);
    const nextQuery = (typeahead + char).toLowerCase();
    const findFrom = (query, start) => {
      for (let offset = 0; offset < items.length; offset += 1) {
        const idx = (start + offset) % items.length;
        const nameEl = items[idx].querySelector(".opt-name");
        const text = ((nameEl ? nameEl.textContent : items[idx].textContent) || "").trim().toLowerCase();
        if (text.startsWith(query)) return idx;
      }
      return -1;
    };
    let match = findFrom(nextQuery, Math.max(0, activeIndex));
    if (match < 0 && typeahead) {
      typeahead = char;
      match = findFrom(char.toLowerCase(), activeIndex + 1);
    } else if (match === activeIndex && nextQuery.length === 1) {
      typeahead = "";
      match = findFrom(char.toLowerCase(), activeIndex + 1);
    } else {
      typeahead = nextQuery;
    }
    if (match >= 0) setActive(match);
  }

  function applyFilter(term) {
    const query = term.trim().toLowerCase();
    entries().forEach((item) => {
      const match = !query || item.textContent.toLowerCase().includes(query);
      item.hidden = !match;
    });
    let note = list.querySelector(".select-empty");
    if (!visibleEntries().length) {
      if (!note) list.append(emptyNote("no matches"));
      clearActive();
      if (!menu.hidden) positionMenu();
      return;
    }
    if (note) note.remove();
    setActive(0);
    if (!menu.hidden) positionMenu();
  }

  function onOutside(event) {
    if (!wrap.contains(event.target) && !menu.contains(event.target)) closeMenu(false);
  }

  function positionMenu(event) {
    if (event && event.type === "scroll" && (event.target === menu || menu.contains(event.target))) {
      return;
    }
    const rect = button.getBoundingClientRect();
    const margin = 8;
    const gap = 3;
    const width = Math.min(Math.max(rect.width, 180), Math.max(120, window.innerWidth - margin * 2));
    const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - margin - gap);
    const spaceAbove = Math.max(0, rect.top - margin - gap);
    menu.style.width = `${width}px`;
    menu.style.maxHeight = "";
    const naturalHeight = menu.scrollHeight;
    const openAbove = spaceBelow < Math.min(320, naturalHeight) && spaceAbove > spaceBelow;
    const chosenSpace = openAbove ? spaceAbove : spaceBelow;
    const maxHeight = Math.min(320, Math.max(0, chosenSpace));
    menu.style.maxHeight = `${maxHeight}px`;
    const height = Math.min(naturalHeight, maxHeight);
    let top = openAbove ? rect.top - height - gap : rect.bottom + gap;
    top = Math.max(margin, Math.min(top, Math.max(margin, window.innerHeight - height - margin)));
    menu.style.left = `${Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin))}px`;
    menu.style.top = `${top}px`;
  }

  let api = null;

  function openMenu(seed) {
    if (button.disabled) return;
    closeAllMenus(api);
    rebuild();
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    positionMenu();
    const selected = entries().findIndex((item) => item.classList.contains("is-selected"));
    if (selected >= 0) setActive(selected);
    if (typeof seed === "string" && seed) {
      if (!search.hidden) {
        search.value = seed;
        applyFilter(seed);
      } else {
        typeahead = "";
        jumpByPrefix(seed);
      }
    }
    if (!search.hidden) {
      search.focus();
      if (seed) search.setSelectionRange(seed.length, seed.length);
    }
    document.addEventListener("pointerdown", onOutside, true);
    window.addEventListener("resize", positionMenu);
    window.addEventListener("scroll", positionMenu, true);
  }

  function closeMenu(focusButton) {
    clearTimeout(typeaheadTimer);
    typeahead = "";
    if (!menu.hidden) {
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
      clearActive();
      document.removeEventListener("pointerdown", onOutside, true);
      window.removeEventListener("resize", positionMenu);
      window.removeEventListener("scroll", positionMenu, true);
      if (focusButton) button.focus();
    }
  }

  button.addEventListener("click", () => (menu.hidden ? openMenu() : closeMenu(false)));
  button.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (menu.hidden) openMenu();
      else setActive(activeIndex + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (menu.hidden) openMenu();
      else {
        const item = activeItem();
        if (item) item.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
      }
    } else if (event.key === "Escape" && !menu.hidden) {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab" && !menu.hidden) {
      closeMenu(false);
    } else if (event.key === "Home" && !menu.hidden) {
      event.preventDefault();
      setActive(0);
    } else if (event.key === "End" && !menu.hidden) {
      event.preventDefault();
      setActive(visibleEntries().length - 1);
    } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      if (menu.hidden) {
        openMenu(event.key);
      } else if (search.hidden) {
        jumpByPrefix(event.key);
      } else {
        search.focus();
        search.value += event.key;
        applyFilter(search.value);
      }
    }
  });

  search.addEventListener("input", () => applyFilter(search.value));
  search.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive(activeIndex + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(activeIndex - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const item = activeItem();
      if (item) item.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab") {
      closeMenu(false);
    }
  });

  select.addEventListener("change", syncLabel);
  new MutationObserver(() => {
    syncLabel();
    if (menu.hidden) return;
    if (button.disabled) {
      closeMenu(false);
      return;
    }
    const wasSearchFocused = document.activeElement === search;
    const query = search.hidden ? "" : search.value;
    rebuild();
    positionMenu();
    if (!search.hidden && query) {
      search.value = query;
      applyFilter(query);
    } else {
      const selected = entries().findIndex((item) => item.classList.contains("is-selected"));
      if (selected >= 0) setActive(selected);
      else clearActive();
    }
    if (search.hidden && wasSearchFocused) button.focus();
    else if (!search.hidden && document.activeElement === button) search.focus();
  }).observe(select, {
    childList: true,
    subtree: true,
    characterData: true,
  });
  syncLabel();
  api = { syncLabel, closeMenu };
  comboboxes.push(api);
  return api;
}

/* ---------- drag & drop ---------- */

function bindHotState() {
  const hot = (on) => zoneEl.classList.toggle("hot", Boolean(on) && !isOverlayOpen());
  try {
    if (tauriWebview && typeof tauriWebview.getCurrentWebview === "function") {
      return Promise.resolve(
        tauriWebview.getCurrentWebview().onDragDropEvent((event) => {
          const payload = (event && event.payload) || {};
          if (payload.type === "enter" || payload.type === "over") {
            hot(true);
          } else if (payload.type === "leave") {
            hot(false);
          } else if (payload.type === "drop") {
            hot(false);
            handleDrop(payload.paths || []);
          }
        }),
      ).catch(() => rawDragEvents(hot));
    }
  } catch (error) {
    return rawDragEvents(hot);
  }
  return rawDragEvents(hot);
}

function rawDragEvents(hot) {
  const target = { kind: "Webview", label: "main" };
  return Promise.all([
    tauriEvent.listen("tauri://drag-over", () => hot(true), { target }),
    tauriEvent.listen("tauri://drag-leave", () => hot(false), { target }),
    tauriEvent.listen(
      "tauri://drag-drop",
      (event) => {
        hot(false);
        handleDrop((event && event.payload && event.payload.paths) || []);
      },
      { target },
    ),
  ]).catch((error) => {
    addRow("drag & drop", `unavailable: ${errorText(error)}`, "error");
  });
}

/* ---------- wiring ---------- */

function wireChrome() {
  const currentWindow = tauriWindow && tauriWindow.getCurrentWindow
    ? tauriWindow.getCurrentWindow()
    : null;

  // Frameless windows lose their native resize border; these strips ask the
  // window manager to start a resize drag instead.
  for (const handle of document.querySelectorAll("[data-resize]")) {
    handle.addEventListener("mousedown", (event) => {
      if (event.button !== 0 || !currentWindow || !currentWindow.startResizeDragging) return;
      event.preventDefault();
      currentWindow
        .startResizeDragging(handle.dataset.resize)
        .catch((error) => addRow("resize", errorText(error), "error"));
    });
  }
  if (currentWindow) {
    winMinBtn.addEventListener("click", () => {
      Promise.resolve(currentWindow.minimize()).catch(() => {});
    });
    winCloseBtn.addEventListener("click", () => {
      Promise.resolve(currentWindow.close()).catch(() => {});
    });
  } else {
    winMinBtn.disabled = true;
    winCloseBtn.disabled = true;
  }

  darkQuery.addEventListener("change", () => {
    if (themePreference === "system") applyTheme("system");
  });

  document.addEventListener("click", (event) => {
    const link = event.target.closest("[data-open]");
    if (!link) return;
    event.preventDefault();
    invoke("open_url", { url: link.dataset.open }).catch((error) => {
      addRow("link", errorText(error), "error");
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (settingsEl && !settingsEl.hidden) {
      event.preventDefault();
      closeSettings();
    } else if (loginEl && !loginEl.hidden) {
      event.preventDefault();
      closeLogin();
    }
  });
}

function wire() {
  tauriEvent
    .listen("send-progress", (event) => {
      onProgress((event && event.payload) || {});
    })
    .catch((error) => {
      addRow("progress", `unavailable: ${errorText(error)}`, "error");
    });

  accountSelect.addEventListener("change", () => {
    const key = accountSelect.value;
    if (!key) return;
    const req = ++setAccountSeq;
    setChatSeq += 1;
    const prev = pendingAccountPromise || Promise.resolve(true);
    const task = prev.catch(() => false).then(async () => {
      if (req !== setAccountSeq) return true;
      try {
        const next = await invoke("set_account", { key });
        if (req !== setAccountSeq) return true;
        if (next) appState = next;
        renderAccounts();
        const saved = currentChat();
        if (saved) renderSavedTarget(saved);
        else renderPlaceholder("— loading recipients —");
        loadTargets();
        return true;
      } catch (error) {
        if (req !== setAccountSeq) return true;
        renderAccounts();
        addRow("account", errorText(error), "error");
        return false;
      }
    });
    pendingAccountPromise = task;
    task.finally(() => {
      if (pendingAccountPromise === task) pendingAccountPromise = null;
    });
  });

  addAccountBtn.addEventListener("click", () => {
    openLogin(addAccountBtn);
  });

  removeAccountBtn.addEventListener("click", async () => {
    const key = accountSelect.value;
    if (!key) return;
    removeAccountBtn.disabled = true;
    setAccountSeq += 1;
    setChatSeq += 1;
    targetsReqId += 1;
    try {
      appState = await invoke("remove_account", { key });
      setAccountSeq += 1;
      setChatSeq += 1;
      targetsReqId += 1;
      renderAccounts();
      if (accounts().length) {
        const saved = currentChat();
        if (saved) renderSavedTarget(saved);
        else renderPlaceholder("— loading recipients —");
        await loadTargets();
      } else {
        refreshBtn.disabled = false;
        renderPlaceholder();
        openLogin(addAccountBtn);
      }
    } catch (error) {
      addRow("account", errorText(error), "error");
      removeAccountBtn.disabled = accounts().length === 0;
    }
  });

  chatSelect.addEventListener("change", () => {
    const chat = chatSelect.value;
    if (!chat) return;
    const req = ++setChatSeq;
    const acct = appState.account;
    const prev = pendingChatPromise || Promise.resolve(true);
    const task = prev.catch(() => false).then(async () => {
      if (req !== setChatSeq || appState.account !== acct) return true;
      try {
        const next = await invoke("set_chat", { chat });
        if (appState.account !== acct || !accounts().some((a) => a.key === acct)) return true;
        if (req !== setChatSeq) {
          if (!appState.chats || typeof appState.chats !== "object") appState.chats = {};
          appState.chats[acct] = chat;
          return true;
        }
        if (next) appState = next;
        if (!appState.chats || typeof appState.chats !== "object") appState.chats = {};
        if (appState.account) appState.chats[appState.account] = chat;
        return true;
      } catch (error) {
        if (req !== setChatSeq || appState.account !== acct) return true;
        syncChatSelect(currentChat());
        addRow("recipient", errorText(error), "error");
        return false;
      }
    });
    pendingChatPromise = task;
    task.finally(() => {
      if (pendingChatPromise === task) pendingChatPromise = null;
    });
  });

  if (retryFailedBtn) retryFailedBtn.addEventListener("click", retryFailed);

  refreshBtn.addEventListener("click", () => {
    loadTargets();
  });

  if (themesEl) {
    themesEl.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (button) chooseTheme(button);
    });
    themesEl.addEventListener("keydown", (event) => {
      if (
        event.key !== "ArrowLeft" &&
        event.key !== "ArrowRight" &&
        event.key !== "ArrowUp" &&
        event.key !== "ArrowDown"
      ) {
        return;
      }
      const buttons = [...themesEl.querySelectorAll("button")];
      if (!buttons.length) return;
      event.preventDefault();
      const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : -1;
      const current = buttons.indexOf(document.activeElement);
      const index = current < 0
        ? (step > 0 ? 0 : buttons.length - 1)
        : (current + step + buttons.length) % buttons.length;
      const next = buttons[index];
      next.focus();
      chooseTheme(next);
    });
  }

  pickBtn.addEventListener("click", async () => {
    try {
      const paths = await invoke("plugin:dialog|open", {
        options: { multiple: true, title: "Send to Telegram" },
      });
      if (Array.isArray(paths)) handleDrop(paths);
    } catch (error) {
      addRow("file picker", errorText(error), "error");
    }
  });

  sendCodeBtn.addEventListener("click", sendCode);
  signInBtn.addEventListener("click", signIn);
  confirmPasswordBtn.addEventListener("click", confirmPassword);
  loginCancelBtn.addEventListener("click", () => closeLogin());

  for (const input of [phoneInput, codeInput, passwordInput]) {
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      const step = input.closest(".step");
      if (!step || step.hidden) return;
      if (step.dataset.step === "1") sendCodeBtn.click();
      else if (step.dataset.step === "2") signInBtn.click();
      else confirmPasswordBtn.click();
    });
  }

  settingsToggleBtn.addEventListener("click", () => openSettings(settingsToggleBtn));
  settingsCloseBtn.addEventListener("click", () => closeSettings());
  saveApiBtn.addEventListener("click", saveApi);
  for (const input of [apiIdInput, apiHashInput]) {
    input.addEventListener("input", () => setSettingsSaved(""));
  }
  if (checkBtn) checkBtn.addEventListener("click", runChecks);

  return bindHotState();
}

/* ---------- boot ---------- */

async function boot() {
  wireChrome();
  setBanner("preparing runtime…", false, "boot");
  renderPlaceholder();
  accountCombobox = enhanceSelect(accountSelect);
  chatCombobox = enhanceSelect(chatSelect);

  try {
    const prepared = await invoke("prepare");
    runtime = (prepared && prepared.runtime) || {};
    appState = (prepared && prepared.state) || appState;
  } catch (error) {
    const msg = errorText(error);
    runtime = { ok: false, error: msg };
    setBanner(msg, true, "runtime");
    addRow("runtime", msg, "error");
  }

  renderAccounts();
  renderRetry();
  renderSettingsFields();
  renderRuntimeInfo();

  if (runtime.ok === false) {
    setBanner(runtime.error || "runtime unavailable", true, "runtime");
  } else if (!Number(appState.api_id) || !appState.api_hash) {
    setBanner("Add api_id and api_hash in settings to log in.", false, "credentials");
  } else if (runtime.error) {
    setBanner(runtime.error, false, "runtime-advisory");
  } else {
    clearBanner("boot");
  }

  await wire();

  const needsCredentials = !Number(appState.api_id) || !appState.api_hash;
  if (needsCredentials) {
    openSettings();
    return;
  }

  if (runtime.ok === false) {
    const saved = currentChat();
    if (saved) renderSavedTarget(saved);
    return;
  }

  if (!accounts().length) {
    openLogin();
    return;
  }

  const saved = currentChat();
  if (saved) renderSavedTarget(saved);
  else renderPlaceholder("— loading recipients —");
  await loadTargets();
}

boot();
