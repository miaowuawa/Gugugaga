(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const view = $("#view");
  const dialogRoot = $("#dialog-root");
  const toastRegion = $("#toast-region");

  const ROUTES = {
    overview: { title: "概览", subtitle: "运行状态与最近任务" },
    accounts: { title: "账号", subtitle: "登录态、购买人与地址" },
    configs: { title: "任务配置", subtitle: "商品与抢票策略" },
    tasks: { title: "运行任务", subtitle: "实时监控与订单详情" },
    tools: { title: "工具", subtitle: "拉题、代理与通知测试" },
    settings: { title: "设置", subtitle: "全局参数与 WebUI" },
  };

  const state = {
    authenticated: false,
    csrf: "",
    version: "",
    webui: null,
    route: "overview",
    accounts: [],
    configs: [],
    tasks: [],
    active: 0,
    renderId: 0,
    taskTimer: null,
    taskLoading: false,
    dialogs: [],
  };

  class ApiError extends Error {
    constructor(message, status = 0, data = null) {
      super(message || "请求失败");
      this.name = "ApiError";
      this.status = status;
      this.data = data;
    }
  }

  /** 安全 DOM 构造：所有字符串均作为文本节点，绝不拼接为 HTML。 */
  function h(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = String(value);
      else if (key === "text") node.textContent = String(value);
      else if (key === "value") node.value = String(value);
      else if (key === "checked") node.checked = Boolean(value);
      else if (key === "disabled") node.disabled = Boolean(value);
      else if (key === "selected") node.selected = Boolean(value);
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (key in node && ["id", "type", "name", "min", "max", "step", "placeholder", "title", "href", "target", "rel", "autocomplete", "inputmode", "rows", "colSpan"].includes(key)) {
        node[key] = value;
      } else node.setAttribute(key, String(value));
    }
    appendChildren(node, children);
    return node;
  }

  function appendChildren(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child === undefined || child === null || child === false || child === true) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function setText(node, value) {
    node.textContent = value === undefined || value === null || value === "" ? "—" : String(value);
    return node;
  }

  function str(value, fallback = "") {
    return value === undefined || value === null ? fallback : String(value);
  }

  function num(value, fallback = 0) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function bool(value) {
    return value === true || value === 1 || value === "1" || value === "true";
  }

  function list(value) {
    return Array.isArray(value) ? value : [];
  }

  function formatNumber(value) {
    return new Intl.NumberFormat("zh-CN").format(num(value, 0));
  }

  function formatDate(value) {
    if (value === undefined || value === null || value === "" || value === 0 || value === "0") return "—";
    if (typeof value === "string" && !/^\d+(\.\d+)?$/.test(value)) return value.replace("T", " ").replace(/Z$/, "");
    let timestamp = Number(value);
    if (!Number.isFinite(timestamp) || timestamp <= 0) return str(value, "—");
    if (timestamp > 10000000000) timestamp /= 1000;
    return new Date(timestamp * 1000).toLocaleString("zh-CN", { hour12: false });
  }

  function localMinute(date = new Date()) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function toLocalInput(value) {
    const timestamp = parseTimestamp(value);
    if (!timestamp) return "";
    const date = new Date(timestamp * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function parseTimestamp(value) {
    if (value === undefined || value === null || value === "" || value === 0 || value === "0") return 0;
    if (typeof value === "number" || /^\d+(\.\d+)?$/.test(String(value).trim())) {
      let result = Number(value);
      if (!Number.isFinite(result) || result <= 0) return 0;
      if (result > 10000000000) result /= 1000;
      return Math.floor(result);
    }
    const normalized = String(value).trim().replace("/", "-");
    const parsed = new Date(normalized.includes("T") ? normalized : normalized.replace(" ", "T"));
    const milliseconds = parsed.getTime();
    return Number.isFinite(milliseconds) && milliseconds > 0 ? Math.floor(milliseconds / 1000) : 0;
  }

  function extractGoodsId(raw) {
    const value = String(raw || "").trim();
    if (!value) return "";
    if (/^\d+$/.test(value)) return value;
    try {
      const url = new URL(value, window.location.origin);
      for (const key of ["goods_id", "goodsId", "goodsid", "id"]) {
        const found = url.searchParams.get(key);
        if (found && /^\d+$/.test(found)) return found;
      }
    } catch (_) {
      // 非标准分享文本继续使用正则提取。
    }
    const patterns = [
      /[?&](?:goods_id|goodsId|goodsid|id)=(\d+)/i,
      /(?:goods(?:_id)?|detail)[\/:_-](\d+)/i,
      /goods_id\D+(\d+)/i,
    ];
    for (const pattern of patterns) {
      const match = value.match(pattern);
      if (match) return match[1];
    }
    return "";
  }

  function safeUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(String(value), window.location.origin);
      if (url.protocol !== "https:" && url.protocol !== "http:") return null;
      return url.href;
    } catch (_) {
      return null;
    }
  }

  function errorMessage(error) {
    return error instanceof Error ? error.message : String(error || "未知错误");
  }

  async function api(path, options = {}) {
    const method = options.method || (options.body === undefined ? "GET" : "POST");
    const exempt = path === "/api/session" || path === "/api/login";
    const headers = { Accept: "application/json", ...(options.headers || {}) };
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (!exempt) headers["X-CSRF-Token"] = state.csrf;
    let response;
    try {
      response = await fetch(path, {
        method,
        headers,
        credentials: "same-origin",
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal: options.signal,
      });
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      updateServiceStatus(false);
      throw new ApiError("无法连接 Web 服务，请检查服务是否仍在运行");
    }
    const raw = await response.text();
    let payload = null;
    try {
      payload = raw ? JSON.parse(raw) : null;
    } catch (_) {
      throw new ApiError(`服务返回了无效响应（HTTP ${response.status}）`, response.status, raw);
    }
    if (response.status === 401 && !exempt) {
      handleUnauthorized();
      throw new ApiError("登录已失效，请重新登录", 401, payload);
    }
    if (!response.ok || !payload || payload.ok !== true) {
      const message = payload && payload.error && payload.error.message
        ? payload.error.message
        : `请求失败（HTTP ${response.status}）`;
      throw new ApiError(message, response.status, payload);
    }
    updateServiceStatus(true);
    return payload.data;
  }

  function toast(message, type = "info", duration = 5000) {
    const item = h("div", { class: `toast toast-${type}`, role: type === "error" ? "alert" : "status" });
    const marker = h("span", { class: "toast-marker", "aria-hidden": "true" }, type === "success" ? "✓" : type === "error" ? "!" : type === "warning" ? "!" : "i");
    const text = h("span", { class: "toast-message" }, String(message || "操作完成"));
    const close = h("button", { class: "toast-close", type: "button", "aria-label": "关闭提示" }, "×");
    item.append(marker, text, close);
    toastRegion.append(item);
    requestAnimationFrame(() => item.classList.add("show"));
    let removed = false;
    const remove = () => {
      if (removed) return;
      removed = true;
      item.classList.remove("show");
      setTimeout(() => item.remove(), 180);
    };
    close.addEventListener("click", remove);
    setTimeout(remove, type === "error" ? Math.max(duration, 8000) : duration);
    return remove;
  }

  async function withBusy(button, task, busyLabel = "处理中…") {
    if (!button || button.disabled) return undefined;
    const oldLabel = button.textContent;
    const oldDisabled = button.disabled;
    button.disabled = true;
    button.classList.add("is-loading");
    button.setAttribute("aria-busy", "true");
    button.textContent = busyLabel;
    try {
      return await task();
    } finally {
      button.disabled = oldDisabled;
      button.classList.remove("is-loading");
      button.removeAttribute("aria-busy");
      button.textContent = oldLabel;
    }
  }

  function openDialog(options = {}) {
    const previousFocus = document.activeElement;
    const overlay = h("div", { class: `dialog-overlay${options.drawer ? " drawer-overlay" : ""}` });
    const panel = h("section", {
      class: `dialog-panel ${options.size ? `dialog-${options.size}` : ""}${options.drawer ? " dialog-drawer" : ""}`,
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": `dialog-title-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    });
    const title = h("h2", { id: panel.getAttribute("aria-labelledby") }, options.title || "详情");
    const subtitle = options.subtitle ? h("p", { class: "dialog-subtitle" }, options.subtitle) : null;
    const closeButton = h("button", { class: "icon-button dialog-close", type: "button", "aria-label": "关闭" }, "×");
    const head = h("header", { class: "dialog-header" }, h("div", {}, title, subtitle), closeButton);
    const body = h("div", { class: "dialog-body" });
    const footer = h("footer", { class: "dialog-footer" });
    panel.append(head, body, footer);
    overlay.append(panel);
    dialogRoot.append(overlay);
    document.body.classList.add("dialog-open");
    let closed = false;
    const apiObject = { overlay, panel, head, body, footer, close: null };
    const close = (reason = "close") => {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", keydown, true);
      overlay.classList.remove("visible");
      setTimeout(() => overlay.remove(), 150);
      state.dialogs = state.dialogs.filter((item) => item !== apiObject);
      if (!state.dialogs.length) document.body.classList.remove("dialog-open");
      if (previousFocus && previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
      if (typeof options.onClose === "function") options.onClose(reason);
    };
    apiObject.close = close;
    closeButton.addEventListener("click", () => close("button"));
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay && !options.persistent) close("backdrop");
    });
    const keydown = (event) => {
      if (state.dialogs[state.dialogs.length - 1] !== apiObject) return;
      if (event.key === "Escape" && !options.persistent) {
        event.preventDefault();
        close("escape");
      } else if (event.key === "Tab") {
        const focusable = $$('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex="0"]', panel)
          .filter((element) => element.offsetParent !== null);
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", keydown, true);
    state.dialogs.push(apiObject);
    requestAnimationFrame(() => overlay.classList.add("visible"));
    setTimeout(() => {
      const focusTarget = $("[autofocus]", panel) || $("input, select, textarea, button", body) || closeButton;
      focusTarget.focus({ preventScroll: true });
    }, 30);
    return apiObject;
  }

  function confirmDialog(options = {}) {
    return new Promise((resolve) => {
      let settled = false;
      const dialog = openDialog({
        title: options.title || "确认操作",
        size: "sm",
        onClose: () => {
          if (!settled) {
            settled = true;
            resolve(false);
          }
        },
      });
      dialog.body.append(h("p", { class: "confirm-message" }, options.message || "确定继续吗？"));
      if (options.detail) dialog.body.append(h("p", { class: "muted confirm-detail" }, options.detail));
      const cancel = h("button", { class: "btn btn-secondary", type: "button" }, options.cancelText || "取消");
      const confirm = h("button", { class: `btn ${options.danger ? "btn-danger" : "btn-primary"}`, type: "button" }, options.confirmText || "确认");
      cancel.addEventListener("click", () => dialog.close("cancel"));
      confirm.addEventListener("click", () => {
        if (settled) return;
        settled = true;
        resolve(true);
        dialog.close("confirm");
      });
      dialog.footer.append(cancel, confirm);
    });
  }

  function loadingState(message = "正在加载…") {
    return h("div", { class: "loading-state", role: "status" },
      h("span", { class: "spinner", "aria-hidden": "true" }),
      h("span", {}, message));
  }

  function emptyState(title, description, action = null) {
    return h("div", { class: "empty-state" },
      h("div", { class: "empty-icon", "aria-hidden": "true" }, "◇"),
      h("h3", {}, title),
      h("p", {}, description),
      action);
  }

  function errorState(error, retry) {
    return h("div", { class: "empty-state error-state", role: "alert" },
      h("div", { class: "empty-icon", "aria-hidden": "true" }, "!"),
      h("h3", {}, "加载失败"),
      h("p", {}, errorMessage(error)),
      retry ? h("button", { class: "btn btn-secondary", type: "button", onclick: retry }, "重新加载") : null);
  }

  function pageIntro(title, description, ...actions) {
    return h("div", { class: "page-intro" },
      h("div", {}, h("h2", {}, title), h("p", {}, description)),
      actions.length ? h("div", { class: "page-actions" }, actions) : null);
  }

  function card(title = "", subtitle = "", ...actions) {
    const body = h("div", { class: "card-body" });
    const element = h("section", { class: "card" },
      title || subtitle || actions.length ? h("header", { class: "card-header" },
        h("div", {}, title ? h("h3", {}, title) : null, subtitle ? h("p", {}, subtitle) : null),
        actions.length ? h("div", { class: "card-actions" }, actions) : null) : null,
      body);
    return { element, body };
  }

  function field(label, control, hint = "", required = false) {
    return h("label", { class: "field" },
      h("span", { class: "field-label" }, label, required ? h("span", { class: "required" }, " *") : null),
      control,
      hint ? h("span", { class: "field-hint" }, hint) : null);
  }

  function input(attrs = {}) {
    return h("input", { class: `input${attrs.class ? ` ${attrs.class}` : ""}`, ...attrs });
  }

  function select(attrs = {}, options = []) {
    const control = h("select", { class: `select${attrs.class ? ` ${attrs.class}` : ""}`, ...attrs });
    for (const option of options) {
      if (Array.isArray(option)) control.append(h("option", { value: option[0] }, option[1]));
      else control.append(h("option", { value: option.value, disabled: option.disabled }, option.label));
    }
    if (attrs.value !== undefined) control.value = String(attrs.value);
    return control;
  }

  function checkbox(label, checked = false, onchange = null, hint = "") {
    const control = input({ type: "checkbox", checked, onchange });
    return h("label", { class: "check-field" }, control, h("span", {}, h("strong", {}, label), hint ? h("small", {}, hint) : null));
  }

  function badge(text, tone = "neutral") {
    return h("span", { class: `badge badge-${tone}` }, text);
  }

  function definition(items, className = "definition-grid") {
    const grid = h("dl", { class: className });
    for (const [label, value] of items) {
      grid.append(h("div", {}, h("dt", {}, label), value instanceof Node ? h("dd", {}, value) : h("dd", { text: value })));
    }
    return grid;
  }

  function resultDialog(title, data) {
    const dialog = openDialog({ title, size: "md" });
    if (data && typeof data === "object" && (data.message || data.msg)) {
      dialog.body.append(h("p", { class: "notice notice-success" }, data.message || data.msg));
    }
    dialog.body.append(h("pre", { class: "code-block", text: JSON.stringify(data === undefined ? null : data, null, 2) }));
    dialog.footer.append(h("button", { class: "btn btn-primary", type: "button", onclick: () => dialog.close() }, "完成"));
  }

  function updateServiceStatus(connected) {
    const element = $("#web-status");
    if (!element) return;
    element.classList.toggle("status-offline", !connected);
    const text = $("span:last-child", element);
    if (text) text.textContent = connected ? "Web 服务已连接" : "Web 服务连接异常";
  }

  function updateActiveCount(active) {
    state.active = num(active, 0);
    $("#active-count").textContent = String(state.active);
    const navCount = $("#nav-active-count");
    navCount.textContent = String(state.active);
    navCount.classList.toggle("hidden", state.active <= 0);
  }

  function setSidebar(open) {
    $("#sidebar").classList.toggle("open", open);
    $("#sidebar-backdrop").classList.toggle("hidden", !open);
    $("#menu-button").setAttribute("aria-expanded", String(open));
  }

  function handleUnauthorized() {
    state.authenticated = false;
    state.csrf = "";
    stopTaskPolling();
    for (const dialog of [...state.dialogs]) dialog.close("unauthorized");
    $("#app").classList.add("hidden");
    $("#boot-screen").classList.add("hidden");
    $("#login-screen").classList.remove("hidden");
    $("#login-password").value = "";
    $("#login-error").classList.add("hidden");
    setTimeout(() => $("#login-password").focus(), 30);
  }

  async function initializeSession() {
    $("#boot-screen").classList.remove("hidden");
    $("#login-screen").classList.add("hidden");
    $("#app").classList.add("hidden");
    try {
      const data = await api("/api/session");
      state.version = str(data.version, "");
      state.webui = data.webui || null;
      state.csrf = str(data.csrf, "");
      $("#version-label").textContent = state.version ? `版本 ${state.version}` : "本地版本";
      if (!data.authenticated) {
        state.authenticated = false;
        $("#boot-screen").classList.add("hidden");
        $("#login-screen").classList.remove("hidden");
        const passwordInput = $("#login-password");
        passwordInput.disabled = data.password_required === false;
        $("#login-submit").disabled = data.password_required === false;
        if (data.password_required === false) {
          $("#login-error").textContent = "服务未启用访问密码，但当前会话未认证，请检查后端配置。";
          $("#login-error").classList.remove("hidden");
        }
        passwordInput.focus();
        return;
      }
      state.authenticated = true;
      $("#boot-screen").classList.add("hidden");
      $("#app").classList.remove("hidden");
      updateServiceStatus(true);
      renderRoute();
      startTaskPolling();
    } catch (error) {
      $("#boot-screen").classList.remove("hidden");
      clear($("#boot-screen")).append(
        h("div", { class: "boot-mark", "aria-hidden": "true" }, "Q"),
        h("div", { class: "empty-icon", "aria-hidden": "true" }, "!"),
        h("p", {}, errorMessage(error)),
        h("button", { class: "btn btn-secondary", type: "button", onclick: initializeSession }, "重新连接"),
      );
    }
  }

  function currentRoute() {
    const route = window.location.hash.replace(/^#\/?/, "").split("?")[0];
    return ROUTES[route] ? route : "overview";
  }

  function navigate(route) {
    if (!ROUTES[route]) return;
    if (currentRoute() === route) {
      state.route = route;
      renderRoute();
    } else window.location.hash = `/${route}`;
  }

  function renderRoute() {
    if (!state.authenticated) return;
    state.route = currentRoute();
    state.renderId += 1;
    const route = ROUTES[state.route];
    $("#page-title").textContent = route.title;
    $("#route-kicker").textContent = route.subtitle;
    document.title = `${route.title} · 奇谷米控制台`;
    $$(".nav-item[data-route]").forEach((item) => {
      const active = item.dataset.route === state.route;
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
    setSidebar(false);
    clear(view);
    const renderers = {
      overview: renderOverview,
      accounts: renderAccounts,
      configs: renderConfigs,
      tasks: renderTasks,
      tools: renderTools,
      settings: renderSettings,
    };
    renderers[state.route](state.renderId);
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  // ---------------------------------------------------------------------------
  // 概览
  // ---------------------------------------------------------------------------

  async function renderOverview(renderId) {
    view.append(loadingState("正在汇总控制台数据…"));
    try {
      const data = await api("/api/overview");
      if (renderId !== state.renderId || state.route !== "overview") return;
      clear(view);
      state.webui = data.webui || state.webui;
      updateActiveCount(data.active_tasks);
      const accountCount = Array.isArray(data.accounts) ? data.accounts.length : num(data.accounts, 0);
      const configCount = Array.isArray(data.configs) ? data.configs.length : num(data.configs, 0);
      const stats = h("div", { class: "stats-grid" },
        statCard("账号总数", accountCount, "已保存的本地账号", "accounts", "ACC"),
        statCard("任务配置", configCount, "可复用的抢票方案", "configs", "CFG"),
        statCard("活动任务", data.active_tasks, "当前正在执行", "tasks", "RUN", true),
        statCard("累计任务", data.total_tasks, "当前服务任务记录", "tasks", "ALL"),
      );
      const quick = card("快捷操作", "从常用流程快速开始");
      quick.element.classList.add("quick-card");
      const quickGrid = h("div", { class: "quick-grid" },
        quickAction("＋", "新建任务配置", "读取商品并配置抢票策略", () => openConfigWizard()),
        quickAction("▶", "启动任务", "选择配置与一个或多个账号", () => openStartWizard()),
        quickAction("◎", "检查账号", "验证全部账号登录状态", checkAllAccounts),
      );
      quick.body.append(quickGrid);
      const recent = card("最近任务", "最新运行状态与结果", h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => navigate("tasks") }, "查看全部 →"));
      const recentTasks = list(data.recent_tasks);
      recent.body.append(recentTasks.length
        ? h("div", { class: "task-list compact" }, recentTasks.map((task) => taskRow(task, true)))
        : emptyState("还没有任务", "创建任务配置并选择账号后，即可在这里查看运行状态。", h("button", { class: "btn btn-primary", type: "button", onclick: () => openConfigWizard() }, "创建第一个配置")));
      const bottomGrid = h("div", { class: "overview-grid" }, quick.element, recent.element);
      view.append(
        pageIntro("运行概览", "掌握账号、配置与抢票任务的实时状态。",
          h("button", { class: "btn btn-secondary", type: "button", onclick: () => renderRoute() }, "↻ 刷新"),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => openStartWizard() }, "▶ 启动任务")),
        stats,
        bottomGrid,
        webServiceCard(data.webui || {}),
      );
    } catch (error) {
      if (renderId !== state.renderId || error.status === 401) return;
      clear(view).append(errorState(error, renderRoute));
    }
  }

  function statCard(label, value, description, route, code, accent = false) {
    return h("button", { class: `stat-card${accent ? " stat-accent" : ""}`, type: "button", onclick: () => navigate(route) },
      h("span", { class: "stat-top" }, h("span", {}, label), h("span", { class: "stat-code" }, code)),
      h("strong", { class: "stat-value" }, formatNumber(value)),
      h("span", { class: "stat-description" }, description),
      h("span", { class: "stat-line", "aria-hidden": "true" }));
  }

  function quickAction(icon, title, description, handler) {
    return h("button", { class: "quick-action", type: "button", onclick: handler },
      h("span", { class: "quick-icon" }, icon),
      h("span", {}, h("strong", {}, title), h("small", {}, description)),
      h("span", { class: "quick-arrow" }, "→"));
  }

  function webServiceCard(webui) {
    const section = card("Web 服务", "当前本地 WebUI 连接信息");
    const url = safeUrl(webui.url);
    section.body.append(definition([
      ["运行状态", badge(webui.running === false ? "未运行" : "运行中", webui.running === false ? "danger" : "success")],
      ["监听地址", `${str(webui.host, "—")}:${str(webui.port, "—")}`],
      ["访问地址", url ? h("a", { class: "text-link", href: url, target: "_blank", rel: "noopener noreferrer" }, url) : str(webui.url, "—")],
      ["访问密码", webui.password_configured ? "已配置" : "未配置"],
    ]));
    if (webui.last_error) section.body.append(h("p", { class: "notice notice-error" }, webui.last_error));
    section.element.classList.add("service-card");
    return section.element;
  }

  // ---------------------------------------------------------------------------
  // 账号与账号详情
  // ---------------------------------------------------------------------------

  function renderAccounts(renderId) {
    view.append(
      pageIntro("账号管理", "维护登录账号，以及各账号独立的实名购买人和收货地址。",
        h("button", { class: "btn btn-secondary", type: "button", onclick: checkAllAccounts }, "检查全部"),
        h("button", { class: "btn btn-primary", type: "button", onclick: openLoginWizard }, "＋ 添加账号")),
      h("div", { class: "notice notice-info" }, "账号凭据仅由本地后端保存。登录状态失效时，请重新登录对应账号。"),
    );
    const container = h("div", { id: "accounts-container" }, loadingState("正在读取账号…"));
    view.append(container, h("div", { class: "danger-zone" },
      h("div", {}, h("h3", {}, "清空全部账号"), h("p", {}, "删除本地全部账号及登录环境。此操作需要分钟级时间确认。")),
      h("button", { class: "btn btn-danger-outline", type: "button", onclick: clearAccounts }, "清空账号")));
    loadAccounts(renderId, container);
  }

  async function loadAccounts(renderId = state.renderId, container = $("#accounts-container")) {
    if (!container) return;
    try {
      const data = await api("/api/accounts");
      state.accounts = list(data.accounts);
      if (!container.isConnected || (state.route === "accounts" && renderId !== state.renderId)) return;
      renderAccountList(container);
    } catch (error) {
      if (error.status !== 401 && container.isConnected) clear(container).append(errorState(error, () => loadAccounts(state.renderId, container)));
    }
  }

  function renderAccountList(container) {
    clear(container);
    if (!state.accounts.length) {
      container.append(emptyState("尚未添加账号", "通过短信验证码或密码登录一个奇谷米账号。", h("button", { class: "btn btn-primary", type: "button", onclick: openLoginWizard }, "＋ 添加账号")));
      return;
    }
    const grid = h("div", { class: "account-grid" });
    for (const account of state.accounts) {
      const loggedIn = bool(account.logged_in);
      const phone = str(account.phone);
      const cardElement = h("article", { class: "account-card" },
        h("div", { class: "account-card-header" },
          h("div", { class: "avatar", "aria-hidden": "true" }, (str(account.nickname, phone) || "账").slice(0, 1).toUpperCase()),
          h("div", { class: "account-identity" }, h("h3", {}, str(account.nickname, "未设置昵称")), h("span", {}, phone)),
          badge(loggedIn ? "已登录" : "未登录", loggedIn ? "success" : "warning")),
        definition([
          ["UID", str(account.uid, "—")],
          ["区号", str(account.region, "86")],
          ["设备", account.device_type === "tablet" ? "平板" : "手机"],
          ["最近检查", formatDate(account.last_check)],
        ], "account-meta"),
        account.status ? h("p", { class: "account-status-message" }, account.status) : null,
        h("div", { class: "account-actions" },
          h("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: (event) => checkAccount(phone, event.currentTarget) }, "检查"),
          h("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: () => openAccountDrawer(account) }, "购买人 / 地址"),
          h("button", { class: "btn btn-ghost-danger btn-sm", type: "button", onclick: () => deleteAccount(account) }, "删除")),
      );
      grid.append(cardElement);
    }
    container.append(grid);
  }

  function openLoginWizard() {
    const dialog = openDialog({ title: "添加账号", subtitle: "使用短信验证码或账号密码登录", size: "md" });
    let mode = "sms";
    let codeSent = false;
    const phone = input({ type: "tel", inputmode: "tel", autocomplete: "tel", required: true, placeholder: "请输入手机号", autofocus: true });
    const region = input({ type: "text", value: "86", required: true, inputmode: "numeric" });
    const device = select({}, [["phone", "手机"], ["tablet", "平板"]]);
    const code = input({ type: "text", inputmode: "numeric", autocomplete: "one-time-code", placeholder: "收到验证码后输入", disabled: true });
    const password = input({ type: "password", autocomplete: "current-password", placeholder: "请输入账号密码" });
    const smsTab = h("button", { class: "tab-button active", type: "button" }, "短信登录");
    const passwordTab = h("button", { class: "tab-button", type: "button" }, "密码登录");
    const smsFields = h("div", { class: "login-mode-fields" });
    const passwordFields = h("div", { class: "login-mode-fields hidden" }, field("账号密码", password, "密码仅提交给本地后端，用于账号登录。", true));
    const sendButton = h("button", { class: "btn btn-secondary", type: "button" }, "发送验证码");
    smsFields.append(field("短信验证码", h("div", { class: "input-group" }, code, sendButton), "先发送验证码，再完成登录。"));
    const error = h("p", { class: "form-error hidden", role: "alert" });
    const form = h("form", { id: `account-login-form-${Date.now()}`, class: "stack-form", novalidate: true },
      h("div", { class: "tabs", role: "tablist" }, smsTab, passwordTab),
      h("div", { class: "form-grid form-grid-2" }, field("手机号", phone, "", true), field("国家 / 地区区号", region, "中国大陆默认 86", true)),
      field("模拟设备类型", device, "每个账号使用独立设备指纹。"),
      smsFields,
      passwordFields,
      error);
    const submit = h("button", { class: "btn btn-primary", type: "submit", form: form.id }, "登录账号");
    dialog.body.append(form);
    dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"), submit);

    const showError = (message) => {
      error.textContent = message;
      error.classList.remove("hidden");
    };
    const switchMode = (next) => {
      mode = next;
      error.classList.add("hidden");
      smsTab.classList.toggle("active", mode === "sms");
      passwordTab.classList.toggle("active", mode === "password");
      smsTab.setAttribute("aria-selected", String(mode === "sms"));
      passwordTab.setAttribute("aria-selected", String(mode === "password"));
      smsFields.classList.toggle("hidden", mode !== "sms");
      passwordFields.classList.toggle("hidden", mode !== "password");
      submit.textContent = mode === "sms" ? "验证码登录" : "密码登录";
    };
    smsTab.addEventListener("click", () => switchMode("sms"));
    passwordTab.addEventListener("click", () => switchMode("password"));
    const credentials = () => ({ phone: phone.value.trim(), region: region.value.trim(), device_type: device.value });
    const validatePhone = () => {
      if (!phone.value.trim() || !region.value.trim()) {
        showError("请填写手机号和区号");
        return false;
      }
      return true;
    };
    sendButton.addEventListener("click", () => {
      if (!validatePhone()) return;
      withBusy(sendButton, async () => {
        try {
          await api("/api/accounts/sms/send", { body: credentials() });
          codeSent = true;
          code.disabled = false;
          code.focus();
          error.classList.add("hidden");
          toast("验证码已发送，请查收短信", "success");
        } catch (requestError) {
          showError(errorMessage(requestError));
        }
      }, "发送中…");
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!validatePhone()) return;
      if (mode === "sms" && !codeSent) return showError("请先发送短信验证码");
      if (mode === "sms" && !code.value.trim()) return showError("请输入短信验证码");
      if (mode === "password" && !password.value) return showError("请输入账号密码");
      withBusy(submit, async () => {
        try {
          const base = credentials();
          if (mode === "sms") {
            await api("/api/accounts/sms/login", { body: { phone: base.phone, code: code.value.trim() } });
          } else {
            await api("/api/accounts/password/login", { body: { ...base, password: password.value } });
          }
          toast(`账号 ${base.phone} 登录成功`, "success");
          dialog.close();
          await loadAccounts();
        } catch (requestError) {
          showError(errorMessage(requestError));
        }
      }, "登录中…");
    });
  }

  async function checkAccount(phone, button) {
    return withBusy(button, async () => {
      try {
        const data = await api("/api/accounts/check", { body: { phone } });
        showCheckResults(data);
        await loadAccounts();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    }, "检查中…");
  }

  async function checkAllAccounts() {
    if (!state.accounts.length && state.route === "accounts") {
      toast("暂无可检查的账号", "info");
      return;
    }
    try {
      const data = await api("/api/accounts/check", { body: {} });
      showCheckResults(data);
      if (state.route === "accounts") await loadAccounts();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function showCheckResults(data) {
    const results = list(data && data.results);
    const dialog = openDialog({ title: "账号检查结果", size: "sm" });
    if (!results.length) dialog.body.append(emptyState("没有检查结果", "后端未返回账号检查记录。"));
    else {
      const resultList = h("div", { class: "result-list" });
      results.forEach((result) => resultList.append(h("div", { class: "result-item" },
        h("strong", {}, str(result.phone, "未知账号")),
        h("span", {}, str(result.message, "检查完成")))));
      dialog.body.append(resultList);
    }
    dialog.footer.append(h("button", { class: "btn btn-primary", type: "button", onclick: () => dialog.close() }, "完成"));
  }

  async function deleteAccount(account) {
    const confirmed = await confirmDialog({
      title: "删除账号",
      message: `确定删除账号 ${str(account.phone)} 吗？`,
      detail: "将删除该账号的本地登录态与设备环境，购买人和地址的云端数据不会因此删除。",
      confirmText: "删除账号",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api("/api/accounts/delete", { body: { phone: str(account.phone) } });
      toast("账号已删除", "success");
      await loadAccounts();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function clearAccounts() {
    const expected = localMinute();
    const confirmation = input({ type: "text", autocomplete: "off", placeholder: expected, required: true });
    const error = h("p", { class: "form-error hidden", role: "alert" });
    const dialog = openDialog({ title: "清空全部账号", size: "sm" });
    dialog.body.append(
      h("p", { class: "notice notice-warning" }, "此操作会删除全部本地账号，且无法撤销。"),
      h("p", { class: "muted" }, "请输入当前本地分钟（格式 YYYY-MM-DD HH:MM）以确认："),
      h("div", { class: "confirmation-token", text: expected }),
      field("时间确认", confirmation, "确认值按打开此窗口时的本地分钟生成。", true),
      error,
    );
    const submit = h("button", { class: "btn btn-danger", type: "button" }, "永久清空");
    submit.addEventListener("click", () => withBusy(submit, async () => {
      if (confirmation.value.trim() !== expected) {
        error.textContent = "时间确认不匹配，请完整输入上方显示的本地分钟";
        error.classList.remove("hidden");
        return;
      }
      try {
        await api("/api/accounts/clear", { body: { confirmation: confirmation.value.trim() } });
        toast("全部账号已清空", "success");
        dialog.close();
        await loadAccounts();
      } catch (requestError) {
        error.textContent = errorMessage(requestError);
        error.classList.remove("hidden");
      }
    }, "清空中…"));
    dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"), submit);
  }

  function openAccountDrawer(account) {
    const phone = str(account.phone);
    const dialog = openDialog({ title: str(account.nickname, phone), subtitle: `${phone} · 账号资料`, drawer: true });
    const buyersTab = h("button", { class: "tab-button active", type: "button" }, "实名购买人");
    const addressesTab = h("button", { class: "tab-button", type: "button" }, "收货地址");
    const content = h("div", { class: "drawer-content" });
    dialog.body.append(h("div", { class: "tabs", role: "tablist" }, buyersTab, addressesTab), content);
    dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "关闭"));
    const switchTab = (tab) => {
      buyersTab.classList.toggle("active", tab === "buyers");
      addressesTab.classList.toggle("active", tab === "addresses");
      buyersTab.setAttribute("aria-selected", String(tab === "buyers"));
      addressesTab.setAttribute("aria-selected", String(tab === "addresses"));
      if (tab === "buyers") loadBuyers();
      else loadAddresses();
    };
    buyersTab.addEventListener("click", () => switchTab("buyers"));
    addressesTab.addEventListener("click", () => switchTab("addresses"));

    async function loadBuyers(goodsId = "") {
      clear(content).append(loadingState("正在读取购买人…"));
      try {
        const body = { phone };
        if (goodsId) body.goods_id = goodsId;
        const data = await api("/api/buyers/list", { body });
        if (!content.isConnected) return;
        clear(content);
        const goodsInput = input({ type: "text", value: goodsId, placeholder: "可选：商品 ID 或分享链接", inputmode: "numeric" });
        const filterButton = h("button", { class: "btn btn-secondary btn-sm", type: "button" }, "按商品刷新");
        filterButton.addEventListener("click", () => {
          const raw = goodsInput.value.trim();
          const id = raw ? extractGoodsId(raw) : "";
          if (raw && !id) return toast("无法识别商品 ID，请检查输入", "warning");
          loadBuyers(id);
        });
        content.append(
          h("div", { class: "drawer-toolbar" },
            h("div", { class: "input-group grow" }, goodsInput, filterButton),
            h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => openBuyerForm(phone, null, () => loadBuyers(goodsId)) }, "＋ 新增")),
          h("p", { class: "muted" }, `共 ${list(data.buyers).length} 位购买人 · 本商品限购 ${str(data.buyer_limit, "未指定")} 位`),
        );
        const buyers = list(data.buyers);
        if (!buyers.length) {
          content.append(emptyState("暂无购买人", "新增实名购买人后，可在启动实名商品任务时选择。"));
          return;
        }
        const items = h("div", { class: "drawer-list" });
        buyers.forEach((buyer) => {
          const id = buyer.buyer_id ?? buyer.id;
          items.append(h("article", { class: "drawer-list-item" },
            h("div", { class: "drawer-item-main" },
              h("div", {}, h("strong", {}, str(buyer.reg_real_name ?? buyer.name, "未命名")), badge(regTypeName(buyer.reg_type), "info")),
              h("p", {}, `ID ${str(id, "—")}${buyer.reg_id ? ` · ${buyer.reg_id}` : ""}`)),
            h("div", { class: "drawer-item-actions" },
              h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openBuyerForm(phone, buyer, () => loadBuyers(goodsId)) }, "编辑"),
              h("button", { class: "btn btn-ghost-danger btn-sm", type: "button", onclick: () => deleteBuyer(phone, id, buyer, () => loadBuyers(goodsId)) }, "删除"))));
        });
        content.append(items);
      } catch (error) {
        if (content.isConnected) clear(content).append(errorState(error, () => loadBuyers(goodsId)));
      }
    }

    async function loadAddresses() {
      clear(content).append(loadingState("正在读取地址…"));
      try {
        const data = await api("/api/addresses/list", { body: { phone } });
        if (!content.isConnected) return;
        clear(content).append(h("div", { class: "drawer-toolbar" },
          h("p", { class: "muted" }, `共 ${list(data.addresses).length} 个收货地址`),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => openAddressForm(phone, null, loadAddresses) }, "＋ 新增")));
        const addresses = list(data.addresses);
        if (!addresses.length) {
          content.append(emptyState("暂无收货地址", "普通商品启动任务前，需要先添加收货地址。"));
          return;
        }
        const items = h("div", { class: "drawer-list" });
        addresses.forEach((address) => {
          const id = address.id ?? address.address_id;
          const fullAddress = `${str(address.province)}${str(address.city)}${str(address.region)}${str(address.detail)}`;
          items.append(h("article", { class: "drawer-list-item" },
            h("div", { class: "drawer-item-main" },
              h("div", {}, h("strong", {}, str(address.user_name, "未命名")), bool(address.is_default) ? badge("默认", "success") : null),
              h("p", {}, str(address.address_phone ?? address.phone, "—")),
              h("p", {}, fullAddress || "—")),
            h("div", { class: "drawer-item-actions" },
              h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openAddressForm(phone, address, loadAddresses) }, "编辑"),
              h("button", { class: "btn btn-ghost-danger btn-sm", type: "button", onclick: () => deleteAddress(phone, id, address, loadAddresses) }, "删除"))));
        });
        content.append(items);
      } catch (error) {
        if (content.isConnected) clear(content).append(errorState(error, loadAddresses));
      }
    }

    loadBuyers();
  }

  function regTypeName(type) {
    return ({ 1: "身份证", 2: "港澳", 3: "台湾", 4: "港澳通行证", 5: "台湾通行证", 6: "外国人永居", 7: "护照" })[num(type)] || str(type, "证件");
  }

  function openBuyerForm(phone, buyer, onSaved) {
    const editing = Boolean(buyer);
    const dialog = openDialog({ title: editing ? "编辑购买人" : "新增购买人", size: "sm" });
    const name = input({ type: "text", value: editing ? str(buyer.reg_real_name ?? buyer.name) : "", required: true, autocomplete: "off" });
    const regId = input({ type: "text", value: "", required: true, autocomplete: "off", placeholder: editing ? "请重新输入完整证件号" : "请输入完整证件号" });
    const regType = select({ value: editing ? str(buyer.reg_type, "1") : "1" }, [
      ["1", "身份证"], ["2", "港澳"], ["3", "台湾"], ["4", "港澳通行证"],
      ["5", "台湾通行证"], ["6", "外国人永居"], ["7", "护照"],
    ]);
    const error = h("p", { class: "form-error hidden", role: "alert" });
    dialog.body.append(
      editing ? h("p", { class: "notice notice-warning" }, "编辑复用新增接口，必须重新输入完整证件号；原证件号不会自动填充。") : null,
      field("真实姓名", name, "", true),
      field("证件类型", regType),
      field("证件号码", regId, "请确认信息准确，证件号将提交给本地后端。", true),
      error,
    );
    const save = h("button", { class: "btn btn-primary", type: "button" }, "保存购买人");
    save.addEventListener("click", () => withBusy(save, async () => {
      if (!name.value.trim() || !regId.value.trim()) {
        error.textContent = "请填写真实姓名和完整证件号码";
        error.classList.remove("hidden");
        return;
      }
      try {
        await api("/api/buyers/save", { body: { phone, name: name.value.trim(), reg_id: regId.value.trim(), reg_type: num(regType.value, 1) } });
        toast(editing ? "购买人已更新" : "购买人已添加", "success");
        dialog.close();
        if (onSaved) await onSaved();
      } catch (requestError) {
        error.textContent = errorMessage(requestError);
        error.classList.remove("hidden");
      }
    }, "保存中…"));
    dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"), save);
  }

  async function deleteBuyer(phone, buyerId, buyer, onDeleted) {
    if (!await confirmDialog({ title: "删除购买人", message: `确定删除 ${str(buyer.reg_real_name ?? buyer.name, "该购买人")} 吗？`, danger: true, confirmText: "删除" })) return;
    try {
      await api("/api/buyers/delete", { body: { phone, buyer_id: buyerId } });
      toast("购买人已删除", "success");
      if (onDeleted) await onDeleted();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function openAddressForm(phone, address, onSaved) {
    const editing = Boolean(address);
    const dialog = openDialog({ title: editing ? "编辑收货地址" : "新增收货地址", size: "md" });
    const userName = input({ type: "text", value: editing ? str(address.user_name) : "", autocomplete: "off", required: true });
    const addressPhone = input({ type: "tel", value: editing ? str(address.address_phone ?? address.phone) : "", autocomplete: "off", required: true });
    const province = input({ type: "text", value: editing ? str(address.province) : "", required: true, placeholder: "例如：上海市" });
    const city = input({ type: "text", value: editing ? str(address.city) : "", required: true, placeholder: "例如：上海市" });
    const region = input({ type: "text", value: editing ? str(address.region) : "", required: true, placeholder: "例如：黄浦区" });
    const detail = h("textarea", { class: "textarea", rows: 3, required: true, placeholder: "街道、门牌号等详细地址" });
    detail.value = editing ? str(address.detail) : "";
    const isDefault = input({ type: "checkbox", checked: editing && bool(address.is_default) });
    const error = h("p", { class: "form-error hidden", role: "alert" });
    dialog.body.append(
      h("div", { class: "form-grid form-grid-2" }, field("收货人", userName, "", true), field("联系电话", addressPhone, "", true)),
      h("div", { class: "form-grid form-grid-3" }, field("省 / 直辖市", province, "", true), field("城市", city, "", true), field("区 / 县", region, "", true)),
      field("详细地址", detail, "", true),
      h("label", { class: "check-field" }, isDefault, h("span", {}, h("strong", {}, "设为默认地址"))),
      error,
    );
    const save = h("button", { class: "btn btn-primary", type: "button" }, "保存地址");
    save.addEventListener("click", () => withBusy(save, async () => {
      const controls = [userName, addressPhone, province, city, region, detail];
      if (controls.some((control) => !control.value.trim())) {
        error.textContent = "请完整填写收货人、电话和地址信息";
        error.classList.remove("hidden");
        return;
      }
      const body = {
        phone,
        user_name: userName.value.trim(),
        address_phone: addressPhone.value.trim(),
        province: province.value.trim(),
        city: city.value.trim(),
        region: region.value.trim(),
        detail: detail.value.trim(),
        is_default: isDefault.checked,
      };
      if (editing) body.address_id = address.id ?? address.address_id;
      try {
        await api("/api/addresses/save", { body });
        toast(editing ? "地址已更新" : "地址已添加", "success");
        dialog.close();
        if (onSaved) await onSaved();
      } catch (requestError) {
        error.textContent = errorMessage(requestError);
        error.classList.remove("hidden");
      }
    }, "保存中…"));
    dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"), save);
  }

  async function deleteAddress(phone, addressId, address, onDeleted) {
    if (!await confirmDialog({ title: "删除收货地址", message: `确定删除 ${str(address.user_name, "该地址")} 的收货地址吗？`, danger: true, confirmText: "删除" })) return;
    try {
      await api("/api/addresses/delete", { body: { phone, address_id: addressId } });
      toast("收货地址已删除", "success");
      if (onDeleted) await onDeleted();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  // ---------------------------------------------------------------------------
  // 任务配置与四步配置向导
  // ---------------------------------------------------------------------------

  function renderConfigs(renderId) {
    view.append(pageIntro("任务配置", "保存商品、票档与抢票策略，启动时只需选择账号和账号私有信息。",
      h("button", { class: "btn btn-secondary", type: "button", onclick: renderRoute }, "↻ 刷新"),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => openConfigWizard() }, "＋ 新建配置")));
    const container = h("div", { id: "configs-container" }, loadingState("正在读取配置…"));
    view.append(container);
    loadConfigs(renderId, container);
  }

  async function loadConfigs(renderId = state.renderId, container = $("#configs-container")) {
    try {
      const data = await api("/api/configs");
      state.configs = list(data.configs);
      if (container && container.isConnected) renderConfigList(container);
    } catch (error) {
      if (container && container.isConnected && error.status !== 401) clear(container).append(errorState(error, () => loadConfigs(state.renderId, container)));
    }
  }

  function renderConfigList(container) {
    clear(container);
    if (!state.configs.length) {
      container.append(emptyState("还没有任务配置", "粘贴商品分享链接，选择 SKU 和抢票策略，创建第一个配置。", h("button", { class: "btn btn-primary", type: "button", onclick: () => openConfigWizard() }, "＋ 新建配置")));
      return;
    }
    const grid = h("div", { class: "config-grid" });
    state.configs.forEach((config) => {
      const params = config.params || {};
      const target = num(params.target_ts, 0);
      grid.append(h("article", { class: "config-card" },
        h("div", { class: "config-card-top" },
          h("span", { class: "config-id" }, `CFG-${str(config.id, "—")}`),
          badge(goodsTypeName(params.goods_type), "info")),
        h("h3", {}, str(config.name, "未命名配置")),
        h("p", { class: "config-goods" }, str(params.goods_name, `商品 ${str(params.goods_id, "—")}`)),
        h("p", { class: "config-sku" }, str(params.sku_name, `SKU ${str(params.sku_id, "—")}`)),
        definition([
          ["数量", `${str(params.num, "1")} 件`],
          ["开抢时间", target ? formatDate(target) : "立即开始"],
          ["刷新 / 下单", `${str(params.refresh_delay_ms, "—")} / ${str(params.order_delay_ms, "—")} ms`],
          ["最近更新", formatDate(config.updated_at || config.created_at)],
        ], "config-meta"),
        h("div", { class: "config-actions" },
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => openStartWizard(config.id) }, "▶ 启动"),
          h("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: () => openConfigWizard(config, "edit") }, "编辑"),
          h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openConfigWizard(config, "copy") }, "复制"),
          h("button", { class: "btn btn-ghost-danger btn-sm", type: "button", onclick: () => deleteConfig(config) }, "删除")),
      ));
    });
    container.append(grid);
  }

  function goodsTypeName(type) {
    return ({ common: "普通商品", write_off: "核销 / 预约", ticket: "票务", voucher: "券类" })[type] || str(type, "商品");
  }

  async function deleteConfig(config) {
    if (!await confirmDialog({ title: "删除任务配置", message: `确定删除配置“${str(config.name, "未命名")}”吗？`, detail: "正在运行的任务不受影响。", confirmText: "删除配置", danger: true })) return;
    try {
      await api("/api/configs/delete", { body: { id: config.id } });
      toast("配置已删除", "success");
      if (state.route === "configs") await loadConfigs();
      else state.configs = state.configs.filter((item) => String(item.id) !== String(config.id));
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function openConfigWizard(config = null, mode = "new") {
    const editing = mode === "edit" && config;
    const originalParams = config && config.params ? JSON.parse(JSON.stringify(config.params)) : {};
    const wiz = {
      step: 1,
      id: editing ? config.id : undefined,
      name: config ? (editing ? str(config.name) : `${str(config.name, "任务配置")} 副本`) : "",
      goodsInput: config ? str(originalParams.goods_id) : "",
      goodsId: str(originalParams.goods_id),
      info: null,
      skus: [],
      reservationOptions: [],
      loadingReservations: false,
      reservationSeq: 0,
      params: {
        goods_id: str(originalParams.goods_id),
        sku_id: originalParams.sku_id ?? "",
        sku_name: str(originalParams.sku_name),
        num: num(originalParams.num, 1),
        store_id: originalParams.store_id ?? 0,
        store_choice_id: originalParams.store_choice_id ?? "",
        venue_id: originalParams.venue_id ?? 0,
        reservation_date: str(originalParams.reservation_date),
        reservation_quantum_id: originalParams.reservation_quantum_id ?? 0,
        goods_name: str(originalParams.goods_name),
        goods_type: str(originalParams.goods_type),
        target_ts: num(originalParams.target_ts, 0),
        refresh_delay_ms: num(originalParams.refresh_delay_ms, 500),
        order_delay_ms: num(originalParams.order_delay_ms, 500),
        max_retries: num(originalParams.max_retries, 0),
        answer_mode: str(originalParams.answer_mode, "none"),
        materials_path: str(originalParams.materials_path),
        answer_retries: num(originalParams.answer_retries, 3),
        pay_type: str(originalParams.pay_type, "2"),
        no_proxy: originalParams.no_proxy === undefined ? true : bool(originalParams.no_proxy),
        open_pay_page: originalParams.open_pay_page === undefined ? true : bool(originalParams.open_pay_page),
        notify_mode: str(originalParams.notify_mode, "beep"),
        notify_audio: str(originalParams.notify_audio),
        notify_tts: str(originalParams.notify_tts, "抢到了，请尽快支付"),
        _ticket_reg_type: originalParams._ticket_reg_type,
      },
      raw: originalParams,
    };
    const dialog = openDialog({
      title: editing ? "编辑任务配置" : mode === "copy" ? "复制任务配置" : "新建任务配置",
      subtitle: "商品 → 选项 → 策略 → 确认",
      size: "xl",
    });
    const steps = h("div", { class: "wizard-steps", "aria-label": "配置步骤" });
    const content = h("div", { class: "wizard-content" });
    dialog.body.append(steps, content);
    const back = h("button", { class: "btn btn-secondary", type: "button" }, "← 上一步");
    const next = h("button", { class: "btn btn-primary", type: "button" }, "下一步 →");
    const save = h("button", { class: "btn btn-primary", type: "button" }, editing ? "覆盖保存" : "保存配置");
    const cancel = h("button", { class: "btn btn-ghost", type: "button", onclick: () => dialog.close() }, "取消");

    function renderSteps() {
      clear(steps);
      ["商品信息", "商品选项", "抢票策略", "确认保存"].forEach((label, index) => {
        const step = index + 1;
        steps.append(h("div", { class: `wizard-step${wiz.step === step ? " active" : ""}${wiz.step > step ? " done" : ""}` },
          h("span", {}, wiz.step > step ? "✓" : String(step)), h("small", {}, label)));
      });
      back.classList.toggle("hidden", wiz.step === 1);
      next.classList.toggle("hidden", wiz.step === 4);
      save.classList.toggle("hidden", wiz.step !== 4);
      clear(dialog.footer).append(cancel, h("div", { class: "footer-spacer" }), back, next, save);
      dialog.body.scrollTop = 0;
    }

    function render() {
      renderSteps();
      clear(content);
      if (wiz.step === 1) renderGoodsStep();
      else if (wiz.step === 2) renderOptionsStep();
      else if (wiz.step === 3) renderStrategyStep();
      else renderConfirmStep();
    }

    function renderGoodsStep() {
      const nameInput = input({ type: "text", value: wiz.name, required: true, placeholder: "例如：10 月 30 日演出票", oninput: (event) => { wiz.name = event.target.value; } });
      const goodsInput = input({ type: "text", value: wiz.goodsInput, required: true, placeholder: "粘贴商品分享链接或输入 goods_id", oninput: (event) => { wiz.goodsInput = event.target.value; } });
      const fetchButton = h("button", { class: "btn btn-secondary", type: "button" }, wiz.info ? "重新读取" : "读取商品");
      fetchButton.addEventListener("click", () => fetchGoods(fetchButton, false));
      goodsInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          fetchGoods(fetchButton, false);
        }
      });
      content.append(
        h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "STEP 01"), h("h3", {}, "选择商品"), h("p", {}, "商品详情由后端实时读取，不会在未确认时创建订单。")),
        field("配置名称", nameInput, "便于在配置列表中识别。", true),
        h("label", { class: "field" },
          h("span", { class: "field-label" }, "商品链接 / goods_id", h("span", { class: "required" }, " *")),
          h("div", { class: "input-group" }, goodsInput, fetchButton),
          h("span", { class: "field-hint" }, "支持分享链接，前端会自动提取 goods_id。")),
      );
      if (wiz.info) content.append(goodsInfoPanel(wiz.info));
      else content.append(h("div", { class: "notice notice-info" }, "读取后可继续选择 SKU、门店、场馆和预约场次。"));
    }

    async function fetchGoods(button, advance) {
      const id = extractGoodsId(wiz.goodsInput || wiz.goodsId);
      if (!id) {
        toast("无法识别 goods_id，请粘贴有效分享链接或数字 ID", "warning");
        return false;
      }
      return withBusy(button, async () => {
        try {
          const data = await api("/api/goods/detail", { body: { goods_id: /^\d+$/.test(id) ? num(id) : id } });
          wiz.goodsId = id;
          wiz.info = data.info || {};
          wiz.skus = list(data.skus);
          wiz.reservationOptions = list(data.reservation_options);
          wiz.params.goods_id = /^\d+$/.test(id) ? num(id) : id;
          wiz.params.goods_name = str(wiz.info.name);
          wiz.params.goods_type = str(wiz.info.type, "common");
          wiz.params._ticket_reg_type = [1, 2].includes(num(wiz.info.ticket_reg_type)) ? num(wiz.info.ticket_reg_type) : undefined;
          if (!wiz.name) wiz.name = str(wiz.info.name, `商品 ${id}`).slice(0, 60);
          if (!wiz.skus.length) throw new ApiError("商品详情未返回可用 SKU");
          const existingSku = wiz.skus.find((sku) => String(sku.sku_id) === String(wiz.params.sku_id));
          const selectedSku = existingSku || wiz.skus[0];
          selectSku(selectedSku, false);
          initializeStoreAndVenue();
          if (!wiz.params.target_ts && (!config || !Object.prototype.hasOwnProperty.call(originalParams, "target_ts"))) {
            wiz.params.target_ts = parseTimestamp(wiz.info.sell_start_time);
          }
          render();
          if (advance && wiz.step === 1) {
            wiz.step = 2;
            render();
          }
          if (wiz.params.store_choice_id && wiz.params.goods_type === "write_off") await loadReservations();
          toast("商品详情已读取", "success");
          return true;
        } catch (error) {
          toast(errorMessage(error), "error");
          return false;
        }
      }, "读取中…");
    }

    function selectSku(sku, rerender = true) {
      wiz.params.sku_id = sku.sku_id;
      wiz.params.sku_name = str(sku.name);
      if (sku.venue_id !== undefined && sku.venue_id !== null) wiz.params.venue_id = sku.venue_id;
      if (rerender) render();
    }

    function initializeStoreAndVenue() {
      const stores = list(wiz.info.store_list);
      if (stores.length) {
        const matched = stores.find((store) => String(store.id) === String(wiz.params.store_choice_id))
          || stores.find((store) => String(store.store_id ?? store.id) === String(wiz.params.store_id));
        const selected = matched || stores[0];
        wiz.params.store_choice_id = selected.id;
        wiz.params.store_id = selected.store_id ?? selected.id ?? 0;
      }
      if (wiz.params.goods_type === "ticket" && !wiz.params.venue_id) {
        const venues = list(wiz.info.venue_list);
        if (venues.length) wiz.params.venue_id = venues[0].venue_id;
      }
    }

    async function loadReservations() {
      const sequence = ++wiz.reservationSeq;
      wiz.loadingReservations = true;
      if (wiz.step === 2) render();
      try {
        const data = await api("/api/goods/reservations", { body: {
          goods_id: wiz.params.goods_id,
          store_choice_id: wiz.params.store_choice_id,
        } });
        if (sequence !== wiz.reservationSeq) return;
        wiz.reservationOptions = list(data.reservation_options);
        if (!wiz.reservationOptions.some((option) => option.reservation_date === wiz.params.reservation_date)) {
          wiz.params.reservation_date = "";
          wiz.params.reservation_quantum_id = 0;
        }
      } catch (error) {
        if (sequence === wiz.reservationSeq) toast(`预约场次读取失败：${errorMessage(error)}`, "error");
      } finally {
        if (sequence === wiz.reservationSeq) {
          wiz.loadingReservations = false;
          if (wiz.step === 2) render();
        }
      }
    }

    function renderOptionsStep() {
      content.append(h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "STEP 02"), h("h3", {}, "选择商品选项"), h("p", {}, str(wiz.info.name, "商品选项"))));
      const skuGrid = h("div", { class: "sku-grid", role: "radiogroup", "aria-label": "SKU 票档" });
      wiz.skus.forEach((sku) => {
        const selected = String(sku.sku_id) === String(wiz.params.sku_id);
        const radio = input({ type: "radio", name: "wizard-sku", checked: selected, onchange: () => selectSku(sku) });
        skuGrid.append(h("label", { class: `sku-option${selected ? " selected" : ""}` },
          radio,
          h("span", { class: "sku-option-main" }, h("strong", {}, str(sku.name, `SKU ${sku.sku_id}`)), h("small", {}, `SKU ${str(sku.sku_id)}${sku.venue_show_time ? ` · ${sku.venue_show_time}` : ""}`)),
          h("span", { class: "sku-price" }, sku.price !== undefined && sku.price !== "" ? `¥${sku.price}` : "价格待定"),
          h("span", { class: "sku-stock" }, `库存 ${str(sku.store, "—")}`)));
      });
      content.append(h("div", { class: "form-section" }, h("h4", {}, "SKU / 票档", h("span", { class: "required" }, " *")), skuGrid));
      const quantity = input({ type: "number", min: 1, step: 1, value: wiz.params.num, oninput: (event) => { wiz.params.num = Math.max(1, num(event.target.value, 1)); } });
      content.append(h("div", { class: "form-grid form-grid-2" }, field("购买数量", quantity, "实名制商品可能需要选择同等数量的购买人。", true)));

      if (wiz.params.goods_type === "write_off") renderStoreOptions();
      if (wiz.params.goods_type === "ticket") renderVenueOptions();
      if ([1, 2].includes(num(wiz.info.ticket_reg_type))) {
        content.append(h("p", { class: "notice notice-info" }, `该商品为${num(wiz.info.ticket_reg_type) === 1 ? "一单一证" : "一人一证"}实名商品，购买人将在启动任务时按账号选择。`));
      }
    }

    function renderStoreOptions() {
      const stores = list(wiz.info.store_list);
      if (!stores.length) {
        content.append(h("p", { class: "notice notice-warning" }, "商品未返回门店列表，保存时将使用自动尝试策略。"));
      } else {
        const storeSelect = select({ value: str(wiz.params.store_choice_id), onchange: async (event) => {
          const selected = stores.find((store) => String(store.id) === event.target.value);
          if (!selected) return;
          wiz.params.store_choice_id = selected.id;
          wiz.params.store_id = selected.store_id ?? selected.id ?? 0;
          wiz.params.reservation_date = "";
          wiz.params.reservation_quantum_id = 0;
          await loadReservations();
        } }, stores.map((store) => ({ value: str(store.id), label: `${str(store.store_name, `门店 ${store.id}`)} · ${str(store.button_status_name, "状态未知")}` })));
        content.append(h("div", { class: "form-section" }, field("核销 / 预约门店", storeSelect, "切换门店会重新读取该门店可预约的日期与场次。", true)));
        const selected = stores.find((store) => String(store.id) === String(wiz.params.store_choice_id));
        if (selected && selected.store_address) content.append(h("p", { class: "field-hint standalone-hint" }, selected.store_address));
      }
      const reservationBox = h("div", { class: "form-section reservation-section" }, h("h4", {}, "预约日期与场次"));
      if (wiz.loadingReservations) reservationBox.append(loadingState("正在按门店读取预约场次…"));
      else if (!wiz.reservationOptions.length) reservationBox.append(h("p", { class: "muted" }, "当前商品没有需要选择的预约日期或场次。"));
      else {
        const dateSelect = select({ value: wiz.params.reservation_date, onchange: (event) => {
          wiz.params.reservation_date = event.target.value;
          wiz.params.reservation_quantum_id = 0;
          render();
        } }, [
          { value: "", label: "请选择预约日期" },
          ...wiz.reservationOptions.map((option) => ({ value: str(option.reservation_date), label: `${str(option.reservation_date)}${option.show_date ? ` · ${option.show_date}` : ""} · ${str(option.reservation_status_name, "状态未知")}` })),
        ]);
        const selectedDate = wiz.reservationOptions.find((option) => String(option.reservation_date) === String(wiz.params.reservation_date));
        const quantums = list(selectedDate && selectedDate.quantum_list);
        const quantumSelect = select({ value: str(wiz.params.reservation_quantum_id || ""), disabled: !selectedDate || !quantums.length, onchange: (event) => {
          wiz.params.reservation_quantum_id = event.target.value ? num(event.target.value) : 0;
        } }, quantums.length ? [
          { value: "", label: "请选择场次" },
          ...quantums.map((quantum) => ({ value: str(quantum.id), label: `${str(quantum.reservation_time_quantum, `场次 ${quantum.id}`)} · ${str(quantum.quantum_status_name, "状态未知")} · 库存 ${str(quantum.store, "—")}` })),
        ] : [{ value: "", label: selectedDate ? "该日期无可用场次" : "请先选择日期" }]);
        reservationBox.append(h("div", { class: "form-grid form-grid-2" }, field("预约日期", dateSelect, "", true), field("预约场次", quantumSelect, "", quantums.length > 0)));
      }
      content.append(reservationBox);
    }

    function renderVenueOptions() {
      const selectedSku = wiz.skus.find((sku) => String(sku.sku_id) === String(wiz.params.sku_id));
      if (selectedSku && selectedSku.venue_id) {
        content.append(h("div", { class: "selection-summary" },
          h("span", {}, "场馆 / 场次已随票档选择"),
          h("strong", {}, selectedSku.venue_show_time || `场馆 ID ${selectedSku.venue_id}`)));
        return;
      }
      const venues = list(wiz.info.venue_list);
      if (!venues.length) {
        content.append(h("p", { class: "notice notice-warning" }, "该票档未绑定场馆，且商品未返回场馆列表。"));
        return;
      }
      const venueSelect = select({ value: str(wiz.params.venue_id), onchange: (event) => { wiz.params.venue_id = num(event.target.value); } }, venues.map((venue) => ({
        value: str(venue.venue_id),
        label: `${str(venue.venue_show_time, `场馆 ${venue.venue_id}`)} · ${str(venue.button_status_name, "状态未知")} · 余量 ${str(venue.venue_surplus_store, "—")}`,
      })));
      content.append(h("div", { class: "form-section" }, field("场馆 / 演出场次", venueSelect, "场馆与票档将一同用于下单。", true)));
    }

    function renderStrategyStep() {
      const p = wiz.params;
      content.append(h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "STEP 03"), h("h3", {}, "设置抢票策略"), h("p", {}, "时间使用浏览器当前本地时区；时间戳保存为秒。")));
      const immediate = input({ type: "checkbox", checked: !p.target_ts, onchange: (event) => {
        p.target_ts = event.target.checked ? 0 : (parseTimestamp(wiz.info.sell_start_time) || Math.floor(Date.now() / 1000) + 60);
        render();
      } });
      const target = input({ type: "datetime-local", value: toLocalInput(p.target_ts), disabled: !p.target_ts, onchange: (event) => {
        p.target_ts = parseTimestamp(event.target.value);
      } });
      content.append(h("div", { class: "form-section" }, h("h4", {}, "开抢与重试"),
        h("div", { class: "form-grid form-grid-2" },
          field("开抢时间（本地）", target, wiz.info.sell_start_time ? `商品开售时间：${formatDate(wiz.info.sell_start_time)}` : "商品未返回开售时间，可手动指定。"),
          h("div", { class: "checkbox-align" }, checkbox("立即开抢", !p.target_ts, (event) => { immediate.checked = event.target.checked; immediate.dispatchEvent(new Event("change")); }, "忽略定时，启动后立即执行"))),
        h("div", { class: "form-grid form-grid-3" },
          field("刷新延迟（ms）", input({ type: "number", min: 0, step: 1, value: p.refresh_delay_ms, oninput: (e) => { p.refresh_delay_ms = Math.max(0, num(e.target.value)); } }), "自动加入随机抖动。"),
          field("下单延迟（ms）", input({ type: "number", min: 0, step: 1, value: p.order_delay_ms, oninput: (e) => { p.order_delay_ms = Math.max(0, num(e.target.value)); } })),
          field("最大重试次数", input({ type: "number", min: 0, step: 1, value: p.max_retries, oninput: (e) => { p.max_retries = Math.max(0, num(e.target.value)); } }), "0 表示无限重试。"))));

      const answerMode = select({ value: p.answer_mode, onchange: (event) => { p.answer_mode = event.target.value; render(); } }, [
        ["none", "不处理答题"], ["pre_sale", "开售前答题"], ["post_auto", "开售后自动答题"],
      ]);
      const answerSection = h("div", { class: "form-section" }, h("h4", {}, "自动答题"),
        h("p", { class: "notice notice-info" }, questionNotice(wiz.info)),
        field("答题方式", answerMode));
      if (p.answer_mode !== "none") {
        answerSection.append(h("div", { class: "form-grid form-grid-2" },
          field("答题材料路径", input({ type: "text", value: p.materials_path, placeholder: "服务端本地 txt 文件绝对路径", oninput: (e) => { p.materials_path = e.target.value; } }), "材料会由后端提交给所配置的模型服务。", true),
          field("最大答题次数", input({ type: "number", min: 0, step: 1, value: p.answer_retries, oninput: (e) => { p.answer_retries = Math.max(0, num(e.target.value)); } }), "0 表示无限。")));
      }
      content.append(answerSection);

      const notifyMode = select({ value: p.notify_mode, onchange: (event) => { p.notify_mode = event.target.value; render(); } }, [
        ["none", "不播放"], ["beep", "蜂鸣提示"], ["audio", "播放音频文件"], ["tts", "TTS 朗读"],
      ]);
      const notifySection = h("div", { class: "form-section" }, h("h4", {}, "支付与提醒"),
        h("div", { class: "form-grid form-grid-2" },
          field("支付方式", select({ value: p.pay_type, onchange: (e) => { p.pay_type = e.target.value; } }, [["1", "微信"], ["2", "支付宝"]])),
          field("抢到提醒", notifyMode)));
      if (p.notify_mode === "audio") notifySection.append(field("音频文件路径", input({ type: "text", value: p.notify_audio, placeholder: "服务端本地 mp3 / wav 文件路径", oninput: (e) => { p.notify_audio = e.target.value; } }), "", true));
      if (p.notify_mode === "tts") notifySection.append(field("TTS 朗读文本", input({ type: "text", value: p.notify_tts, oninput: (e) => { p.notify_tts = e.target.value; } }), "", true));
      notifySection.append(h("div", { class: "form-grid form-grid-2 checkbox-grid" },
        checkbox("无代理模式（直连）", p.no_proxy, (e) => { p.no_proxy = e.target.checked; }, "启用后不提取或使用代理"),
        checkbox("抢到后打开支付页", p.open_pay_page, (e) => { p.open_pay_page = e.target.checked; }, "由服务端环境决定是否可打开")));
      content.append(notifySection);
    }

    function questionNotice(info) {
      const config = info.question_config || {};
      const timing = num(config.answer_buy_timing_type, 0);
      const timingText = timing === 1 ? "开售前" : timing === 2 ? "开售后" : "时机未确定";
      return num(config.is_need_question) === 1
        ? `商品标记为需要答题（${timingText}）。请确保设置中已配置 DeepSeek。`
        : `当前商品未明确标记需要答题；预售商品仍可按需提前保存答题配置（${timingText}）。`;
    }

    function renderConfirmStep() {
      const p = wiz.params;
      const selectedSku = wiz.skus.find((sku) => String(sku.sku_id) === String(p.sku_id));
      content.append(
        h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "STEP 04"), h("h3", {}, "确认并保存"), h("p", {}, editing ? "保存将覆盖当前配置，不会影响已经运行的任务。" : "保存后可在任务配置或运行任务页面启动。")),
        h("div", { class: "confirm-config-name" }, h("span", {}, "配置名称"), h("strong", {}, wiz.name || "未填写")),
        definition([
          ["商品", `${str(p.goods_name)}（ID ${str(p.goods_id)}）`],
          ["类型", goodsTypeName(p.goods_type)],
          ["SKU", `${str(p.sku_name, str(selectedSku && selectedSku.name))}（${str(p.sku_id)}）`],
          ["数量", `${p.num} 件`],
          ["开抢时间", p.target_ts ? formatDate(p.target_ts) : "立即开始"],
          ["刷新 / 下单延迟", `${p.refresh_delay_ms} / ${p.order_delay_ms} ms`],
          ["最大重试", p.max_retries === 0 ? "无限" : `${p.max_retries} 次`],
          ["答题方式", ({ none: "不处理", pre_sale: "开售前", post_auto: "开售后" })[p.answer_mode]],
          ["支付方式", p.pay_type === "2" ? "支付宝" : "微信"],
          ["提醒方式", ({ none: "不播放", beep: "蜂鸣", audio: "音频", tts: "TTS" })[p.notify_mode]],
          ["网络 / 支付页", `${p.no_proxy ? "直连" : "使用代理"} · ${p.open_pay_page ? "打开支付页" : "不自动打开"}`],
        ], "confirm-definition"),
        h("p", { class: "notice notice-warning" }, "请核对商品、票档、数量与时间。启动任务后是否下单仍取决于商品状态和服务端执行结果。"),
      );
    }

    function validateOptions() {
      const p = wiz.params;
      if (!p.sku_id) return "请选择 SKU / 票档";
      if (num(p.num, 0) < 1) return "购买数量至少为 1";
      if (p.goods_type === "write_off" && list(wiz.info.store_list).length && !p.store_choice_id) return "请选择门店";
      if (p.goods_type === "write_off" && wiz.reservationOptions.length) {
        if (!p.reservation_date) return "请选择预约日期";
        const selected = wiz.reservationOptions.find((option) => String(option.reservation_date) === String(p.reservation_date));
        if (list(selected && selected.quantum_list).length && !p.reservation_quantum_id) return "请选择预约场次";
      }
      if (p.goods_type === "ticket" && list(wiz.info.venue_list).length && !p.venue_id) return "请选择场馆 / 场次";
      return "";
    }

    function validateStrategy() {
      const p = wiz.params;
      if (p.target_ts && !toLocalInput(p.target_ts)) return "开抢时间无效";
      if (p.answer_mode !== "none" && !p.materials_path.trim()) return "自动答题需要填写答题材料路径";
      if (p.notify_mode === "audio" && !p.notify_audio.trim()) return "音频提醒需要填写音频文件路径";
      if (p.notify_mode === "tts" && !p.notify_tts.trim()) return "TTS 提醒需要填写朗读文本";
      return "";
    }

    next.addEventListener("click", async () => {
      if (wiz.step === 1) {
        if (!wiz.name.trim()) return toast("请填写配置名称", "warning");
        if (!wiz.info) await fetchGoods(next, true);
        else {
          const id = extractGoodsId(wiz.goodsInput);
          if (id && id !== String(wiz.goodsId)) await fetchGoods(next, true);
          else { wiz.step = 2; render(); }
        }
      } else if (wiz.step === 2) {
        const error = validateOptions();
        if (error) return toast(error, "warning");
        wiz.step = 3;
        render();
      } else if (wiz.step === 3) {
        const error = validateStrategy();
        if (error) return toast(error, "warning");
        wiz.step = 4;
        render();
      }
    });
    back.addEventListener("click", () => {
      if (wiz.step > 1) { wiz.step -= 1; render(); }
    });
    save.addEventListener("click", () => withBusy(save, async () => {
      const optionError = validateOptions();
      const strategyError = validateStrategy();
      if (!wiz.name.trim()) return toast("请返回第一步填写配置名称", "warning");
      if (optionError || strategyError) return toast(optionError || strategyError, "warning");
      let overwrite = Boolean(editing);
      if (!editing) {
        const duplicate = state.configs.find((item) => item.name === wiz.name.trim());
        if (duplicate) {
          overwrite = await confirmDialog({ title: "覆盖同名配置", message: `已存在名为“${wiz.name.trim()}”的配置，是否覆盖？`, confirmText: "覆盖", danger: true });
          if (!overwrite) return;
          wiz.id = duplicate.id;
        }
      }
      const p = { ...wiz.raw, ...wiz.params };
      p.goods_id = wiz.params.goods_id;
      p.sku_id = normalizeId(wiz.params.sku_id);
      p.num = num(wiz.params.num, 1);
      p.store_id = normalizeId(wiz.params.store_id || 0);
      p.venue_id = normalizeId(wiz.params.venue_id || 0);
      p.reservation_quantum_id = normalizeId(wiz.params.reservation_quantum_id || 0);
      p.target_ts = num(wiz.params.target_ts, 0);
      p.refresh_delay_ms = num(wiz.params.refresh_delay_ms, 0);
      p.order_delay_ms = num(wiz.params.order_delay_ms, 0);
      p.max_retries = num(wiz.params.max_retries, 0);
      p.answer_retries = num(wiz.params.answer_retries, 0);
      p.no_proxy = Boolean(wiz.params.no_proxy);
      p.open_pay_page = Boolean(wiz.params.open_pay_page);
      if (![1, 2].includes(num(wiz.info && wiz.info.ticket_reg_type))) delete p._ticket_reg_type;
      else p._ticket_reg_type = num(wiz.info.ticket_reg_type);
      if (p.answer_mode === "none") p.materials_path = "";
      const body = { name: wiz.name.trim(), params: p, overwrite };
      if (wiz.id !== undefined) body.id = wiz.id;
      try {
        try {
          await api("/api/configs/save", { body });
        } catch (error) {
          if (error.status !== 409 || editing) throw error;
          const approved = await confirmDialog({
            title: "覆盖同名配置",
            message: `服务端已存在名为“${wiz.name.trim()}”的配置，是否覆盖？`,
            confirmText: "覆盖保存",
            danger: true,
          });
          if (!approved) return;
          await api("/api/configs/save", { body: { ...body, overwrite: true } });
        }
        toast(editing ? "配置已覆盖保存" : "任务配置已保存", "success");
        dialog.close();
        const data = await api("/api/configs");
        state.configs = list(data.configs);
        if (state.route === "configs" && $("#configs-container")) renderConfigList($("#configs-container"));
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    }, "保存中…"));

    render();
    if (config && wiz.goodsId) {
      const loadButton = next;
      fetchGoods(loadButton, false);
    } else if (!config) {
      // 新建配置继承全局默认值；若用户已进入策略步骤，则不覆盖其选择。
      api("/api/settings").then((data) => {
        if (!dialog.body.isConnected || wiz.step > 2) return;
        const settings = data.settings || {};
        wiz.params.refresh_delay_ms = num(settings.default_refresh_delay_ms, 500);
        wiz.params.order_delay_ms = num(settings.default_order_delay_ms, 500);
        wiz.params.max_retries = num(settings.default_max_retries, 0);
        wiz.params.answer_retries = num(settings.default_answer_retries, 3);
        wiz.params.pay_type = str(settings.default_pay_type, "2");
        const rawNotify = str(settings.default_notify_mode, "1");
        wiz.params.notify_mode = ({ "0": "none", "1": "beep", "2": "audio", "3": "tts" })[rawNotify]
          || (["none", "beep", "audio", "tts"].includes(rawNotify) ? rawNotify : "beep");
        wiz.params.no_proxy = !bool(settings.proxy_extract_url_configured);
      }).catch((error) => {
        if (dialog.body.isConnected && error.status !== 401) {
          toast(`全局默认值读取失败，将使用内置默认值：${errorMessage(error)}`, "warning");
        }
      });
    }
  }

  function normalizeId(value) {
    const raw = String(value ?? "");
    if (/^\d+$/.test(raw)) {
      const parsed = Number(raw);
      if (Number.isSafeInteger(parsed)) return parsed;
    }
    return value;
  }

  function goodsInfoPanel(info) {
    return h("div", { class: "goods-info-panel" },
      h("div", { class: "goods-info-heading" },
        h("div", {}, h("span", { class: "eyebrow" }, "GOODS DETAIL"), h("h3", {}, str(info.name, "未命名商品"))),
        badge(str(info.sell_button_status_name, "状态未知"), num(info.sell_button_status) === 3 ? "success" : "warning")),
      definition([
        ["商品 ID", str(info.id, "—")],
        ["商品类型", goodsTypeName(info.type)],
        ["价格", info.price !== undefined && info.price !== "" ? `¥${info.price}` : "—"],
        ["开售时间", info.sell_start_time ? formatDate(info.sell_start_time) : "未提供"],
        ["实名要求", num(info.ticket_reg_type) === 1 ? "一单一证" : num(info.ticket_reg_type) === 2 ? "一人一证" : "无 / 未指定"],
        ["答题要求", num(info.question_config && info.question_config.is_need_question) === 1 ? "需要答题" : "当前未标记"],
      ]));
  }

  // ---------------------------------------------------------------------------
  // 运行任务与按账号启动流程
  // ---------------------------------------------------------------------------

  function renderTasks() {
    view.append(pageIntro("运行任务", "每 2 秒自动刷新，仅在页面可见时轮询；任务在本地后台持续执行。",
      h("button", { class: "btn btn-secondary", type: "button", onclick: clearFinishedTasks }, "清理已结束"),
      h("button", { class: "btn btn-danger-outline", type: "button", onclick: stopAllTasks }, "停止全部"),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => openStartWizard() }, "▶ 启动任务")));
    const summary = h("div", { class: "task-summary" },
      h("span", {}, h("span", { class: "pulse-dot" }), "自动监控中"),
      h("span", { id: "task-refresh-time" }, "等待首次刷新"));
    const container = h("div", { id: "tasks-container" }, loadingState("正在读取任务…"));
    view.append(summary, container);
    renderTaskList();
    pollTasks();
  }

  function statusMeta(status) {
    const value = String(status || "pending").toLowerCase();
    const map = {
      success: ["成功", "success"], failed: ["失败", "danger"], error: ["错误", "danger"],
      stopped: ["已停止", "neutral"], pending: ["等待中", "warning"], waiting: ["等待中", "warning"],
      running: ["运行中", "info"], grabbing: ["抢票中", "info"], answering: ["答题中", "info"],
      ordering: ["下单中", "info"], stopped_by_user: ["已停止", "neutral"],
    };
    return map[value] || [String(status || "未知"), "info"];
  }

  function statusBadge(status) {
    const [label, tone] = statusMeta(status);
    return badge(label, tone);
  }

  function taskRow(task, compact = false) {
    const payUrl = safeUrl(task.pay_url);
    return h("article", { class: "task-row" },
      h("div", { class: "task-row-heading" },
        h("span", { class: "task-id" }, `#${str(task.id, "—")}`),
        statusBadge(task.status),
        task.finished ? badge("已结束", "neutral") : null),
      h("div", { class: "task-row-main" },
        h("h3", {}, str(task.label || task.goods, "未命名任务")),
        h("p", {}, `${str(task.phone, "未知账号")} · ${str(task.sku, "默认票档")} · ${str(task.num, 1)} 件`),
        h("p", { class: "task-message", title: str(task.msg || task.msg_line) }, str(task.msg || task.msg_line, "暂无进度消息"))),
      h("div", { class: "task-row-meta" },
        h("span", {}, `尝试 ${str(task.attempts, 0)} 次`),
        h("span", {}, `开始 ${str(task.started_at, "—")}`),
        task.order_code ? h("span", {}, `订单 ${str(task.order_code)}`) : null),
      h("div", { class: "task-row-actions" },
        h("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: () => openTaskDetail(task.id) }, "详情"),
        payUrl ? h("a", { class: "btn btn-success btn-sm", href: payUrl, target: "_blank", rel: "noopener noreferrer nofollow" }, "去支付 ↗") : null,
        !task.finished ? h("button", { class: "btn btn-ghost-danger btn-sm", type: "button", onclick: (event) => stopTask(task.id, event.currentTarget) }, "停止") : null,
        compact ? null : null),
    );
  }

  function renderTaskList() {
    const container = $("#tasks-container");
    if (!container || state.route !== "tasks") return;
    clear(container);
    if (!state.tasks.length) {
      container.append(emptyState("当前没有任务", "选择已保存的配置和已登录账号，启动一个抢票任务。", h("button", { class: "btn btn-primary", type: "button", onclick: () => openStartWizard() }, "▶ 启动任务")));
      return;
    }
    container.append(h("div", { class: "task-list" }, state.tasks.map((task) => taskRow(task))));
  }

  async function pollTasks() {
    if (!state.authenticated || document.visibilityState !== "visible" || state.taskLoading) return;
    state.taskLoading = true;
    try {
      const data = await api("/api/tasks");
      state.tasks = list(data.tasks);
      updateActiveCount(data.active);
      renderTaskList();
      const time = $("#task-refresh-time");
      if (time) time.textContent = `更新于 ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}`;
    } catch (error) {
      if (error.status !== 401) {
        const time = $("#task-refresh-time");
        if (time) time.textContent = `刷新失败：${errorMessage(error)}`;
      }
    } finally {
      state.taskLoading = false;
    }
  }

  function startTaskPolling() {
    stopTaskPolling();
    if (!state.authenticated || document.visibilityState !== "visible") return;
    const tick = async () => {
      await pollTasks();
      if (state.authenticated && document.visibilityState === "visible") state.taskTimer = setTimeout(tick, 2000);
    };
    tick();
  }

  function stopTaskPolling() {
    if (state.taskTimer) clearTimeout(state.taskTimer);
    state.taskTimer = null;
  }

  async function stopTask(taskId, button = null) {
    if (!await confirmDialog({ title: "停止任务", message: `确定向任务 #${str(taskId)} 发送停止信号吗？`, confirmText: "停止任务", danger: true })) return;
    const action = async () => {
      try {
        await api("/api/tasks/stop", { body: { task_id: taskId } });
        toast(`已向任务 #${str(taskId)} 发送停止信号`, "success");
        await pollTasks();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    };
    if (button) await withBusy(button, action, "停止中…");
    else await action();
  }

  async function stopAllTasks() {
    if (!await confirmDialog({ title: "停止全部任务", message: "确定向所有运行中的任务发送停止信号吗？", confirmText: "全部停止", danger: true })) return;
    try {
      await api("/api/tasks/stop-all", { body: {} });
      toast("已向全部活动任务发送停止信号", "success");
      await pollTasks();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  async function clearFinishedTasks() {
    if (!await confirmDialog({ title: "清理已结束任务", message: "从列表中移除全部已结束任务记录？", confirmText: "清理记录" })) return;
    try {
      await api("/api/tasks/clear-finished", { body: {} });
      toast("已结束任务记录已清理", "success");
      await pollTasks();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  async function openTaskDetail(taskId) {
    const dialog = openDialog({ title: `任务 #${str(taskId)}`, subtitle: "实时状态、结果与运行日志", size: "lg" });
    dialog.body.append(loadingState("正在读取任务详情…"));
    const refresh = h("button", { class: "btn btn-secondary", type: "button" }, "↻ 刷新");
    const close = h("button", { class: "btn btn-primary", type: "button", onclick: () => dialog.close() }, "关闭");
    dialog.footer.append(refresh, close);
    const load = () => withBusy(refresh, async () => {
      try {
        const data = await api(`/api/tasks/detail?id=${encodeURIComponent(taskId)}`);
        if (!dialog.body.isConnected) return;
        renderTaskDetail(dialog, data.task || {});
      } catch (error) {
        if (dialog.body.isConnected) clear(dialog.body).append(errorState(error, load));
      }
    }, "刷新中…");
    refresh.addEventListener("click", load);
    await load();
  }

  function renderTaskDetail(dialog, task) {
    clear(dialog.body);
    $$(".task-detail-action", dialog.footer).forEach((element) => element.remove());
    const payUrl = safeUrl(task.pay_url);
    dialog.body.append(
      h("div", { class: "task-detail-status" },
        h("div", {}, h("span", { class: "task-id" }, `TASK #${str(task.id)}`), h("h3", {}, str(task.label || task.goods, "任务详情"))),
        statusBadge(task.status)),
      h("p", { class: "notice notice-info" }, str(task.msg || task.msg_line, "暂无状态消息")),
      definition([
        ["账号", str(task.phone)],
        ["商品", str(task.goods)],
        ["SKU", str(task.sku)],
        ["购买数量", str(task.num, "1")],
        ["尝试次数", str(task.attempts, "0")],
        ["开始时间", str(task.started_at)],
        ["结束时间", str(task.finished_at)],
        ["订单号", task.order_code ? h("span", { class: "inline-copy" }, h("code", {}, task.order_code), h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => copyText(str(task.order_code), "订单号已复制") }, "复制")) : "—"],
        ["支付链接", payUrl ? h("a", { class: "text-link", href: payUrl, target: "_blank", rel: "noopener noreferrer nofollow" }, "在新窗口打开安全支付链接 ↗") : task.pay_url ? "链接协议不安全，已阻止打开" : "—"],
      ]),
    );
    if (payUrl) {
      const payButton = h("a", { class: "btn btn-success task-detail-action", href: payUrl, target: "_blank", rel: "noopener noreferrer nofollow" }, "打开支付页面 ↗");
      dialog.footer.prepend(payButton);
    }
    if (!task.finished) {
      const stop = h("button", { class: "btn btn-danger-outline task-detail-action", type: "button" }, "停止任务");
      stop.addEventListener("click", () => stopTask(task.id, stop));
      dialog.footer.prepend(stop);
    }
    const lines = list(task.result_lines);
    const resultSection = card("执行结果", lines.length ? `${lines.length} 条结果记录` : "暂无最终结果");
    resultSection.body.append(lines.length ? h("ol", { class: "result-lines" }, lines.map((line) => h("li", {}, str(line)))) : h("p", { class: "muted" }, "任务完成后将在此显示订单与通知结果。"));
    const logs = list(task.logs);
    const logSection = card("运行日志", logs.length ? `最近 ${logs.length} 条` : "暂无日志");
    logSection.body.append(h("pre", { class: "log-viewer", text: logs.length ? logs.map((line) => typeof line === "string" ? line : JSON.stringify(line)).join("\n") : "暂无日志输出" }));
    const paramsSection = card("任务参数", "本次启动时使用的完整参数");
    paramsSection.body.append(h("pre", { class: "code-block", text: JSON.stringify(task.params || {}, null, 2) }));
    dialog.body.append(resultSection.element, logSection.element, paramsSection.element);
  }

  async function copyText(text, successMessage = "已复制") {
    try {
      await navigator.clipboard.writeText(text);
      toast(successMessage, "success");
    } catch (_) {
      const area = h("textarea", { class: "clipboard-fallback" });
      area.value = text;
      document.body.append(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      toast(copied ? successMessage : "复制失败，请手动复制", copied ? "success" : "error");
    }
  }

  async function openStartWizard(preselectedConfigId = null) {
    const dialog = openDialog({ title: "启动抢票任务", subtitle: "同一配置可批量应用到多个已登录账号", size: "xl" });
    dialog.body.append(loadingState("正在准备配置与账号…"));
    let configs;
    let accounts;
    try {
      const [configData, accountData] = await Promise.all([api("/api/configs"), api("/api/accounts")]);
      configs = list(configData.configs);
      accounts = list(accountData.accounts);
      state.configs = configs;
      state.accounts = accounts;
    } catch (error) {
      clear(dialog.body).append(errorState(error, () => { dialog.close(); openStartWizard(preselectedConfigId); }));
      dialog.footer.append(h("button", { class: "btn btn-secondary", type: "button", onclick: () => dialog.close() }, "取消"));
      return;
    }
    const launch = {
      stage: "select",
      configId: preselectedConfigId ?? (configs[0] && configs[0].id) ?? "",
      phones: [],
      allowDuplicates: false,
      prepared: [],
      results: null,
    };
    const content = h("div", { class: "start-wizard" });
    clear(dialog.body).append(content);
    const cancel = h("button", { class: "btn btn-ghost", type: "button", onclick: () => dialog.close() }, "取消");
    const back = h("button", { class: "btn btn-secondary", type: "button" }, "← 返回选择");
    const primary = h("button", { class: "btn btn-primary", type: "button" }, "准备所选账号 →");

    function render() {
      clear(content);
      back.classList.toggle("hidden", launch.stage !== "prepare");
      primary.classList.toggle("hidden", launch.stage === "results");
      clear(dialog.footer).append(cancel, h("div", { class: "footer-spacer" }), back, primary);
      if (launch.stage === "select") renderSelection();
      else if (launch.stage === "prepare") renderPreparation();
      else renderStartResults();
    }

    function renderSelection() {
      primary.disabled = !configs.length;
      primary.textContent = "准备所选账号 →";
      const configSelect = select({ value: str(launch.configId), onchange: (event) => { launch.configId = event.target.value; } }, configs.map((config) => ({
        value: str(config.id), label: `${str(config.name, "未命名")} · ${str(config.params && config.params.goods_name, "商品")}`,
      })));
      const accountBox = h("div", { class: "account-picker" });
      const loggedAccounts = accounts.filter((account) => bool(account.logged_in));
      if (!loggedAccounts.length) accountBox.append(emptyState("没有已登录账号", "请先在账号页面登录或检查账号状态。", h("button", { class: "btn btn-secondary", type: "button", onclick: () => { dialog.close(); navigate("accounts"); } }, "前往账号管理")));
      loggedAccounts.forEach((account) => {
        const phone = str(account.phone);
        const control = input({ type: "checkbox", checked: launch.phones.includes(phone), onchange: (event) => {
          launch.phones = event.target.checked ? [...new Set([...launch.phones, phone])] : launch.phones.filter((item) => item !== phone);
          updateCount();
        } });
        accountBox.append(h("label", { class: "account-picker-item" }, control,
          h("span", { class: "avatar avatar-small" }, str(account.nickname, phone).slice(0, 1)),
          h("span", {}, h("strong", {}, str(account.nickname, "未设置昵称")), h("small", {}, phone)),
          badge("已登录", "success")));
      });
      const selectedCount = h("span", { class: "selection-count" });
      const updateCount = () => { selectedCount.textContent = `已选择 ${launch.phones.length} 个账号`; };
      updateCount();
      content.append(
        h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "LAUNCH"), h("h3", {}, "选择配置与账号"), h("p", {}, "每个账号会先独立读取地址、购买人与核销要求。")),
        configs.length ? field("任务配置", configSelect, "", true) : emptyState("没有任务配置", "请先创建并保存任务配置。", h("button", { class: "btn btn-primary", type: "button", onclick: () => { dialog.close(); openConfigWizard(); } }, "新建配置")),
        h("div", { class: "picker-heading" }, h("h4", {}, "已登录账号"), selectedCount),
        accountBox,
        checkbox("允许重复任务", launch.allowDuplicates, (event) => { launch.allowDuplicates = event.target.checked; }, "允许相同账号、商品与 SKU 同时运行多个任务"),
      );
    }

    primary.addEventListener("click", () => {
      if (launch.stage === "select") prepareAccounts();
      else if (launch.stage === "prepare") startAccounts();
    });
    back.addEventListener("click", () => { launch.stage = "select"; render(); });

    async function prepareAccounts() {
      if (!launch.configId) return toast("请选择任务配置", "warning");
      if (!launch.phones.length) return toast("请至少选择一个已登录账号", "warning");
      primary.disabled = true;
      primary.textContent = "逐账号准备中…";
      launch.prepared = launch.phones.map((phone) => ({ phone, loading: true, ok: false, data: null, error: "", selectedBuyers: [] }));
      launch.stage = "prepare";
      render();
      primary.disabled = true;
      primary.textContent = "正在准备…";
      await Promise.all(launch.prepared.map(async (item) => {
        try {
          const data = await api("/api/tasks/prepare", { body: { config_id: normalizeId(launch.configId), phone: item.phone } });
          item.ok = true;
          item.data = data;
          item.addressId = defaultAddressId(data.addresses);
          item.writeOffPhone = str(data.default_write_off_phone);
          item.selectedBuyers = list(data.buyers).filter((buyer) => bool(buyer.is_selected)).map((buyer) => buyer.buyer_id ?? buyer.id);
        } catch (error) {
          item.ok = false;
          item.error = errorMessage(error);
        } finally {
          item.loading = false;
        }
      }));
      if (launch.stage !== "prepare") return;
      render();
    }

    function renderPreparation() {
      primary.textContent = "确认并启动任务";
      const loading = launch.prepared.some((item) => item.loading);
      primary.disabled = loading || !launch.prepared.some((item) => item.ok);
      primary.textContent = loading ? "正在准备账号…" : "确认并启动任务";
      content.append(
        h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "PREPARE"), h("h3", {}, "完善账号私有信息"), h("p", {}, "准备结果因账号和商品而异；准备失败的账号不会包含在启动请求中。")),
      );
      launch.prepared.forEach((item) => {
        const section = h("section", { class: `prepare-account${item.ok ? "" : " prepare-error"}` },
          h("header", {}, h("div", {}, h("strong", {}, item.phone), item.data && item.data.info ? h("small", {}, str(item.data.info.name)) : null),
            item.loading ? badge("准备中", "info") : item.ok ? badge("已就绪", "success") : badge("准备失败", "danger")));
        if (item.loading) section.append(loadingState("正在读取账号要求…"));
        else if (!item.ok) section.append(h("p", { class: "notice notice-error" }, item.error));
        else renderPreparedAccount(section, item);
        content.append(section);
      });
    }

    function renderPreparedAccount(section, item) {
      const data = item.data || {};
      const addresses = list(data.addresses);
      if (data.needs_address) {
        const addressSelect = select({ value: str(item.addressId || ""), onchange: (event) => { item.addressId = event.target.value; } }, addresses.length ? [
          { value: "", label: "请选择收货地址" },
          ...addresses.map((address) => ({ value: str(address.id ?? address.address_id), label: `${str(address.user_name)} · ${str(address.province)}${str(address.city)}${str(address.region)}${str(address.detail)}${bool(address.is_default) ? "（默认）" : ""}` })),
        ] : [{ value: "", label: "该账号暂无收货地址" }]);
        section.append(field("收货地址", addressSelect, addresses.length ? "当前商品需要收货地址。" : "请先在账号详情中添加地址，再重新准备。", true));
      }
      if (data.needs_write_off) {
        section.append(field("核销手机号", input({ type: "tel", value: item.writeOffPhone, placeholder: "请输入接收核销凭证的手机号", oninput: (event) => { item.writeOffPhone = event.target.value; } }), "当前券类商品需要核销手机号。", true));
      }
      if (data.needs_buyers) {
        const buyers = list(data.buyers);
        const required = num(data.buyer_required_count, 0);
        const limit = num(data.buyer_limit, 0);
        const buyerBox = h("div", { class: "buyer-picker" });
        if (!buyers.length) buyerBox.append(h("p", { class: "notice notice-warning" }, "该账号没有实名购买人，请先在账号详情中添加。"));
        buyers.forEach((buyer) => {
          const id = buyer.buyer_id ?? buyer.id;
          const control = input({ type: "checkbox", checked: item.selectedBuyers.some((selected) => String(selected) === String(id)), onchange: (event) => {
            if (event.target.checked) {
              if (limit > 0 && item.selectedBuyers.length >= limit) {
                event.target.checked = false;
                return toast(`最多可选择 ${limit} 位购买人`, "warning");
              }
              item.selectedBuyers.push(id);
            } else item.selectedBuyers = item.selectedBuyers.filter((selected) => String(selected) !== String(id));
            count.textContent = `已选 ${item.selectedBuyers.length} 位`;
          } });
          buyerBox.append(h("label", { class: "buyer-picker-item" }, control,
            h("span", {}, h("strong", {}, str(buyer.reg_real_name ?? buyer.name, "未命名")), h("small", {}, `${regTypeName(buyer.reg_type)} · ID ${str(id)}`))));
        });
        const count = h("span", { class: "selection-count" }, `已选 ${item.selectedBuyers.length} 位`);
        section.append(h("div", { class: "buyer-section" },
          h("div", { class: "picker-heading" }, h("h4", {}, "实名购买人", h("span", { class: "required" }, " *")), count),
          h("p", { class: "field-hint" }, `${required > 0 ? `必须选择 ${required} 位` : "至少选择 1 位"}${limit > 0 ? `，最多 ${limit} 位` : ""}。`),
          buyerBox));
      }
      if (!data.needs_address && !data.needs_write_off && !data.needs_buyers) section.append(h("p", { class: "notice notice-success" }, "该账号无需额外信息，可以直接启动。"));
    }

    async function startAccounts() {
      const accountsPayload = [];
      for (const item of launch.prepared.filter((entry) => entry.ok)) {
        const data = item.data || {};
        if (data.needs_address && !item.addressId) return toast(`账号 ${item.phone} 尚未选择收货地址`, "warning");
        if (data.needs_write_off && !str(item.writeOffPhone).trim()) return toast(`账号 ${item.phone} 尚未填写核销手机号`, "warning");
        if (data.needs_buyers) {
          const required = num(data.buyer_required_count, 0);
          const limit = num(data.buyer_limit, 0);
          const count = item.selectedBuyers.length;
          if (!count) return toast(`账号 ${item.phone} 尚未选择购买人`, "warning");
          if (required > 0 && count !== required) return toast(`账号 ${item.phone} 必须选择 ${required} 位购买人，当前为 ${count} 位`, "warning");
          if (limit > 0 && count > limit) return toast(`账号 ${item.phone} 最多选择 ${limit} 位购买人`, "warning");
        }
        const payload = { phone: item.phone };
        if (data.needs_address) payload.address_id = normalizeId(item.addressId);
        if (data.needs_buyers) payload.buyer_ids = item.selectedBuyers.map(normalizeId);
        if (data.needs_write_off) payload.write_off_phone = str(item.writeOffPhone).trim();
        accountsPayload.push(payload);
      }
      if (!accountsPayload.length) return toast("没有可启动的账号", "warning");
      await withBusy(primary, async () => {
        try {
          const data = await api("/api/tasks/start", { body: {
            config_id: normalizeId(launch.configId),
            accounts: accountsPayload,
            allow_duplicates: launch.allowDuplicates,
          } });
          launch.results = list(data.results);
          launch.stage = "results";
          render();
          await pollTasks();
          const succeeded = launch.results.filter((result) => result.ok).length;
          toast(`启动完成：${succeeded} 个成功，${launch.results.length - succeeded} 个失败`, succeeded ? "success" : "warning", 7000);
        } catch (error) {
          toast(errorMessage(error), "error");
        }
      }, "正在启动…");
    }

    function renderStartResults() {
      content.append(h("div", { class: "wizard-section-heading" }, h("span", { class: "eyebrow" }, "STARTED"), h("h3", {}, "启动结果"), h("p", {}, "任务已在本地后台执行，关闭此窗口不会中断。")));
      const results = h("div", { class: "result-list" });
      launch.results.forEach((result) => results.append(h("div", { class: "result-item start-result-item" },
        h("div", {}, h("strong", {}, str(result.phone)), result.task_id !== undefined ? h("small", {}, `任务 #${str(result.task_id)}`) : null),
        h("div", {}, badge(result.ok ? "已启动" : "未启动", result.ok ? "success" : "danger"), h("p", {}, str(result.message, result.ok ? "启动成功" : "启动失败"))),
        result.task_id !== undefined ? h("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: () => openTaskDetail(result.task_id) }, "查看详情") : null)));
      const failedPrepare = launch.prepared.filter((item) => !item.ok);
      failedPrepare.forEach((item) => results.append(h("div", { class: "result-item start-result-item" },
        h("div", {}, h("strong", {}, item.phone), h("small", {}, "准备阶段")),
        h("div", {}, badge("未启动", "danger"), h("p", {}, item.error)))));
      content.append(results,
        h("div", { class: "dialog-bottom-actions" },
          h("button", { class: "btn btn-secondary", type: "button", onclick: () => { launch.stage = "select"; launch.results = null; render(); } }, "再次启动"),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => { dialog.close(); navigate("tasks"); } }, "查看运行任务")));
    }

    render();
  }

  function defaultAddressId(addresses) {
    const items = list(addresses);
    const preferred = items.find((address) => bool(address.is_default)) || items[0];
    return preferred ? preferred.id ?? preferred.address_id : "";
  }

  // ---------------------------------------------------------------------------
  // 工具
  // ---------------------------------------------------------------------------

  async function renderTools(renderId) {
    const questionCard = card("测试拉题", "直接读取题目，不提交答案，也不会创建订单");
    const phoneSelect = select({}, [{ value: "", label: "正在读取账号…" }]);
    const goodsInput = input({ type: "text", placeholder: "商品 ID 或分享链接", required: true });
    const fetchButton = h("button", { class: "btn btn-primary", type: "submit" }, "读取题目");
    const questionResult = h("div", { class: "tool-result" });
    const form = h("form", { class: "stack-form" },
      h("div", { class: "form-grid form-grid-2" }, field("已登录账号", phoneSelect, "", true), field("商品", goodsInput, "支持分享链接自动提取。", true)),
      h("div", { class: "form-actions" }, fetchButton), questionResult);
    questionCard.body.append(form);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const id = extractGoodsId(goodsInput.value);
      if (!phoneSelect.value) return toast("请选择账号", "warning");
      if (!id) return toast("请输入有效商品 ID 或分享链接", "warning");
      clear(questionResult).append(loadingState("正在拉取题目…"));
      withBusy(fetchButton, async () => {
        try {
          const data = await api("/api/questions/fetch", { body: { phone: phoneSelect.value, goods_id: normalizeId(id) } });
          renderQuestions(questionResult, data.questions);
        } catch (error) {
          clear(questionResult).append(errorState(error));
        }
      }, "拉取中…");
    });

    const connectionCard = card("连接与通知", "测试当前全局设置，结果由本地服务返回");
    const proxyButton = h("button", { class: "btn btn-secondary", type: "button" }, "测试代理提取");
    const serverButton = h("button", { class: "btn btn-secondary", type: "button" }, "测试 Server酱");
    proxyButton.addEventListener("click", () => runSimpleTest(proxyButton, "/api/settings/test-proxy", "代理测试"));
    serverButton.addEventListener("click", () => runSimpleTest(serverButton, "/api/settings/test-serverchan", "Server酱测试"));
    connectionCard.body.append(h("div", { class: "tool-test-grid" },
      h("div", { class: "tool-test-item" }, h("div", {}, h("strong", {}, "代理提取链接"), h("p", {}, "验证代理提取、格式与网络连接。")), proxyButton),
      h("div", { class: "tool-test-item" }, h("div", {}, h("strong", {}, "Server酱³"), h("p", {}, "向当前 SendKey 对应微信发送测试通知。")), serverButton)));

    const notifyCard = card("本机通知测试", "播放蜂鸣、音频或 TTS；测试可能持续指定时长");
    const notifyMode = select({}, [["beep", "蜂鸣提示"], ["audio", "播放音频"], ["tts", "TTS 朗读"]]);
    const audioInput = input({ type: "text", placeholder: "服务端本地音频文件路径" });
    const textInput = input({ type: "text", value: "抢到了，请尽快支付", placeholder: "TTS 朗读文本" });
    const duration = input({ type: "number", min: 1, max: 60, step: 1, value: 5 });
    const audioField = field("音频文件", audioInput, "仅播放音频模式使用。");
    const textField = field("朗读文本", textInput, "仅 TTS 模式使用。");
    const dynamicFields = h("div", { class: "form-grid form-grid-2" });
    const updateNotifyFields = () => {
      clear(dynamicFields);
      if (notifyMode.value === "audio") dynamicFields.append(audioField);
      if (notifyMode.value === "tts") dynamicFields.append(textField);
      dynamicFields.append(field("测试时长（秒）", duration, "1–60 秒；可随时停止。"));
    };
    notifyMode.addEventListener("change", updateNotifyFields);
    updateNotifyFields();
    const testNotify = h("button", { class: "btn btn-primary", type: "button" }, "播放测试");
    const stopNotify = h("button", { class: "btn btn-danger-outline", type: "button" }, "停止播放");
    testNotify.addEventListener("click", () => withBusy(testNotify, async () => {
      const body = { mode: notifyMode.value, duration: num(duration.value, 5) };
      if (notifyMode.value === "audio") {
        if (!audioInput.value.trim()) return toast("请输入音频文件路径", "warning");
        body.audio_file = audioInput.value.trim();
      }
      if (notifyMode.value === "tts") {
        if (!textInput.value.trim()) return toast("请输入 TTS 朗读文本", "warning");
        body.text = textInput.value.trim();
      }
      try {
        const data = await api("/api/settings/test-notify", { body });
        toast(data && data.message ? data.message : "通知测试已启动", "success");
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    }, "启动中…"));
    stopNotify.addEventListener("click", () => withBusy(stopNotify, async () => {
      try {
        await api("/api/settings/stop-notify", { body: {} });
        toast("已请求停止通知播放", "success");
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    }, "停止中…"));
    notifyCard.body.append(h("div", { class: "stack-form" }, field("通知模式", notifyMode), dynamicFields, h("div", { class: "form-actions" }, testNotify, stopNotify)));

    view.append(pageIntro("诊断工具", "验证拉题、代理与通知链路。测试不会自动创建订单。"), h("div", { class: "tools-grid" }, questionCard.element, h("div", { class: "stack-layout" }, connectionCard.element, notifyCard.element)));
    try {
      const data = await api("/api/accounts");
      if (renderId !== state.renderId) return;
      state.accounts = list(data.accounts);
      const logged = state.accounts.filter((account) => bool(account.logged_in));
      clear(phoneSelect);
      if (!logged.length) phoneSelect.append(h("option", { value: "" }, "暂无已登录账号"));
      logged.forEach((account) => phoneSelect.append(h("option", { value: str(account.phone) }, `${str(account.nickname, "未命名")} · ${str(account.phone)}`)));
    } catch (error) {
      if (error.status !== 401) {
        clear(phoneSelect).append(h("option", { value: "" }, "账号读取失败"));
        toast(errorMessage(error), "error");
      }
    }
  }

  function renderQuestions(container, questions) {
    clear(container);
    const items = list(questions);
    if (!items.length) {
      container.append(emptyState("未返回题目", "接口调用成功，但没有可展示的题目。商品可能未开放答题。"));
      return;
    }
    const wrapper = h("div", { class: "question-list" }, h("p", { class: "muted" }, `共读取 ${items.length} 道题`));
    items.forEach((question, index) => {
      const id = question.id ?? question.question_id ?? question.qid;
      const stem = question.question ?? question.question_name ?? question.title ?? question.content ?? question.question_text ?? question.stem;
      const options = question.options ?? question.option_list ?? question.answers ?? [];
      const optionBox = h("div", { class: "question-options" });
      if (Array.isArray(options)) {
        options.forEach((option, optionIndex) => {
          if (option && typeof option === "object") {
            const optionId = option.id ?? option.option_id ?? option.answer_id;
            const label = option.text ?? option.content ?? option.name ?? option.option ?? option.answer ?? option.answer_name;
            optionBox.append(h("div", { class: "question-option" },
              h("span", { class: "option-index" }, String.fromCharCode(65 + optionIndex)),
              h("span", {}, str(label, JSON.stringify(option))),
              optionId !== undefined ? h("code", {}, `ID ${str(optionId)}`) : null));
          } else optionBox.append(h("div", { class: "question-option" }, h("span", { class: "option-index" }, String.fromCharCode(65 + optionIndex)), h("span", {}, str(option))));
        });
      } else if (options && typeof options === "object") {
        Object.entries(options).forEach(([key, value]) => optionBox.append(h("div", { class: "question-option" }, h("code", {}, key), h("span", {}, typeof value === "object" ? JSON.stringify(value) : str(value)))));
      }
      wrapper.append(h("article", { class: "question-item" },
        h("div", { class: "question-heading" }, h("span", { class: "question-number" }, String(index + 1).padStart(2, "0")), h("h4", {}, str(stem, `题目 ${index + 1}`)), id !== undefined ? badge(`题目 ID ${str(id)}`, "neutral") : null),
        optionBox,
        !stem && !options.length ? h("pre", { class: "code-block", text: JSON.stringify(question, null, 2) }) : null));
    });
    container.append(wrapper);
  }

  function runSimpleTest(button, path, title) {
    return withBusy(button, async () => {
      try {
        const data = await api(path, { body: {} });
        resultDialog(title, data);
      } catch (error) {
        toast(`${title}失败：${errorMessage(error)}`, "error");
      }
    }, "测试中…");
  }

  // ---------------------------------------------------------------------------
  // 设置与 WebUI
  // ---------------------------------------------------------------------------

  async function renderSettings(renderId) {
    view.append(loadingState("正在读取全局设置…"));
    try {
      const data = await api("/api/settings");
      if (renderId !== state.renderId || state.route !== "settings") return;
      const settings = data.settings || {};
      clear(view);
      view.append(pageIntro("全局设置", "敏感字段留空会保持原值；只有勾选清除才会移除已保存凭据。"));
      const deepseek = card("DeepSeek 自动答题", "API 凭据与模型服务配置");
      const apiKey = sensitiveField(deepseek.body, {
        key: "deepseek_api_key", label: "API Key", configured: settings.deepseek_api_key_configured,
        preview: settings.deepseek_api_key_preview || settings.deepseek_api_key_preview_text || settings.deepseek_api_key_preview,
        placeholder: "留空保持已保存的 API Key",
      });
      const baseUrl = input({ type: "url", value: str(settings.deepseek_base_url, "https://api.deepseek.com"), placeholder: "https://api.deepseek.com" });
      const model = input({ type: "text", value: str(settings.deepseek_model), placeholder: "模型名称" });
      deepseek.body.append(h("div", { class: "form-grid form-grid-2" }, field("Base URL", baseUrl), field("模型", model)));
      deepseek.body.append(h("p", { class: "notice notice-warning" }, "答题材料会发送给所配置的模型服务，请勿放入不必要的个人信息。"));

      const defaults = card("任务默认参数", "新建配置时使用的延迟、重试、支付和提醒偏好");
      const fields = {
        default_refresh_delay_ms: input({ type: "number", min: 0, step: 1, value: num(settings.default_refresh_delay_ms, 500) }),
        default_order_delay_ms: input({ type: "number", min: 0, step: 1, value: num(settings.default_order_delay_ms, 500) }),
        default_max_retries: input({ type: "number", min: 0, step: 1, value: num(settings.default_max_retries, 0) }),
        default_answer_time_seconds: input({ type: "number", min: 0.001, max: 3600, step: 0.1, value: num(settings.default_answer_time_seconds, 6) }),
        default_answer_retries: input({ type: "number", min: 0, step: 1, value: num(settings.default_answer_retries, 3) }),
      };
      const payType = select({ value: str(settings.default_pay_type, "2") }, [["1", "微信"], ["2", "支付宝"]]);
      const notifySetting = normalizeDefaultNotify(settings.default_notify_mode);
      const notifyMode = select({ value: notifySetting }, [["0", "不播放"], ["1", "蜂鸣提示"], ["2", "播放音频"], ["3", "TTS 朗读"]]);
      const uiMode = select({ value: str(settings.ui_mode, "auto") }, [["auto", "自动检测"], ["gui", "图形界面（新终端）"], ["headless", "无界面（后台多任务）"]]);
      defaults.body.append(
        h("div", { class: "form-grid form-grid-3" },
          field("默认刷新延迟（ms）", fields.default_refresh_delay_ms),
          field("默认下单延迟（ms）", fields.default_order_delay_ms),
          field("默认最大重试", fields.default_max_retries, "0 表示无限。")),
        h("div", { class: "form-grid form-grid-3" },
          field("默认答题用时（秒）", fields.default_answer_time_seconds),
          field("默认答题次数", fields.default_answer_retries, "0 表示无限。"),
          field("默认支付方式", payType)),
        h("div", { class: "form-grid form-grid-2" }, field("默认抢到提醒", notifyMode), field("终端启动界面模式", uiMode, "Web 任务始终由本地后台任务管理器运行。")),
      );

      const credentials = card("代理与 Server酱", "全局复用的可选服务凭据");
      const proxy = sensitiveField(credentials.body, {
        key: "proxy_extract_url", label: "代理提取链接", configured: settings.proxy_extract_url_configured,
        placeholder: "留空保持已保存的提取链接",
      });
      const serverchan = sensitiveField(credentials.body, {
        key: "serverchan_sendkey", label: "Server酱³ SendKey", configured: settings.serverchan_sendkey_configured,
        placeholder: "留空保持已保存的 SendKey",
      });

      const saveButton = h("button", { class: "btn btn-primary", type: "button" }, "保存全局设置");
      saveButton.addEventListener("click", () => withBusy(saveButton, async () => {
        const values = {
          deepseek_base_url: baseUrl.value.trim(),
          deepseek_model: model.value.trim(),
          default_refresh_delay_ms: num(fields.default_refresh_delay_ms.value),
          default_order_delay_ms: num(fields.default_order_delay_ms.value),
          default_max_retries: num(fields.default_max_retries.value),
          default_answer_time_seconds: num(fields.default_answer_time_seconds.value),
          default_answer_retries: num(fields.default_answer_retries.value),
          default_pay_type: payType.value,
          default_notify_mode: notifyMode.value,
          ui_mode: uiMode.value,
        };
        const clearKeys = [];
        for (const sensitive of [apiKey, proxy, serverchan]) {
          if (sensitive.input.value.trim()) values[sensitive.key] = sensitive.input.value.trim();
          if (sensitive.clear.checked) clearKeys.push(sensitive.key);
        }
        if (clearKeys.some((key) => values[key])) {
          toast("同一敏感字段不能同时填写新值并勾选清除", "warning");
          return;
        }
        try {
          await api("/api/settings", { body: { values, clear: clearKeys } });
          toast("全局设置已保存", "success");
          renderRoute();
        } catch (error) {
          toast(errorMessage(error), "error");
        }
      }, "保存中…"));
      defaults.body.append(h("div", { class: "form-actions" }, saveButton));

      view.append(h("div", { class: "settings-grid" }, deepseek.element, defaults.element, credentials.element), webuiSettingsForm(data.webui || settings.webui || {}));
    } catch (error) {
      if (renderId !== state.renderId || error.status === 401) return;
      clear(view).append(errorState(error, renderRoute));
    }
  }

  function normalizeDefaultNotify(value) {
    const raw = String(value ?? "1");
    return ({ none: "0", beep: "1", audio: "2", tts: "3" })[raw] || (["0", "1", "2", "3"].includes(raw) ? raw : "1");
  }

  function sensitiveField(parent, options) {
    const control = input({ type: "password", value: "", autocomplete: "off", placeholder: options.placeholder || "留空保持不变" });
    const clearControl = input({ type: "checkbox" });
    control.addEventListener("input", () => { if (control.value) clearControl.checked = false; });
    clearControl.addEventListener("change", () => { if (clearControl.checked) control.value = ""; });
    const status = badge(options.configured ? "已配置" : "未配置", options.configured ? "success" : "neutral");
    const wrapper = h("div", { class: "sensitive-field" },
      h("div", { class: "sensitive-heading" }, h("span", { class: "field-label" }, options.label), status),
      options.preview ? h("p", { class: "field-hint" }, `当前预览：${options.preview}`) : null,
      control,
      h("label", { class: "check-inline" }, clearControl, h("span", {}, "清除已保存值")),
      h("p", { class: "field-hint" }, "出于安全考虑，后端不会返回原始值；留空且不清除即保持不变。"));
    parent.append(wrapper);
    return { key: options.key, input: control, clear: clearControl };
  }

  function webuiSettingsForm(webui) {
    const section = card("WebUI 服务", "修改监听或密码后，Web 服务将自动重启");
    const enabled = input({ type: "checkbox", checked: webui.enabled !== false });
    const host = input({ type: "text", value: str(webui.host, "127.0.0.1"), required: true });
    const port = input({ type: "number", min: 1, max: 65535, step: 1, value: num(webui.port, 8080), required: true });
    const password = input({ type: "password", value: "", autocomplete: "new-password", placeholder: webui.password_configured ? "留空保持当前密码" : "留空表示不设置密码" });
    section.body.append(
      h("div", { class: "notice notice-warning" }, "监听 0.0.0.0 或其他非回环地址会允许远程设备访问，请务必同时设置强密码。修改后服务会重启；密码变化可能要求重新登录。"),
      h("div", { class: "webui-current" },
        h("span", {}, "当前状态"), badge(webui.running ? "运行中" : "未运行", webui.running ? "success" : "neutral"),
        h("code", {}, str(webui.url, `${str(webui.host, "—")}:${str(webui.port, "—")}`))),
      h("div", { class: "form-grid form-grid-2" }, field("监听地址", host, "本地仅访问建议 127.0.0.1。", true), field("端口", port, "1–65535", true)),
      field("新的访问密码", password, "留空保持当前密码配置不变。"),
      checkbox("启用 WebUI 服务", enabled.checked, (event) => { enabled.checked = event.target.checked; }, "关闭后当前连接可能在保存后断开"),
      webui.last_error ? h("p", { class: "notice notice-error" }, webui.last_error) : null,
    );
    const save = h("button", { class: "btn btn-primary", type: "button" }, "保存并重启 WebUI");
    save.addEventListener("click", () => withBusy(save, async () => {
      const hostValue = host.value.trim();
      const portValue = num(port.value, 0);
      if (!hostValue || portValue < 1 || portValue > 65535) return toast("请填写有效监听地址和端口", "warning");
      const remote = hostValue !== "127.0.0.1" && hostValue !== "localhost" && hostValue !== "::1";
      if (remote && !webui.password_configured && !password.value) {
        if (!await confirmDialog({ title: "远程访问未设置密码", message: "当前将允许远程监听，但尚未配置访问密码。确定继续吗？", confirmText: "仍要保存", danger: true })) return;
      } else if (!await confirmDialog({ title: "重启 WebUI 服务", message: "保存后 Web 服务会重启，当前页面可能短暂无法连接。确定继续吗？", detail: "若监听地址或端口改变，请使用新地址重新打开页面。", confirmText: "保存并重启" })) return;
      const body = { enabled: enabled.checked, host: hostValue, port: portValue };
      if (password.value) body.password = password.value;
      try {
        await api("/api/webui", { body });
        toast("WebUI 设置已提交，服务正在重启", "success", 8000);
        password.value = "";
      } catch (error) {
        toast(errorMessage(error), "error");
      }
    }, "提交中…"));
    section.body.append(h("div", { class: "form-actions" }, save));
    return section.element;
  }

  // ---------------------------------------------------------------------------
  // 全局事件与启动
  // ---------------------------------------------------------------------------

  $("#login-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const password = $("#login-password").value;
    const error = $("#login-error");
    if (!password) {
      error.textContent = "请输入访问密码";
      error.classList.remove("hidden");
      return;
    }
    withBusy($("#login-submit"), async () => {
      try {
        const data = await api("/api/login", { body: { password } });
        state.csrf = str(data.csrf, "");
        state.authenticated = true;
        error.classList.add("hidden");
        $("#login-password").value = "";
        $("#login-screen").classList.add("hidden");
        $("#app").classList.remove("hidden");
        renderRoute();
        startTaskPolling();
        toast("登录成功", "success");
      } catch (requestError) {
        error.textContent = errorMessage(requestError);
        error.classList.remove("hidden");
        $("#login-password").select();
      }
    }, "验证中…");
  });

  $("#logout-button").addEventListener("click", async () => {
    try {
      await api("/api/logout", { method: "POST", body: {} });
    } catch (error) {
      if (error.status !== 401) toast(errorMessage(error), "warning");
    } finally {
      handleUnauthorized();
    }
  });

  $$(".nav-item[data-route]").forEach((item) => item.addEventListener("click", () => navigate(item.dataset.route)));
  $("#active-tasks-button").addEventListener("click", () => navigate("tasks"));
  $("#menu-button").addEventListener("click", () => setSidebar(!$("#sidebar").classList.contains("open")));
  $("#sidebar-backdrop").addEventListener("click", () => setSidebar(false));
  window.addEventListener("hashchange", () => { if (state.authenticated) renderRoute(); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (state.authenticated) startTaskPolling();
    } else stopTaskPolling();
  });
  window.addEventListener("resize", () => {
    if (window.innerWidth > 900) setSidebar(false);
  });

  initializeSession();
})();
