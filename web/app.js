(() => {
  const $ = (id) => document.getElementById(id);
  const KEY_STORE = "wb_checkin_panel_key";
  const THEME_STORE = "wb_checkin_theme";

  const state = {
    view: "accounts",
    addTab: "sms",
    logChannel: "all",
    logPaused: false,
    intlPollTimer: null,
    pollTimer: null,
    accountsById: {},
    usageHints: new Set([
      "chat_5", "desktop", "model_chat_glm5.2", "richmeow_chat", "expert_5",
      "expert_team_use_3", "skill_1", "create_canvas", "template_5", "library_read"
    ]),
  };

  function getKey() { return localStorage.getItem(KEY_STORE) || ""; }
  function setKey(k) { if (k) localStorage.setItem(KEY_STORE, k); else localStorage.removeItem(KEY_STORE); }

  function toast(msg, kind = "ok") {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast " + kind;
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, 3500);
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const k = getKey();
    if (k) headers["Authorization"] = "Bearer " + k;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    if (res.status === 401) {
      $("authModal").hidden = false;
      throw new Error("需要访问密钥");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.message || `HTTP ${res.status}`);
    }
    return data;
  }

  // ---- Theme ----
  function applyTheme(t) {
    document.documentElement.setAttribute("data-theme", t);
    localStorage.setItem(THEME_STORE, t);
  }
  applyTheme(localStorage.getItem(THEME_STORE) || "dark");
  $("btnTheme").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(cur === "dark" ? "light" : "dark");
  };

  // ---- Navigation ----
  const VIEW_TITLES = {
    accounts: "账号总览",
    taskscenter: "任务中心",
    packages: "积分构成",
    config: "定时与配置",
    logs: "运行日志",
  };

  function switchView(v) {
    if (!VIEW_TITLES[v]) v = "accounts";
    state.view = v;
    document.querySelectorAll(".nav a[data-view]").forEach((a) => {
      a.classList.toggle("on", a.dataset.view === v);
    });
    Object.keys(VIEW_TITLES).forEach((k) => {
      const sec = $("view-" + k);
      if (sec) sec.hidden = k !== v;
    });
    $("ttl").textContent = VIEW_TITLES[v];
    if (v === "accounts") loadOverview();
    else if (v === "taskscenter") loadTaskCenter();
    else if (v === "packages") loadPackages();
    else if (v === "config") loadConfig();
    else if (v === "logs") loadLogs();
  }

  document.querySelectorAll(".nav a[data-view]").forEach((a) => {
    a.onclick = (e) => {
      e.preventDefault();
      location.hash = a.dataset.view;
      switchView(a.dataset.view);
    };
  });

  // ---- 1. Accounts Overview ----
  function statusBadge(a) {
    if (a.running) return `<span class="badge warn">执行中...</span>`;
    if (a.status === "ok") return `<span class="badge ok">正常</span>`;
    if (a.status === "restricted") return `<span class="badge bad" title="${esc(a.last_error)}">受限 11140</span>`;
    if (a.status === "channel_blocked") return `<span class="badge bad" title="${esc(a.last_error)}">渠道拦截</span>`;
    if (a.status === "error") return `<span class="badge bad" title="${esc(a.last_error)}">异常</span>`;
    return `<span class="badge dim">未检测</span>`;
  }

  async function loadOverview() {
    try {
      const d = await api("/api/overview");
      $("navPulse").className = "pulse";
      $("navState").textContent = d.queue_running ? "队列执行中" : "服务在线";
      $("navVer").textContent = "v" + d.version;
      $("subMeta").textContent = `${d.stats.total} 账号 · 剩余 ${d.stats.credits_remain} 积分`;

      $("sTotal").textContent = d.stats.total;
      $("sCn").textContent = d.stats.cn;
      $("sIntl").textContent = d.stats.intl;
      $("sOk").textContent = d.stats.ok;
      $("sErr").textContent = d.stats.error;
      $("sCredits").textContent = d.stats.credits_remain;
      $("expHint").textContent = `预警窗口 ${d.stats.warn_days} 天 · 月度套餐月底清零 · 活动赠送 30 天逐笔到期`;

      // Expiring alerts
      if (!d.expiring_alerts.length) {
        $("expNote").textContent = "全部安全";
        $("expList").innerHTML = `<div class="muted">当前无 ${d.stats.warn_days} 天内到期的积分批次</div>`;
      } else {
        $("expNote").textContent = `${d.expiring_alerts.length} 个账号有即将到期积分`;
        $("expList").innerHTML = d.expiring_alerts.map((x) => `
          <div class="inline" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line-soft)">
            <div>
              <span class="badge ${x.region}">${x.region.toUpperCase()}</span>
              <strong style="margin-left:6px">${esc(x.account_name)}</strong>
              <span class="muted" style="margin-left:8px">最近到期：${esc(x.next_expire_at || "-")}</span>
            </div>
            <div class="mono" style="color:var(--warn)">
              ${x.expiring_soon} 分${x.next_expire_days != null ? `（${x.next_expire_days} 天后）` : ""}
            </div>
          </div>
        `).join("");
      }

      // Accounts table
      state.accountsById = {};
      d.accounts.forEach((a) => { state.accountsById[a.id] = a; });
      $("accNote").textContent = `共 ${d.accounts.length} 个账号`;
      if (!d.accounts.length) {
        $("accBody").innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:30px">暂无账号，请点击右上角「添加账号」</td></tr>`;
        return;
      }

      $("accBody").innerHTML = d.accounts.map((a) => {
        const cr = a.credits_remain != null ? a.credits_remain : "-";
        const subCr = (a.monthly_remain != null || a.gift_remain != null)
          ? `<div class="muted mono">月 ${a.monthly_remain ?? 0} / 赠 ${a.gift_remain ?? 0}</div>` : "";
        const errTip = a.last_error ? `<div class="muted" style="color:var(--bad);max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(a.last_error)}">${esc(a.last_error)}</div>` : "";
        const needRelogin = a.status === "error" || /401|过期|token|失效|登录/i.test(a.last_error || "");
        const reloginBtn = needRelogin
          ? `<button class="xs warn-btn" data-act="relogin" data-id="${a.id}" title="凭证已过期或异常，点击重新登录更新 Token">重新登录</button>`
          : "";
        return `<tr>
          <td>
            <div class="inline" style="gap:6px">
              <span class="badge ${a.region}">${a.region.toUpperCase()}</span>
              <strong>${esc(a.name)}</strong>
            </div>
            <div class="muted mono">${esc(a.phone || a.uid || a.token_preview)}</div>
          </td>
          <td>${statusBadge(a)}${errTip}</td>
          <td class="mono"><strong>${cr}</strong>${subCr}</td>
          <td class="mono">${a.streak_days != null ? a.streak_days + " 天" : "-"}</td>
          <td class="muted mono">${esc(a.last_checkin_at ? a.last_checkin_at.replace("T", " ").slice(0, 19) : "-")}</td>
          <td><input type="checkbox" ${a.enabled ? "checked" : ""} data-toggle="${a.id}"></td>
          <td class="c-acts">
            <div class="acts">
              ${reloginBtn}
              <button class="xs primary" data-act="checkin" data-id="${a.id}" ${a.running ? "disabled" : ""}>签到</button>
              <button class="xs" data-act="credits" data-id="${a.id}">积分</button>
              <button class="xs" data-act="refresh" data-id="${a.id}" ${a.has_refresh_token ? "" : "disabled"}>续期</button>
              <button class="xs" data-act="remark" data-id="${a.id}" data-cur="${esc(a.remark)}">备注</button>
              <button class="xs danger" data-act="del" data-id="${a.id}">删除</button>
            </div>
          </td>
        </tr>`;
      }).join("");
    } catch (e) {
      $("navPulse").className = "pulse bad";
      $("navState").textContent = "连接异常";
    }
  }

  $("accBody").onclick = async (e) => {
    const toggleId = e.target.dataset.toggle;
    if (toggleId) {
      try {
        await api(`/api/accounts/${toggleId}`, { method: "PATCH", body: JSON.stringify({ enabled: e.target.checked }) });
        toast("已更新定时启用状态");
      } catch (err) { toast(err.message, "bad"); loadOverview(); }
      return;
    }
    const act = e.target.dataset.act;
    const id = e.target.dataset.id;
    if (!act || !id) return;
    if (act === "relogin") {
      const a = state.accountsById[id];
      if (a) openReloginModal(a);
      return;
    }
    try {
      if (act === "checkin") {
        const r = await api(`/api/accounts/${id}/checkin`, { method: "POST" });
        toast(r.message);
      } else if (act === "credits") {
        toast("正在查询积分...", "warn");
        const r = await api(`/api/accounts/${id}/credits`, { method: "POST" });
        toast(r.ok ? "积分刷新完成" : r.message, r.ok ? "ok" : "bad");
      } else if (act === "refresh") {
        const r = await api(`/api/accounts/${id}/refresh`, { method: "POST" });
        toast(r.message);
      } else if (act === "remark") {
        const val = prompt("请输入新备注：", e.target.dataset.cur || "");
        if (val === null) return;
        await api(`/api/accounts/${id}`, { method: "PATCH", body: JSON.stringify({ remark: val.trim() }) });
        toast("备注已更新");
      } else if (act === "del") {
        if (!confirm("确定删除该账号吗？")) return;
        await api(`/api/accounts/${id}`, { method: "DELETE" });
        toast("账号已删除");
      }
      loadOverview();
    } catch (err) {
      toast(err.message, "bad");
    }
  };

  $("btnExpFold").onclick = () => {
    const pad = $("expPad");
    pad.hidden = !pad.hidden;
    $("btnExpFold").textContent = pad.hidden ? "展开" : "收起";
  };
  $("btnCheckinAll").onclick = async () => {
    try { const r = await api("/api/accounts/checkin-all", { method: "POST" }); toast(r.message); loadOverview(); }
    catch (e) { toast(e.message, "bad"); }
  };
  $("btnSignRetryAll").onclick = async () => {
    try { const r = await api("/api/accounts/sign-retry-all", { method: "POST" }); toast(r.message); loadOverview(); }
    catch (e) { toast(e.message, "bad"); }
  };
  $("btnCreditsAll").onclick = async () => {
    try { const r = await api("/api/accounts/credits-all", { method: "POST" }); toast(r.message); }
    catch (e) { toast(e.message, "bad"); }
  };
  $("btnRefreshAll").onclick = async () => {
    try { const r = await api("/api/accounts/refresh-all", { method: "POST" }); toast(r.message); }
    catch (e) { toast(e.message, "bad"); }
  };

  // ---- 2. Task Center ----
  function checkHeatWarning() {
    const raw = ($("tcTasks").value || "").trim();
    if (!raw) { $("tcHeatWarn").hidden = true; return; }
    const tokens = raw.split(/[,，\s]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);
    const hasUsage = tokens.some((t) => state.usageHints.has(t));
    $("tcHeatWarn").hidden = hasUsage;
  }
  $("tcTasks").oninput = checkHeatWarning;

  async function loadTaskCenter() {
    try {
      const [cat, q, sc] = await Promise.all([
        api("/api/tasks/catalog"),
        api("/api/tasks/queue"),
        api("/api/tasks/scan"),
      ]);
      if (cat.usage_hints) state.usageHints = new Set(cat.usage_hints);
      $("tcPresets").innerHTML = (cat.presets || []).map((p, idx) =>
        `<button class="xs chip" data-preset="${idx}">${esc(p.name)}</button>`
      ).join("");
      $("tcPresets").onclick = (e) => {
        const idx = e.target.dataset.preset;
        if (idx == null) return;
        const p = cat.presets[Number(idx)];
        $("tcTasks").value = p.tasks || "";
        $("tcSkipTasks").value = p.skip_tasks || "";
        checkHeatWarning();
      };
      renderQueue(q);
      renderScans(sc.scans || []);
    } catch (e) { toast(e.message, "bad"); }
  }

  function renderQueue(q) {
    const items = q.items || [];
    if (!items.length) {
      $("qProg").hidden = true;
      $("qList").innerHTML = `<div class="muted pad">暂无正在运行或最近执行的队列记录</div>`;
      return;
    }
    const finished = (q.done || 0) + (q.failed || 0);
    const pct = q.total ? Math.round((finished / q.total) * 100) : 0;
    $("qProg").hidden = false;
    $("qBarFill").style.width = pct + "%";
    $("qProgText").textContent = `${finished}/${q.total} · 成功 ${q.done} · 失败 ${q.failed}`;
    $("qList").innerHTML = items.map((it) => `
      <div class="qrow">
        <span class="badge ${it.region}">${it.region.toUpperCase()}</span>
        <strong>${esc(it.account_name)}</strong>
        <span><i class="qdot ${it.status}"></i>${it.status === "run" ? "执行中" : it.status === "done" ? "已完成" : it.status === "err" ? "异常" : "排队中"}</span>
        <span class="muted">${esc(it.message)}</span>
      </div>
    `).join("");
  }

  function renderScans(scans) {
    if (!scans.length) return;
    $("scanNote").textContent = `已扫描 ${scans.length} 个账号`;
    $("scanList").innerHTML = scans.map((s) => `
      <div style="border-bottom:1px solid var(--line-soft);padding:12px 16px">
        <div class="inline" style="justify-content:space-between;margin-bottom:8px">
          <div>
            <span class="badge ${s.region}">${s.region.toUpperCase()}</span>
            <strong style="margin-left:6px">${esc(s.account_name)}</strong>
            <span class="muted" style="margin-left:8px">待办 ${s.pending_count} · 已领 ${s.done_count}</span>
          </div>
          <span class="muted mono">${esc(s.scanned_at.replace("T", " ").slice(0, 19))}</span>
        </div>
        ${s.error ? `<div class="muted" style="color:var(--bad)">${esc(s.error)}</div>` : ""}
        <div class="chips">
          ${(s.tasks || []).map((t) => {
            const cls = t.status === "claimed" ? "ok" : t.status === "done" ? "warn" : t.status === "readonly" ? "dim" : "cn";
            return `<span class="badge ${cls}" title="${esc(t.code)} ${esc(t.message)}">${esc(t.name)} (${esc(t.progress)})</span>`;
          }).join("") || `<span class="muted">未拉取到任务明细</span>`}
        </div>
      </div>
    `).join("");
  }

  $("btnScanTasks").onclick = async () => {
    $("btnScanTasks").disabled = true;
    try {
      toast("正在扫描全账号任务...", "warn");
      const r = await api("/api/tasks/scan", { method: "POST" });
      renderScans(r.scans || []);
      toast("任务扫描完成");
    } catch (e) { toast(e.message, "bad"); }
    finally { $("btnScanTasks").disabled = false; }
  };

  $("btnRunTasks").onclick = async () => {
    try {
      const r = await api("/api/tasks/run", {
        method: "POST",
        body: JSON.stringify({
          tasks: $("tcTasks").value.trim(),
          skip_tasks: $("tcSkipTasks").value.trim(),
          concurrency: Number($("tcConc").value || 1),
        }),
      });
      toast(r.message);
      renderQueue(r.queue);
    } catch (e) { toast(e.message, "bad"); }
  };

  // ---- 3. Packages ----
  async function loadPackages() {
    try {
      const [pkg, hist] = await Promise.all([api("/api/packages"), api("/api/packages/history")]);
      $("pMonthly").textContent = pkg.summary.monthly_remain;
      $("pGift").textContent = pkg.summary.gift_remain;
      $("pExpiring").textContent = pkg.summary.expiring_soon;
      $("pWarnLabel").textContent = `${pkg.warn_days} 天内到期合计`;

      if (!pkg.accounts.length) {
        $("pkgDetail").innerHTML = `<div class="muted">暂无账号数据</div>`;
      } else {
        $("pkgDetail").innerHTML = pkg.accounts.map((a) => `
          <div style="margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid var(--line-soft)">
            <div class="inline" style="justify-content:space-between;margin-bottom:8px">
              <div>
                <span class="badge ${a.region}">${a.region.toUpperCase()}</span>
                <strong style="margin-left:6px">${esc(a.account_name)}</strong>
                <span class="muted mono" style="margin-left:8px">总余 ${a.credits_remain ?? "-"} · 月包 ${a.monthly_remain ?? 0} · 赠送 ${a.gift_remain ?? 0}</span>
              </div>
              <span class="muted mono">${esc(a.last_credits_at ? a.last_credits_at.replace("T", " ").slice(0, 19) : "未查询")}</span>
            </div>
            ${(a.packages && a.packages.length) ? `
              <table class="acc">
                <thead><tr><th>类型</th><th>剩余 / 总额</th><th>到期时间</th><th>剩余天数</th></tr></thead>
                <tbody>
                  ${a.packages.map((p) => `<tr>
                    <td><span class="badge ${p.type === "monthly" ? "cn" : "ok"}">${p.type === "monthly" ? "月度套餐 · 月底清零" : "活动赠送 · 30天到期"}</span></td>
                    <td class="mono">${p.remain} / ${p.total}</td>
                    <td class="mono">${esc(p.expire_at || "-")}</td>
                    <td class="mono" style="${p.days_left != null && p.days_left <= pkg.warn_days ? "color:var(--warn);font-weight:600" : ""}">${p.days_left != null ? p.days_left + " 天" : "-"}</td>
                  </tr>`).join("")}
                </tbody>
              </table>
            ` : `<div class="muted">暂无有效积分批次明细（可点击「重新查询全部」）</div>`}
          </div>
        `).join("");
      }

      const rows = hist.history || [];
      $("histBody").innerHTML = rows.length ? rows.map((h) => `
        <tr>
          <td class="mono muted">${esc(h.ts.replace("T", " ").slice(0, 19))}</td>
          <td>${esc(h.account_name)}</td>
          <td><span class="badge ${h.region}">${h.region.toUpperCase()}</span></td>
          <td class="mono">${h.remain}</td>
          <td class="mono" style="color:${h.delta > 0 ? "var(--ok)" : h.delta < 0 ? "var(--bad)" : "var(--ink-3)"}">${h.delta > 0 ? "+" + h.delta : h.delta}</td>
          <td class="muted">${esc(h.source)}</td>
        </tr>
      `).join("") : `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">暂无历史记录</td></tr>`;
    } catch (e) { toast(e.message, "bad"); }
  }
  $("btnPkgRefresh").onclick = async () => {
    try { const r = await api("/api/accounts/credits-all", { method: "POST" }); toast(r.message); setTimeout(loadPackages, 2500); }
    catch (e) { toast(e.message, "bad"); }
  };

  // ---- 4. Config ----
  async function loadConfig() {
    try {
      const d = await api("/api/config");
      const c = d.config;
      const st = d.schedules_status || {};
      $("scCnDailyEn").checked = c.schedules.cn_daily.enabled;
      $("scCnDailyCron").value = c.schedules.cn_daily.cron;
      $("scCnDailyNext").textContent = st.cn_daily?.next_run ? "下次：" + st.cn_daily.next_run.replace("T", " ") : "未启用";

      $("scCnNightEn").checked = c.schedules.cn_night.enabled;
      $("scCnNightCron").value = c.schedules.cn_night.cron;
      $("scCnNightNext").textContent = st.cn_night?.next_run ? "下次：" + st.cn_night.next_run.replace("T", " ") : "未启用";

      $("scIntlDailyEn").checked = c.schedules.intl_daily.enabled;
      $("scIntlDailyCron").value = c.schedules.intl_daily.cron;
      $("scIntlDailyNext").textContent = st.intl_daily?.next_run ? "下次：" + st.intl_daily.next_run.replace("T", " ") : "未启用";

      $("scCreditsEn").checked = c.schedules.credits_refresh.enabled;
      $("scCreditsCron").value = c.schedules.credits_refresh.cron;
      $("scCreditsNext").textContent = st.credits_refresh?.next_run ? "下次：" + st.credits_refresh.next_run.replace("T", " ") : "未启用";

      const o = c.task_options;
      $("cfgWhitelist").value = o.tasks_whitelist || "";
      $("cfgBlacklist").value = o.tasks_blacklist || "";
      $("cfgGap").value = o.gap;
      $("cfgMpGap").value = o.mp_gap;
      $("cfgMakeupMax").value = o.makeup_max;
      $("cfgWarnDays").value = o.expiry_warn_days;
      $("cfgNoDesktop").checked = !!o.no_desktop;
      $("cfgChatFallback").checked = !!o.activity_chat_fallback;
      $("cfgIntlModels").value = o.intl_models || "";
      $("cfgIntlNoKeepalive").checked = !!o.intl_no_keepalive;
      $("cfgIntlReportOnly").checked = !!o.intl_report_only;

      $("cfgPassword").value = c.panel_password || "";
      $("cfgTimezone").value = c.timezone || "Asia/Shanghai";

      const n = c.notify;
      $("cfgNotifyMode").value = n.mode || "always";
      $("cfgPushPlus").value = n.pushplus_token || "";
      $("cfgBark").value = n.bark_url || "";
      $("cfgWxToken").value = n.wxpusher_app_token || "";
      $("cfgWxUid").value = n.wxpusher_uid || "";
      $("cfgServerChan").value = n.serverchan_sendkey || "";
      $("cfgWecom").value = n.wecom_webhook || "";
      $("cfgDingtalk").value = n.dingtalk_webhook || "";
      $("cfgDingtalkSecret").value = n.dingtalk_secret || "";
    } catch (e) { toast(e.message, "bad"); }
  }

  async function saveConfig() {
    const payload = {
      panel_password: $("cfgPassword").value.trim(),
      timezone: $("cfgTimezone").value.trim() || "Asia/Shanghai",
      schedules: {
        cn_daily: { enabled: $("scCnDailyEn").checked, cron: $("scCnDailyCron").value.trim() },
        cn_night: { enabled: $("scCnNightEn").checked, cron: $("scCnNightCron").value.trim() },
        intl_daily: { enabled: $("scIntlDailyEn").checked, cron: $("scIntlDailyCron").value.trim() },
        credits_refresh: { enabled: $("scCreditsEn").checked, cron: $("scCreditsCron").value.trim() },
      },
      task_options: {
        tasks_whitelist: $("cfgWhitelist").value.trim(),
        tasks_blacklist: $("cfgBlacklist").value.trim(),
        gap: Number($("cfgGap").value || 1.5),
        mp_gap: Number($("cfgMpGap").value || 45),
        makeup_max: Number($("cfgMakeupMax").value || 1),
        expiry_warn_days: Number($("cfgWarnDays").value || 7),
        no_desktop: $("cfgNoDesktop").checked,
        activity_chat_fallback: $("cfgChatFallback").checked,
        intl_models: $("cfgIntlModels").value.trim(),
        intl_no_keepalive: $("cfgIntlNoKeepalive").checked,
        intl_report_only: $("cfgIntlReportOnly").checked,
      },
      notify: {
        mode: $("cfgNotifyMode").value,
        pushplus_token: $("cfgPushPlus").value.trim(),
        bark_url: $("cfgBark").value.trim(),
        wxpusher_app_token: $("cfgWxToken").value.trim(),
        wxpusher_uid: $("cfgWxUid").value.trim(),
        serverchan_sendkey: $("cfgServerChan").value.trim(),
        wecom_webhook: $("cfgWecom").value.trim(),
        dingtalk_webhook: $("cfgDingtalk").value.trim(),
        dingtalk_secret: $("cfgDingtalkSecret").value.trim(),
      },
    };
    try {
      const r = await api("/api/config", { method: "PUT", body: JSON.stringify(payload) });
      if (payload.panel_password) setKey(payload.panel_password);
      toast(r.warnings?.length ? "已保存，但有 Cron 警告：" + r.warnings.join("; ") : "配置已保存并热生效", r.warnings?.length ? "warn" : "ok");
      loadConfig();
    } catch (e) { toast(e.message, "bad"); }
  }
  $("btnSaveCfg").onclick = saveConfig;
  $("btnSaveCfgTop").onclick = saveConfig;
  $("btnTestNotify").onclick = async () => {
    try { const r = await api("/api/config/test-notify", { method: "POST" }); toast(r.message); }
    catch (e) { toast(e.message, "bad"); }
  };

  // ---- 5. Logs ----
  async function loadLogs() {
    try {
      const q = new URLSearchParams({ channel: state.logChannel, search: $("logSearch").value.trim(), limit: "500" });
      const d = await api("/api/logs?" + q.toString());
      const box = $("logBox");
      const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
      const chMap = { checkin: "签到", task: "任务", notify: "推送", sys: "系统" };
      box.innerHTML = (d.logs || []).map((l) => `
        <div class="ln lv-${l.level}">
          <span class="ts">${esc(l.ts)}</span>
          <i class="lch c-${l.channel}">${chMap[l.channel] || l.channel}</i>
          <span class="msg">${esc(l.message)}</span>
        </div>
      `).join("") || `<div class="muted">暂无日志</div>`;
      if (atBottom) box.scrollTop = box.scrollHeight;
    } catch (e) {}
  }

  $("logChannels").onclick = (e) => {
    const ch = e.target.dataset.ch;
    if (!ch) return;
    state.logChannel = ch;
    document.querySelectorAll("#logChannels .chip").forEach((b) => b.classList.toggle("on", b.dataset.ch === ch));
    loadLogs();
  };
  $("logSearch").oninput = () => loadLogs();
  $("btnLogPause").onclick = () => {
    state.logPaused = !state.logPaused;
    $("btnLogPause").textContent = state.logPaused ? "恢复自动刷新" : "暂停自动刷新";
  };
  $("btnLogClear").onclick = async () => {
    try { await api("/api/logs", { method: "DELETE" }); loadLogs(); toast("日志已清空"); }
    catch (e) { toast(e.message, "bad"); }
  };

  // ---- Add Account Modal ----
  function closeAddModal() {
    $("addModal").hidden = true;
    clearInterval(state.intlPollTimer);
    clearInterval(state.cnOauthPollTimer);
  }
  function setAddTab(tab) {
    state.addTab = tab;
    document.querySelectorAll("#addTabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    ["cn_oauth", "sms", "intl", "import"].forEach((t) => { $("tab-" + t).hidden = t !== tab; });
    $("btnSubmitAdd").hidden = (tab === "intl" || tab === "cn_oauth");
    $("btnSubmitAdd").textContent = tab === "sms" ? "确认登录" : "批量导入";
  }
  function openReloginModal(a) {
    $("addModal").hidden = false;
    $("smsPhone").value = a.phone_raw || "";
    $("smsCode").value = "";
    $("smsRemark").value = a.remark || "";
    $("cnOauthRemark").value = a.remark || "";
    $("intlRemark").value = a.remark || "";
    $("cnOauthUrlBox").hidden = true;
    $("intlUrlBox").hidden = true;
    if (a.region === "intl") {
      setAddTab("intl");
    } else if (a.phone_raw) {
      setAddTab("sms");
      setTimeout(() => $("btnSendSms").focus(), 50);
    } else {
      setAddTab("cn_oauth");
    }
  }
  $("btnAdd").onclick = () => {
    $("smsPhone").value = "";
    $("smsCode").value = "";
    $("smsRemark").value = "";
    $("cnOauthRemark").value = "";
    $("intlRemark").value = "";
    $("cnOauthUrlBox").hidden = true;
    $("intlUrlBox").hidden = true;
    $("addModal").hidden = false;
    setAddTab("cn_oauth");
  };
  $("btnCloseAdd").onclick = closeAddModal;
  $("btnCancelAdd").onclick = closeAddModal;
  $("addTabs").onclick = (e) => { if (e.target.dataset.tab) setAddTab(e.target.dataset.tab); };

  $("btnCnOauthStart").onclick = async () => {
    clearInterval(state.cnOauthPollTimer);
    try {
      const r = await api("/api/login/cn/oauth/start", { method: "POST", body: JSON.stringify({ remark: $("cnOauthRemark").value.trim() }) });
      $("cnOauthUrlLink").href = r.auth_url;
      $("cnOauthUrlBox").hidden = false;
      $("cnOauthStatus").textContent = "等待微信/QQ 扫码授权中（自动轮询）...";
      state.cnOauthPollTimer = setInterval(async () => {
        try {
          const p = await api("/api/login/cn/oauth/poll?state=" + encodeURIComponent(r.state));
          $("cnOauthStatus").textContent = p.message || p.status;
          if (p.status === "done") {
            clearInterval(state.cnOauthPollTimer);
            toast(p.message);
            closeAddModal();
            loadOverview();
          } else if (p.status === "error" || p.status === "expired") {
            clearInterval(state.cnOauthPollTimer);
            toast(p.message, "bad");
          }
        } catch (err) { clearInterval(state.cnOauthPollTimer); }
      }, 2000);
    } catch (e) { toast(e.message, "bad"); }
  };

  $("btnSendSms").onclick = async () => {
    const phone = $("smsPhone").value.trim();
    if (!phone) return toast("请输入手机号", "warn");
    $("btnSendSms").disabled = true;
    try {
      const r = await api("/api/login/cn/send-sms", { method: "POST", body: JSON.stringify({ phone }) });
      toast(r.message);
    } catch (e) { toast(e.message, "bad"); }
    finally { setTimeout(() => { $("btnSendSms").disabled = false; }, 3000); }
  };

  $("btnIntlStart").onclick = async () => {
    clearInterval(state.intlPollTimer);
    try {
      const r = await api("/api/login/intl/start", { method: "POST", body: JSON.stringify({ remark: $("intlRemark").value.trim() }) });
      $("intlUrlLink").href = r.auth_url;
      $("intlUrlBox").hidden = false;
      $("intlStatus").textContent = "等待浏览器授权中（每秒自动轮询）...";
      state.intlPollTimer = setInterval(async () => {
        try {
          const p = await api("/api/login/intl/poll?state=" + encodeURIComponent(r.state));
          $("intlStatus").textContent = p.message || p.status;
          if (p.status === "done") {
            clearInterval(state.intlPollTimer);
            toast(p.message);
            closeAddModal();
            loadOverview();
          } else if (p.status === "error" || p.status === "expired") {
            clearInterval(state.intlPollTimer);
            toast(p.message, "bad");
          }
        } catch (err) { clearInterval(state.intlPollTimer); }
      }, 1500);
    } catch (e) { toast(e.message, "bad"); }
  };

  $("btnSubmitAdd").onclick = async () => {
    try {
      if (state.addTab === "sms") {
        const r = await api("/api/login/cn/verify", {
          method: "POST",
          body: JSON.stringify({
            phone: $("smsPhone").value.trim(),
            sms_code: $("smsCode").value.trim(),
            remark: $("smsRemark").value.trim(),
          }),
        });
        toast(r.message);
        closeAddModal();
        loadOverview();
      } else if (state.addTab === "import") {
        const r = await api("/api/accounts/import", {
          method: "POST",
          body: JSON.stringify({ text: $("importText").value }),
        });
        if (r.errors?.length) toast(`新增 ${r.added} 更新 ${r.updated}，错误：${r.errors[0]}`, "warn");
        else toast(`导入成功：新增 ${r.added} 个，更新 ${r.updated} 个`);
        if (r.added || r.updated) { closeAddModal(); loadOverview(); }
      }
    } catch (e) { toast(e.message, "bad"); }
  };

  // ---- Auth Modal & Global Refresh ----
  $("btnAuthSubmit").onclick = async () => {
    setKey($("authInput").value.trim());
    $("authModal").hidden = true;
    switchView(state.view);
  };
  $("btnRefresh").onclick = () => switchView(state.view);

  async function boot() {
    const initial = (location.hash || "#accounts").replace("#", "");
    switchView(initial);
    state.pollTimer = setInterval(() => {
      if (document.hidden) return;
      if (state.view === "accounts") loadOverview();
      else if (state.view === "taskscenter") api("/api/tasks/queue").then(renderQueue).catch(() => {});
      else if (state.view === "logs" && !state.logPaused) loadLogs();
    }, 3500);
  }
  boot();
})();
