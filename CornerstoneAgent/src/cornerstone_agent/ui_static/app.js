(function () {
  "use strict";

  var pollTimer = null;
  var lastConfigJson = null;
  var lastInstruments = [];
  var lastCatalog = [];
  var draftJobs = [];
  var draftInstruments = null;
  var lastTsPayload = null;
  var selectedSampleId = null;
  var tsApplyGen = 0;
  var lastLatestBundle = null;

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setBanner(id, text, kind) {
    var el = $(id);
    if (!el) return;
    if (!text) {
      el.className = "banner hidden";
      el.textContent = "";
      return;
    }
    el.className = "banner " + (kind || "");
    el.textContent = text;
  }

  function formatUptime(sec) {
    sec = Math.max(0, parseInt(sec, 10) || 0);
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    if (h > 0) return h + "h " + m + "m";
    if (m > 0) return m + "m " + s + "s";
    return s + "s";
  }

  function formatRel(iso) {
    if (!iso) return "—";
    var t = Date.parse(iso);
    if (isNaN(t)) return iso;
    var d = Math.max(0, Math.floor((Date.now() - t) / 1000));
    if (d < 5) return "刚刚";
    if (d < 60) return d + "s 前";
    if (d < 3600) return Math.floor(d / 60) + "m 前";
    if (d < 86400) return Math.floor(d / 3600) + "h 前";
    return Math.floor(d / 86400) + "d 前";
  }

  function levelClass(level) {
    if (level === "ok") return "level-ok";
    if (level === "warn") return "level-warn";
    if (level === "error") return "level-error";
    return "level-unknown";
  }

  function levelLabel(level) {
    if (level === "ok") return "● 全部可达";
    if (level === "warn") return "● 部分异常";
    if (level === "error") return "● 不可用";
    return "● —";
  }

  function rowDot(row) {
    if (row.online && row.bridge_reachable) return "ok";
    if (row.online || row.bridge_reachable) return "warn";
    return "err";
  }

  function capsLabel(caps) {
    caps = caps || [];
    if (!caps.length) return "—";
    var p0 = ["get_status", "get_sets", "get_set_reps"];
    var hasP0 = p0.every(function (c) { return caps.indexOf(c) >= 0; });
    var hasP1 = caps.indexOf("collect") >= 0;
    if (hasP0 && hasP1) return "P0+P1";
    if (hasP0) return "P0";
    return caps.length + " caps";
  }

  function bridgeVersionLabel(row) {
    var vers = (row && row.versions) || {};
    var v = vers.bridge || row.bridge_version || "";
    v = String(v || "").trim();
    return v || "—";
  }

  async function fetchJson(url, opts) {
    var res = await fetch(url, opts || {});
    var data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = { ok: false, error: "invalid_json", status: res.status };
    }
    return { res: res, data: data };
  }

  function renderOverview(data) {
    var orch = data.orchestrator || {};
    var idn = data.identity || {};
    var sum = data.summary || {};
    var level = sum.level || "unknown";

    $("hdr-lab").textContent = idn.lab_id || "—";
    $("hdr-ver").textContent = "v" + (orch.version || "—");
    var lvl = $("hdr-level");
    lvl.className = "level-pill " + levelClass(level);
    lvl.textContent = levelLabel(level);

    $("sum-orch").textContent = data.ok ? "OK" : "FAIL";
    $("sum-online").textContent = (sum.online || 0) + " / " + (sum.instruments_total || 0);
    $("sum-bridge").textContent = (sum.bridge_ok || 0) + " / " + (sum.instruments_total || 0);
    $("sum-hb").textContent = (orch.heartbeat_interval_s || "—") + "s";
    $("sum-ttl").textContent = (orch.online_ttl_s || "—") + "s";
    $("sum-uptime").textContent = formatUptime(orch.uptime_s);

    $("ft-listen").textContent = orch.listen || "—";
    $("ft-config").textContent = orch.config_path || "—";
    $("ft-config").title = orch.config_path || "";

    var tbody = $("inst-tbody");
    tbody.innerHTML = "";
    var rows = data.instruments || [];
    lastInstruments = rows;
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="muted">暂无仪器</td></tr>';
    } else {
      rows.forEach(function (row) {
        var tr = document.createElement("tr");
        var iid = row.instrument_id || "";
        var url = row.bridge_url || "";
        var bver = bridgeVersionLabel(row);
        tr.innerHTML =
          '<td><span class="dot ' + rowDot(row) + '" title="' +
          escapeHtml((row.online ? "online" : "offline") + " / bridge " + (row.bridge_reachable ? "ok" : "down")) +
          '"></span></td>' +
          "<td><strong>" + escapeHtml(iid) + "</strong></td>" +
          '<td class="mono muted">' + escapeHtml(row.agent_id || "—") + "</td>" +
          '<td class="mono url-cell" title="' + escapeHtml(url) + '">' + escapeHtml(url || "—") + "</td>" +
          '<td class="mono" title="bridge_version">' + escapeHtml(bver) + "</td>" +
          '<td title="' + escapeHtml(row.last_seen || "") + '">' + escapeHtml(formatRel(row.last_seen)) + "</td>" +
          "<td>" + escapeHtml(capsLabel(row.capabilities)) + "</td>" +
          '<td class="col-act"><button type="button" class="btn sm" data-ping="' +
          escapeHtml(iid) + '">探测</button> <button type="button" class="btn sm" data-ts="' +
          escapeHtml(iid) + '">时序</button></td>';
        tbody.appendChild(tr);
      });
    }

    $("status-meta").textContent =
      "更新 " + (data.fetched_at || "") + " · " + rows.length + " 台";
    setBanner("status-banner", "", "");
  }

  async function refreshStatus() {
    try {
      var out = await fetchJson("/api/ui/overview");
      if (!out.data || !out.data.ok) {
        setBanner("status-banner", (out.data && out.data.error) || "overview 失败", "err");
        return;
      }
      renderOverview(out.data);
    } catch (e) {
      setBanner("status-banner", String(e.message || e), "err");
    }
  }

  async function pingOne(instrumentId) {
    var out = await fetchJson("/api/ui/instruments/ping", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instrument_id: instrumentId }),
    });
    return out.data;
  }

  async function pingAll() {
    var btn = $("btn-ping-all");
    btn.disabled = true;
    try {
      var overview = await fetchJson("/api/ui/overview");
      var rows = (overview.data && overview.data.instruments) || [];
      var ok = 0;
      var fail = 0;
      for (var i = 0; i < rows.length; i++) {
        var r = await pingOne(rows[i].instrument_id);
        if (r && r.ok && r.bridge_reachable) ok++;
        else fail++;
      }
      setBanner(
        "status-banner",
        "探测完成：可达 " + ok + " · 失败 " + fail,
        fail ? "err" : "ok"
      );
      await refreshStatus();
    } catch (e) {
      setBanner("status-banner", String(e.message || e), "err");
    } finally {
      btn.disabled = false;
    }
  }

  function fillKv(el, pairs) {
    el.innerHTML = "";
    pairs.forEach(function (p) {
      var dt = document.createElement("dt");
      dt.textContent = p[0];
      var dd = document.createElement("dd");
      dd.textContent = p[1] == null || p[1] === "" ? "—" : String(p[1]);
      el.appendChild(dt);
      el.appendChild(dd);
    });
  }

  function readJobsFromEditor() {
    return draftJobs.map(function (j) {
      return {
        id: String(j.id || "").trim(),
        enabled: !!j.enabled,
        label: String(j.label || j.id || "").trim(),
        endpoints: (j.endpoints || []).slice(),
        interval_s: Number(j.interval_s) || 300,
        retention_days: Number(j.retention_days) || 30,
        scope: j.scope === "single" ? "single" : "all",
        instrument_ids: (j.instrument_ids || []).slice(),
      };
    }).filter(function (j) { return j.id && j.endpoints.length; });
  }

  function renderJobsEditor() {
    var host = $("jobs-editor");
    if (!host) return;
    var catalog = lastCatalog.length ? lastCatalog : [];
    var insts = draftInstruments != null
      ? draftInstruments
      : ((lastConfigJson && lastConfigJson.instruments) || lastInstruments || []);
    host.innerHTML = "";
    if (!draftJobs.length) {
      host.innerHTML = '<p class="muted">暂无任务。点「添加任务」或保存默认 Widgets / Ambients。</p>';
    }
    draftJobs.forEach(function (job, idx) {
      var card = document.createElement("div");
      card.className = "job-card";
      var epsHtml = catalog.map(function (c) {
        var checked = (job.endpoints || []).indexOf(c.alias) >= 0 ? " checked" : "";
        return '<label title="' + escapeHtml(c.command + " · " + (c.xml || c.rest || "")) + '">' +
          '<input type="checkbox" data-job="' + idx + '" data-ep="' + escapeHtml(c.alias) + '"' + checked + "/> " +
          escapeHtml(c.label) +
          ' <span class="job-cmd">' + escapeHtml(c.command) + "</span></label>";
      }).join("");
      var instHtml = insts.map(function (row) {
        var iid = row.instrument_id || row;
        var checked = (job.instrument_ids || []).indexOf(iid) >= 0 ? " checked" : "";
        return '<label><input type="checkbox" data-job="' + idx + '" data-iid="' + escapeHtml(iid) + '"' + checked + "/> " +
          escapeHtml(iid) + "</label>";
      }).join("");
      card.innerHTML =
        '<div class="job-head">' +
          '<label>id <input type="text" data-field="id" data-job="' + idx + '" value="' + escapeHtml(job.id || "") + '"/></label>' +
          '<label>名称 <input type="text" data-field="label" data-job="' + idx + '" value="' + escapeHtml(job.label || "") + '"/></label>' +
          '<label>周期(s) <input type="number" min="5" data-field="interval_s" data-job="' + idx + '" value="' + escapeHtml(job.interval_s || 300) + '"/></label>' +
          '<label>有效期(天) <input type="number" min="1" data-field="retention_days" data-job="' + idx + '" value="' + escapeHtml(job.retention_days || 30) + '"/></label>' +
          '<label class="check"><input type="checkbox" data-field="enabled" data-job="' + idx + '"' + (job.enabled !== false ? " checked" : "") + "/> 启用</label>" +
          '<button type="button" class="btn" data-del="' + idx + '">删除</button>' +
        "</div>" +
        "<div><strong>查询命令</strong></div>" +
        '<div class="job-eps">' + (epsHtml || '<span class="muted">无清单</span>') + "</div>" +
        '<div class="job-scope">' +
          '<label><input type="radio" name="scope-' + idx + '" data-field="scope" data-job="' + idx + '" value="all"' + (job.scope !== "single" ? " checked" : "") + "/> 全部设备</label>" +
          '<label><input type="radio" name="scope-' + idx + '" data-field="scope" data-job="' + idx + '" value="single"' + (job.scope === "single" ? " checked" : "") + "/> 指定仪器</label>" +
        "</div>" +
        '<div class="job-inst">' + (instHtml || '<span class="muted">配置中无仪器</span>') + "</div>";
      host.appendChild(card);
    });
  }

  function cfgInput(id, label, value, kind) {
    var type = kind || "text";
    return '<label>' + escapeHtml(label) +
      '<input id="' + id + '" type="' + type + '" value="' + escapeHtml(value == null ? "" : value) + '"/></label>';
  }

  function cfgCheck(id, label, checked) {
    return '<label class="check"><span><input id="' + id + '" type="checkbox"' +
      (checked ? " checked" : "") + "/> " + escapeHtml(label) + "</span></label>";
  }

  function cfgSecret(id, label, alreadySet) {
    return '<label>' + escapeHtml(label) +
      '<input id="' + id + '" type="password" value="" autocomplete="new-password" placeholder="' +
      escapeHtml(alreadySet ? "已设置，留空则不修改" : "未设置") + '"/></label>';
  }

  function renderInstrumentRows() {
    var tbody = $("cfg-inst-tbody");
    if (!tbody) return;
    tbody.innerHTML = "";
    draftInstruments.forEach(function (row, idx) {
      var tr = document.createElement("tr");
      tr.innerHTML =
        '<td><input class="cfg-inst-input" data-inst="' + idx + '" data-field="instrument_id" value="' + escapeHtml(row.instrument_id || "") + '"/></td>' +
        '<td><input class="cfg-inst-input" data-inst="' + idx + '" data-field="agent_id" value="' + escapeHtml(row.agent_id || "") + '"/></td>' +
        '<td><input class="cfg-inst-input" data-inst="' + idx + '" data-field="lab_id" value="' + escapeHtml(row.lab_id || "") + '"/></td>' +
        '<td><input class="cfg-inst-input" data-inst="' + idx + '" data-field="org_id" value="' + escapeHtml(row.org_id || "") + '"/></td>' +
        '<td><input class="cfg-inst-input" data-inst="' + idx + '" data-field="bridge_url" value="' + escapeHtml(row.bridge_url || "") + '"/></td>' +
        '<td><button type="button" class="btn" data-del-inst="' + idx + '">删除</button></td>';
      tbody.appendChild(tr);
    });
  }

  function renderConfig(data) {
    lastConfigJson = data;
    var idn = data.identity || {};
    var orch = data.orchestrator || {};
    var priv = data.privacy || {};
    var upd = data.update || {};
    var ts = data.timeseries || {};

    if ($("cfg-identity")) {
      $("cfg-identity").innerHTML =
        cfgInput("cfg-org", "org_id", idn.org_id) +
        cfgInput("cfg-lab", "lab_id", idn.lab_id) +
        cfgInput("cfg-iid", "instrument_id", idn.instrument_id) +
        cfgInput("cfg-agent", "agent_id", idn.agent_id);
    }
    if ($("cfg-orch")) {
      $("cfg-orch").innerHTML =
        cfgInput("cfg-listen-host", "listen_host", orch.listen_host) +
        cfgInput("cfg-listen-port", "listen_port", orch.listen_port, "number") +
        cfgInput("cfg-hb", "heartbeat_s", orch.heartbeat_interval_s, "number") +
        cfgInput("cfg-ttl", "online_ttl_s", orch.online_ttl_s, "number") +
        cfgCheck("cfg-embed", "embed_local_agent", orch.embed_local_agent !== false) +
        cfgInput("cfg-registry", "registry_path", orch.registry_path) +
        cfgInput("cfg-snapshot", "snapshot_dir", orch.snapshot_dir);
    }
    if ($("cfg-privacy")) {
      $("cfg-privacy").innerHTML =
        cfgCheck("cfg-redact", "隐藏样品名称", priv.redact_sample_names !== false) +
        cfgCheck("cfg-zhibao-key", "智宝访问需要密钥", !!priv.zhibao_require_key) +
        cfgSecret("cfg-zhibao-secret", "智宝密钥", !!priv.zhibao_key_set) +
        '<p class="hint">开启后，智宝调用 /v1/tools 须带 Authorization: Bearer 密钥，或请求头 X-Api-Key。运维网页不使用这把密钥。</p>';
    }
    if ($("cfg-update")) {
      $("cfg-update").innerHTML =
        cfgCheck("cfg-update-enabled", "启用检查", upd.enabled !== false) +
        cfgInput("cfg-update-url", "更新地址", upd.share_path) +
        cfgInput("cfg-update-user", "用户名", upd.username) +
        cfgSecret("cfg-update-pass", "密码", !!upd.password_set) +
        cfgInput("cfg-update-enc", "FTP 路径编码", upd.ftp_path_encoding || "gbk") +
        cfgInput("cfg-update-interval", "检查间隔(秒)", upd.check_interval_s || 3600, "number") +
        cfgInput("cfg-update-after", "维护窗口起", upd.apply_after || "") +
        cfgInput("cfg-update-before", "维护窗口止", upd.apply_before || "") +
        cfgCheck("cfg-update-auto", "允许自动安装", !!upd.auto_apply);
    }
    if ($("cfg-ts")) {
      var jobs = ts.jobs || [];
      $("cfg-ts").innerHTML =
        cfgCheck("cfg-ts-enabled", "enabled", ts.enabled !== false) +
        cfgInput("cfg-ts-timeout", "timeout_s", ts.timeout_s, "number") +
        cfgInput("cfg-ts-db", "db_path", ts.db_path) +
        '<p class="hint">任务 ' + jobs.length + ' 个，在下方采集任务里改。</p>';
    }
    lastCatalog = data.catalog || lastCatalog || [];
    draftJobs = (ts.jobs || []).map(function (j) { return Object.assign({}, j, {
      endpoints: (j.endpoints || []).slice(),
      instrument_ids: (j.instrument_ids || []).slice(),
    }); });
    draftInstruments = (data.instruments || []).map(function (row) {
      return {
        instrument_id: row.instrument_id || "",
        agent_id: row.agent_id || "",
        lab_id: row.lab_id || "",
        org_id: row.org_id || "",
        bridge_url: row.bridge_url || "",
      };
    });
    renderJobsEditor();
    renderInstrumentRows();

    var gen = $("btn-cfg-generate");
    if (gen) gen.hidden = !data.needs_generate;
    var where = data.config_path || "";
    var prefix = data.needs_generate ? "尚未生成配置文件 · 将写入 " : "配置文件 · ";
    if (data.loaded_example && data.loaded_from) {
      prefix = "当前加载示例，生成后写入 ";
    }
    $("config-meta").textContent = prefix + where;
    if ($("ft-config") && where) {
      $("ft-config").textContent = where;
      $("ft-config").title = where;
    }
    $("cfg-json").textContent = JSON.stringify(data, null, 2);
    setBanner("config-banner", "", "");
    applyWizard(data);
  }

  var wizardStarted = false;
  var wizardRows = [];

  function applyWizard(data) {
    var wiz = $("cfg-wizard");
    var editor = $("cfg-editor");
    if (!wiz || !editor) return;
    var show = !!data.needs_generate;
    wiz.hidden = !show;
    editor.hidden = show;
    if ($("btn-cfg-save")) $("btn-cfg-save").hidden = show;
    if ($("btn-cfg-generate")) $("btn-cfg-generate").hidden = true;
    if (!show || wizardStarted) return;
    wizardStarted = true;
    var idn = data.identity || {};
    var orch = data.orchestrator || {};
    if ($("wiz-org")) $("wiz-org").value = idn.org_id || "";
    if ($("wiz-lab")) $("wiz-lab").value = idn.lab_id || "";
    if ($("wiz-port")) $("wiz-port").value = orch.listen_port || 8090;
    wizardRows = [{ instrument_id: "", bridge_url: "http://", result: "", ok: null }];
    renderWizardRows();
    showWizardPane("net");
    loadWizardNetwork(data.loaded_example ? "0.0.0.0" : (orch.listen_host || "0.0.0.0"));
  }

  function showWizardPane(name) {
    var net = $("wiz-pane-net");
    var inst = $("wiz-pane-inst");
    if (net) net.hidden = name !== "net";
    if (inst) inst.hidden = name !== "inst";
    var markNet = $("wiz-mark-net");
    var markInst = $("wiz-mark-inst");
    if (markNet) markNet.classList.toggle("active", name === "net");
    if (markInst) markInst.classList.toggle("active", name === "inst");
  }

  function fillWizardHosts(addresses, preferred) {
    var sel = $("wiz-host");
    if (!sel) return;
    var current = sel.value;
    var options = [
      { value: "0.0.0.0", label: "0.0.0.0（全部网卡）" },
      { value: "127.0.0.1", label: "127.0.0.1（仅本机）" },
    ];
    (addresses || []).forEach(function (ip) {
      options.push({ value: ip, label: ip });
    });
    sel.innerHTML = "";
    options.forEach(function (opt) {
      var node = document.createElement("option");
      node.value = opt.value;
      node.textContent = opt.label;
      sel.appendChild(node);
    });
    var want = current || preferred || "0.0.0.0";
    sel.value = want;
    if (!sel.value) sel.value = "0.0.0.0";
  }

  function paintFirewall(fw) {
    var el = $("wiz-fw");
    if (!el) return;
    var host = $("wiz-host") ? $("wiz-host").value : "";
    var text = (fw && fw.message) || "";
    if (host === "127.0.0.1") text += "。仅本机监听时，其他电脑无法访问，不必放行入站。";
    else if (fw && !fw.enabled) text += "。其他电脑要访问运维台，请开通防火墙。";
    el.textContent = text;
  }

  async function loadWizardNetwork(preferredHost) {
    var port = Number($("wiz-port") && $("wiz-port").value) || 8090;
    try {
      var out = await fetchJson("/api/ui/setup/network?port=" + encodeURIComponent(port));
      var data = out.data || {};
      if (!data.ok) {
        setBanner("wiz-net-banner", data.message || data.error || "读取本机网络失败", "err");
        return;
      }
      fillWizardHosts(data.addresses || [], preferredHost || data.listen_host);
      var addrs = data.addresses || [];
      if ($("wiz-addrs")) {
        $("wiz-addrs").textContent = addrs.length
          ? "本机地址：" + addrs.join("、")
          : "没有发现可供其他电脑访问的 IPv4 地址。";
      }
      paintFirewall(data.firewall || {});
      setBanner("wiz-net-banner", "", "");
    } catch (e) {
      setBanner("wiz-net-banner", String(e.message || e), "err");
    }
  }

  function renderWizardRows() {
    var tbody = $("wiz-inst-tbody");
    if (!tbody) return;
    tbody.innerHTML = "";
    wizardRows.forEach(function (row, idx) {
      var tr = document.createElement("tr");
      var klass = row.ok === true ? "wiz-ok" : (row.ok === false ? "wiz-bad" : "");
      tr.innerHTML =
        '<td><input class="cfg-inst-input" data-wiz="' + idx + '" data-field="instrument_id" value="' + escapeHtml(row.instrument_id || "") + '"/></td>' +
        '<td><input class="cfg-inst-input" data-wiz="' + idx + '" data-field="bridge_url" value="' + escapeHtml(row.bridge_url || "") + '"/></td>' +
        '<td class="' + klass + '">' + escapeHtml(row.result || "未测试") + "</td>" +
        '<td><button type="button" class="btn" data-wiz-test="' + idx + '">测试</button> ' +
        '<button type="button" class="btn" data-wiz-del="' + idx + '">删除</button></td>';
      tbody.appendChild(tr);
    });
  }

  function syncWizardRowsFromDom() {
    document.querySelectorAll("#wiz-inst-tbody tr").forEach(function (tr, idx) {
      if (!wizardRows[idx]) return;
      tr.querySelectorAll("input").forEach(function (input) {
        wizardRows[idx][input.getAttribute("data-field")] = input.value;
      });
    });
  }

  async function probeWizardRow(idx) {
    syncWizardRowsFromDom();
    var row = wizardRows[idx];
    if (!row) return;
    row.result = "测试中…";
    row.ok = null;
    renderWizardRows();
    try {
      var out = await fetchJson("/api/ui/setup/probe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bridge_url: row.bridge_url }),
      });
      var data = out.data || {};
      row.result = data.message || data.error || "测试失败";
      row.ok = !!(data.ok && data.bridge_reachable);
    } catch (e) {
      row.result = String(e.message || e);
      row.ok = false;
    }
    renderWizardRows();
  }

  async function generateFromWizard() {
    syncWizardRowsFromDom();
    var org = ($("wiz-org") && $("wiz-org").value || "").trim();
    var lab = ($("wiz-lab") && $("wiz-lab").value || "").trim();
    var host = ($("wiz-host") && $("wiz-host").value || "").trim();
    var port = Number($("wiz-port") && $("wiz-port").value);
    if (!host || !(port >= 1 && port <= 65535)) {
      setBanner("wiz-inst-banner", "监听地址或端口无效", "err");
      return;
    }
    if (!org || !lab) {
      setBanner("wiz-inst-banner", "请填写单位和实验室", "err");
      return;
    }
    var rows = wizardRows.map(function (row) {
      return {
        instrument_id: String(row.instrument_id || "").trim(),
        bridge_url: String(row.bridge_url || "").trim(),
        agent_id: "",
        lab_id: lab,
        org_id: org,
      };
    }).filter(function (row) { return row.instrument_id && row.bridge_url; });
    if (!rows.length) {
      setBanner("wiz-inst-banner", "至少填写一台仪器的编号和 Bridge 地址", "err");
      return;
    }
    var base = lastConfigJson || {};
    var payload = {
      identity: {
        org_id: org,
        lab_id: lab,
        instrument_id: rows[0].instrument_id,
        agent_id: (base.identity && base.identity.agent_id) || "",
      },
      bridge: {
        base_url: rows[0].bridge_url,
        timeout_s: (base.bridge && base.bridge.timeout_s) || 60,
      },
      orchestrator: Object.assign({}, base.orchestrator || {}, {
        listen_host: host,
        listen_port: port,
      }),
      instruments: rows,
      privacy: base.privacy || { redact_sample_names: true },
      timeseries: base.timeseries,
    };
    var btn = $("wiz-generate");
    if (btn) btn.disabled = true;
    try {
      var out = await fetchJson("/api/ui/config/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      var data = out.data || {};
      if (!data.ok) {
        setBanner("wiz-inst-banner", data.message || data.error || "生成失败", "err");
        return;
      }
      var failed = wizardRows.filter(function (row) { return row.ok === false; }).length;
      var extra = (data.restart_required || []).join("；");
      var text = "已生成配置文件" + (data.config_path ? " · " + data.config_path : "");
      if (failed) text += "。有 " + failed + " 台仪器测试未通过";
      if (extra) text += "。" + extra;
      if (data.config) renderConfig(data.config);
      setBanner("config-banner", text, failed ? "" : "ok");
    } catch (e) {
      setBanner("wiz-inst-banner", String(e.message || e), "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function valOf(id) {
    var el = $(id);
    return el ? String(el.value || "").trim() : "";
  }

  function checkedOf(id) {
    var el = $(id);
    return !!(el && el.checked);
  }

  function collectConfigPayload() {
    var ts = (lastConfigJson && lastConfigJson.timeseries) || {};
    return {
      identity: {
        org_id: valOf("cfg-org"),
        lab_id: valOf("cfg-lab"),
        instrument_id: valOf("cfg-iid"),
        agent_id: valOf("cfg-agent"),
      },
      orchestrator: {
        listen_host: valOf("cfg-listen-host"),
        listen_port: Number(valOf("cfg-listen-port")) || 8090,
        heartbeat_interval_s: Number(valOf("cfg-hb")) || 30,
        online_ttl_s: Number(valOf("cfg-ttl")) || 90,
        embed_local_agent: checkedOf("cfg-embed"),
        registry_path: valOf("cfg-registry"),
        snapshot_dir: valOf("cfg-snapshot"),
      },
      privacy: {
        redact_sample_names: checkedOf("cfg-redact"),
        zhibao_require_key: checkedOf("cfg-zhibao-key"),
        zhibao_api_key: valOf("cfg-zhibao-secret"),
      },
      update: {
        enabled: checkedOf("cfg-update-enabled"),
        share_path: valOf("cfg-update-url"),
        username: valOf("cfg-update-user"),
        password: valOf("cfg-update-pass"),
        ftp_path_encoding: valOf("cfg-update-enc") || "gbk",
        check_interval_s: Number(valOf("cfg-update-interval")) || 3600,
        apply_after: valOf("cfg-update-after"),
        apply_before: valOf("cfg-update-before"),
        auto_apply: checkedOf("cfg-update-auto"),
      },
      instruments: (draftInstruments || []).map(function (row) {
        return {
          instrument_id: String(row.instrument_id || "").trim(),
          agent_id: String(row.agent_id || "").trim(),
          lab_id: String(row.lab_id || "").trim(),
          org_id: String(row.org_id || "").trim(),
          bridge_url: String(row.bridge_url || "").trim(),
        };
      }),
      timeseries: {
        enabled: checkedOf("cfg-ts-enabled"),
        timeout_s: Number(valOf("cfg-ts-timeout")) || ts.timeout_s || 90,
        db_path: valOf("cfg-ts-db") || ts.db_path || "agent_timeseries.sqlite3",
        jobs: readJobsFromEditor(),
      },
    };
  }

  async function submitConfig(path, okText) {
    var out = await fetchJson(path, {
      method: path.indexOf("generate") >= 0 ? "POST" : "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectConfigPayload()),
    });
    var d = out.data || {};
    if (!d.ok) {
      var msg = d.message || d.error || "保存失败";
      setBanner("config-banner", msg, "err");
      return;
    }
    var extra = (d.restart_required || []).join("；");
    var text = okText + (d.config_path ? " · " + d.config_path : "");
    if (extra) text += "。 " + extra;
    if (d.config) renderConfig(d.config);
    setBanner("config-banner", text, "ok");
  }

  async function refreshConfig() {
    try {
      var out = await fetchJson("/api/ui/config");
      if (!out.data || !out.data.ok) {
        setBanner("config-banner", (out.data && out.data.error) || "config 失败", "err");
        return;
      }
      renderConfig(out.data);
    } catch (e) {
      setBanner("config-banner", String(e.message || e), "err");
    }
  }

  var PREFERRED_METRICS = [
    "gauge.FurnaceTemperature",
    "gauge.DustFilterTemperature",
    "gauge.CatalystTemperature",
    "gauge.BackPressure",
  ];

  function isGaugeMetric(m) {
    m = String(m || "");
    if (m.indexOf("gauge.") === 0 && m.indexOf(".warning") < 0) return true;
    if (m.indexOf("ambient.") === 0 && m.indexOf(".warning") < 0) return true;
    if (m.indexOf("param.") === 0) {
      var x = m.toLowerCase();
      return /temp|pressure|flow|furnace|catalyst|dust|heater|背压|流量|压力|温度/.test(x);
    }
    return false;
  }

  function gaugesOnly() {
    var el = $("ts-gauges-only");
    return !el || el.checked;
  }

  function filterMetrics(metrics) {
    metrics = metrics || [];
    var job = $("ts-job") ? $("ts-job").value : "";
    if (job === "widgets") {
      var w = metrics.filter(function (m) { return String(m).indexOf("gauge.") === 0; });
      return w.length ? w : metrics.slice();
    }
    if (job === "ambients") {
      var a = metrics.filter(function (m) { return String(m).indexOf("ambient.") === 0; });
      return a.length ? a : metrics.slice();
    }
    if (!gaugesOnly()) return metrics.slice();
    var g = metrics.filter(isGaugeMetric);
    return g.length ? g : metrics.slice();
  }

  function metricLabel(m) {
    if (m.indexOf("gauge.") === 0) return m.slice("gauge.".length);
    if (m.indexOf("ambient.") === 0) return m.slice("ambient.".length);
    return m;
  }

  function ensureInstrumentOption(sel, iid) {
    if (!sel || !iid) return;
    var found = false;
    for (var i = 0; i < sel.options.length; i++) {
      if (sel.options[i].value === iid) found = true;
    }
    if (!found) {
      var opt = document.createElement("option");
      opt.value = iid;
      opt.textContent = iid;
      sel.appendChild(opt);
    }
  }

  function fillInstrumentSelect() {
    var sel = $("ts-instrument");
    if (!sel) return;
    var prev = sel.value;
    sel.innerHTML = "";
    (lastInstruments || []).forEach(function (row) {
      var opt = document.createElement("option");
      opt.value = row.instrument_id;
      opt.textContent = row.instrument_id;
      sel.appendChild(opt);
    });
    if (prev) {
      ensureInstrumentOption(sel, prev);
      sel.value = prev;
    } else if (sel.options.length) {
      sel.selectedIndex = 0;
    }
  }

  function fillJobSelect(jobs) {
    var sel = $("ts-job");
    if (!sel) return;
    var prev = sel.value;
    sel.innerHTML = '<option value="">全部</option>';
    (jobs || []).forEach(function (j) {
      var opt = document.createElement("option");
      opt.value = j.id;
      opt.textContent = (j.label || j.id) + " · " + (j.interval_s || "?") + "s / " + (j.retention_days || "?") + "d";
      sel.appendChild(opt);
    });
    if (prev) sel.value = prev;
    fillSampleJobSelect(jobs);
  }

  function fillSampleJobSelect(jobs) {
    var sel = $("ts-sample-job");
    if (!sel) return;
    var prev = sel.value;
    sel.innerHTML = '<option value="">全部</option>';
    (jobs || []).forEach(function (j) {
      var opt = document.createElement("option");
      opt.value = j.id;
      opt.textContent = j.label || j.id;
      sel.appendChild(opt);
    });
    if (prev) sel.value = prev;
  }

  function jobLabel(id) {
    if (!id) return "";
    var jobs = (lastTsPayload && lastTsPayload.jobs) || [];
    for (var i = 0; i < jobs.length; i++) {
      if (jobs[i].id === id) return jobs[i].label || id;
    }
    return id;
  }

  function sampleJobFilter() {
    var el = $("ts-sample-job");
    return (el && el.value) || "";
  }

  function filteredSamples() {
    var all = (lastTsPayload && lastTsPayload.samples) || [];
    var job = sampleJobFilter();
    if (!job) return all.slice();
    return all.filter(function (r) { return String(r.job_id || "") === job; });
  }

  function tsQueryExtra() {
    var extra = "";
    var job = $("ts-job") && $("ts-job").value;
    if (job) extra += "&job_id=" + encodeURIComponent(job);
    return extra;
  }

  function pickMetric(metrics, current) {
    var pool = filterMetrics(metrics);
    if (current && pool.indexOf(current) >= 0) return current;
    for (var i = 0; i < PREFERRED_METRICS.length; i++) {
      if (pool.indexOf(PREFERRED_METRICS[i]) >= 0) return PREFERRED_METRICS[i];
    }
    var keys = ["furnace", "dust", "catalyst", "backpressure", "pressure", "flow", "temp"];
    for (var k = 0; k < keys.length; k++) {
      for (var j = 0; j < pool.length; j++) {
        if (pool[j].toLowerCase().indexOf(keys[k]) >= 0) return pool[j];
      }
    }
    return pool[0] || "";
  }

  function sampleRowLimit() {
    var el = $("ts-sample-limit");
    var n = parseInt(el && el.value, 10);
    if (n === 20 || n === 50 || n === 100) return n;
    return 10;
  }

  function syncTsScrollHeight() {
    var vis = Math.min(sampleRowLimit(), 10);
    document.documentElement.style.setProperty("--ts-vis-rows", String(vis));
  }

  function renderTsSamples() {
    var stb = $("ts-samples-tbody");
    if (!stb) return;
    var limit = sampleRowLimit();
    var rows = filteredSamples().slice(0, limit);
    stb.innerHTML = "";
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      tr.setAttribute("data-sid", String(row.id || ""));
      if (selectedSampleId && String(row.id) === String(selectedSampleId)) {
        tr.className = "selected";
      }
      tr.innerHTML =
        "<td title=\"" + escapeHtml(row.ts || "") + "\">" + escapeHtml(formatRel(row.ts)) + "</td>" +
        "<td class=\"muted\">" + escapeHtml(jobLabel(row.job_id)) + "</td>" +
        "<td>" + (row.ok ? "OK" : "FAIL") + "</td>" +
        "<td>" + escapeHtml(row.point_count) + "</td>" +
        "<td>" + escapeHtml(row.duration_ms) + "ms</td>";
      stb.appendChild(tr);
    });
    if (!rows.length) {
      stb.innerHTML = '<tr><td colspan="5" class="muted">暂无样本</td></tr>';
    }
    syncTsScrollHeight();
  }

  function formatNumericValue(v) {
    if (v == null || v === "") return "—";
    if (typeof v === "boolean") return String(v);
    var n = Number(v);
    if (isNaN(n) || !isFinite(n)) return String(v);
    if (Number.isInteger(n)) return String(n);
    var a = Math.abs(n);
    if (a >= 1000) return String(Math.round(n));
    if (a >= 100) return n.toFixed(1);
    if (a >= 10) return n.toFixed(2);
    if (a >= 1) return n.toFixed(3);
    return n.toFixed(4);
  }

  function renderLatestPoints(bundle) {
    var ltb = $("ts-latest-tbody");
    var cap = $("ts-latest-caption");
    if (bundle) lastLatestBundle = bundle;
    if (!ltb) return;
    var sample = bundle && bundle.sample;
    var vals = (bundle && bundle.values) || [];
    if (gaugesOnly()) {
      var gvals = vals.filter(function (row) { return isGaugeMetric(row.metric); });
      if (gvals.length) vals = gvals;
    }
    if (cap) {
      if (selectedSampleId && sample) {
        cap.textContent = "选中 · " + formatRel(sample.ts) +
          (sample.job_id ? " · " + jobLabel(sample.job_id) : "");
      } else {
        cap.textContent = "最新";
      }
    }
    ltb.innerHTML = "";
    vals.forEach(function (row) {
      var tr = document.createElement("tr");
      tr.innerHTML =
        '<td class="mono">' + escapeHtml(metricLabel(row.metric)) + "</td>" +
        "<td>" + escapeHtml(formatNumericValue(row.value)) + "</td>" +
        "<td class=\"muted\">" + escapeHtml(row.unit || "") + "</td>";
      ltb.appendChild(tr);
    });
    if (!vals.length) {
      ltb.innerHTML = '<tr><td colspan="3" class="muted">暂无点</td></tr>';
    }
  }

  async function selectSample(id) {
    var gen = ++tsApplyGen;
    selectedSampleId = id;
    renderTsSamples();
    try {
      var out = await fetchJson("/api/ui/timeseries/sample?sample_id=" + encodeURIComponent(id));
      if (gen !== tsApplyGen) return;
      if (!out.data || !out.data.ok) {
        setBanner("ts-banner", (out.data && (out.data.error || out.data.message)) || "读取样本失败", "err");
        return;
      }
      renderLatestPoints(out.data);
    } catch (e) {
      if (gen !== tsApplyGen) return;
      setBanner("ts-banner", String(e.message || e), "err");
    }
  }

  function applySampleJobFilter() {
    if (selectedSampleId) {
      var still = filteredSamples().some(function (r) {
        return String(r.id) === String(selectedSampleId);
      });
      if (!still) {
        selectedSampleId = null;
        renderLatestPoints(lastTsPayload && lastTsPayload.latest);
      }
    }
    renderTsSamples();
  }

  function drawSeries(canvas, series) {
    var empty = $("ts-chart-empty");
    var ctx = canvas.getContext("2d");
    var w = canvas.width;
    var h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    if (!series || !series.length) {
      if (empty) empty.classList.remove("hidden");
      return;
    }
    if (empty) empty.classList.add("hidden");
    var nums = series.map(function (p) {
      var v = p.value;
      if (typeof v === "boolean") return v ? 1 : 0;
      var n = Number(v);
      return isNaN(n) ? null : n;
    }).filter(function (v) { return v !== null; });
    if (!nums.length) {
      if (empty) empty.classList.remove("hidden");
      return;
    }
    var min = Math.min.apply(null, nums);
    var max = Math.max.apply(null, nums);
    if (min === max) {
      min -= 1;
      max += 1;
    }
    var pad = 16;
    ctx.strokeStyle = "#333";
    ctx.beginPath();
    ctx.moveTo(pad, pad);
    ctx.lineTo(pad, h - pad);
    ctx.lineTo(w - pad, h - pad);
    ctx.stroke();
    ctx.strokeStyle = "#c9a227";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    var usable = series.length > 1 ? series.length - 1 : 1;
    series.forEach(function (p, i) {
      var v = p.value;
      if (typeof v === "boolean") v = v ? 1 : 0;
      v = Number(v);
      if (isNaN(v)) return;
      var x = pad + (i / usable) * (w - pad * 2);
      var y = h - pad - ((v - min) / (max - min)) * (h - pad * 2);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.fillStyle = "#9aa0a6";
    ctx.font = "11px sans-serif";
    ctx.fillText(formatNumericValue(max), 2, pad + 4);
    ctx.fillText(formatNumericValue(min), 2, h - 4);
  }

  async function refreshTimeseries(opts) {
    opts = opts || {};
    if (opts.resetSelection) {
      selectedSampleId = null;
      tsApplyGen++;
    }
    var startGen = tsApplyGen;
    if (!$("view-timeseries") || $("view-timeseries").classList.contains("hidden")) return;
    if (!lastInstruments.length) {
      try {
        var ov = await fetchJson("/api/ui/overview");
        if (ov.data && ov.data.instruments) lastInstruments = ov.data.instruments;
      } catch (e) {}
    }
    fillInstrumentSelect();
    var iid = $("ts-instrument").value;
    var hours = $("ts-hours").value || "24";
    var metricWanted = $("ts-metric").value;
    if (!iid) {
      setBanner("ts-banner", "没有可选仪器", "err");
      return;
    }
    try {
      var url = "/api/ui/timeseries?instrument_id=" + encodeURIComponent(iid) + "&hours=" + encodeURIComponent(hours) + tsQueryExtra();
      if (metricWanted) url += "&metric=" + encodeURIComponent(metricWanted);
      var out = await fetchJson(url);
      if (!out.data || !out.data.ok) {
        setBanner("ts-banner", (out.data && (out.data.error || out.data.message)) || "timeseries 失败", "err");
        return;
      }
      var data = out.data;
      fillJobSelect(data.jobs || []);
      var metrics = data.metrics || [];
      var shown = filterMetrics(metrics);
      var msel = $("ts-metric");
      var chosen = pickMetric(metrics, metricWanted);
      msel.innerHTML = "";
      shown.forEach(function (m) {
        var opt = document.createElement("option");
        opt.value = m;
        opt.textContent = metricLabel(m);
        msel.appendChild(opt);
      });
      if (chosen) msel.value = chosen;
      if (chosen && chosen !== data.metric) {
        var out2 = await fetchJson(
          "/api/ui/timeseries?instrument_id=" + encodeURIComponent(iid) +
          "&hours=" + encodeURIComponent(hours) + "&metric=" + encodeURIComponent(chosen) + tsQueryExtra()
        );
        if (out2.data && out2.data.ok) data = out2.data;
      }
      var st = data.stats || {};
      $("ts-sum-n").textContent = st.samples == null ? "—" : st.samples;
      $("ts-sum-ok").textContent = st.ok == null ? "—" : st.ok;
      $("ts-sum-fail").textContent = st.fail == null ? "—" : st.fail;
      $("ts-sum-iv").textContent = (data.interval_s || "—") + "s";
      var last = data.latest && data.latest.sample;
      $("ts-sum-last").textContent = last ? formatRel(last.ts) : "尚无";
      drawSeries($("ts-chart"), data.series || []);
      lastTsPayload = data;
      if (tsApplyGen !== startGen) return;
      renderTsSamples();
      var keep = selectedSampleId && filteredSamples().some(function (r) {
        return String(r.id) === String(selectedSampleId);
      });
      if (!keep) {
        selectedSampleId = null;
        renderLatestPoints(data.latest);
      }

      $("ts-meta").textContent =
        iid + " · " + hours + "h · " + (chosen || "无指标") +
        (last && last.error ? " · last error: " + last.error : "");
      setBanner("ts-banner", "", "");
    } catch (e) {
      setBanner("ts-banner", String(e.message || e), "err");
    }
  }

  function showView(name) {
    ["status", "timeseries", "push", "config"].forEach(function (id) {
      var el = $("view-" + id);
      if (el) el.classList.toggle("hidden", name !== id);
    });
    document.querySelectorAll(".nav-top").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === name);
    });
    if (name !== "push" && pushTimer) {
      clearInterval(pushTimer);
      pushTimer = null;
    }
    if (name === "config") refreshConfig();
    else if (name === "timeseries") refreshTimeseries();
    else if (name === "push") refreshPush();
    else refreshStatus();
  }

  var pushTimer = null;
  var pushOverview = null;

  function pushCheckedIds() {
    return Array.prototype.map.call(document.querySelectorAll(".push-check:checked"), function (el) {
      return el.getAttribute("data-id");
    }).filter(Boolean);
  }

  function renderPush(data) {
    pushOverview = data || {};
    var iu = (lastConfigJson && lastConfigJson.instrument_update) || {};
    var share = $("push-share");
    if (share && document.activeElement !== share) share.value = data.share_path || iu.share_path || "";
    var user = $("push-user");
    if (user && document.activeElement !== user) user.value = data.username || iu.username || "";
    var enc = $("push-enc");
    if (enc && document.activeElement !== enc) enc.value = data.ftp_path_encoding || iu.ftp_path_encoding || "gbk";
    var enabled = $("push-enabled");
    if (enabled && document.activeElement !== enabled) enabled.checked = data.enabled !== false;
    var pers = data.persisted || {};
    var job = data.job || {};
    var meta = "更新源 " + (data.share_path || "未配置");
    if (pers.remote_version) meta += " · 在线 " + pers.remote_version;
    if (job.phase) meta += " · " + job.phase + (job.message ? " " + job.message : "");
    $("push-meta").textContent = meta;
    var tbody = $("push-tbody");
    var hadRows = tbody.children.length > 0;
    var checked = {};
    if (hadRows) pushCheckedIds().forEach(function (id) { checked[id] = true; });
    tbody.innerHTML = "";
    var items = {};
    (job.items || []).forEach(function (it) { items[it.instrument_id] = it; });
    (data.instruments || []).forEach(function (row) {
      var iid = row.instrument_id || "";
      var jobItem = items[iid] || {};
      var tr = document.createElement("tr");
      var state = row.reachable ? "在线" : "离线";
      if (!row.update_api && row.reachable) state += " · 无更新接口";
      if (jobItem.status) state += " · " + jobItem.status + (jobItem.message ? " " + jobItem.message : "");
      tr.innerHTML =
        '<td><input type="checkbox" class="push-check" data-pushable="' + (row.update_api ? "1" : "0") + '" data-id="' + escapeHtml(iid) + '"' +
          ((hadRows ? checked[iid] : row.update_api) ? " checked" : "") + "/></td>" +
        "<td>" + escapeHtml(iid) + "</td>" +
        '<td class="url-cell" title="' + escapeHtml(row.bridge_url || "") + '">' + escapeHtml(row.bridge_url || "") + "</td>" +
        "<td>" + escapeHtml(state) + "</td>" +
        '<td><input type="password" class="push-token" data-id="' + escapeHtml(iid) + '" placeholder="' +
          (row.token_set ? "已设置，留空则清除" : "未设置") + '" autocomplete="new-password"/></td>' +
        '<td><button type="button" class="btn" data-push-token="' + escapeHtml(iid) + '">保存 Token</button></td>';
      tbody.appendChild(tr);
    });
    var phase = String(job.phase || "");
    if (phase === "downloading" || phase === "pushing") {
      if (!pushTimer) pushTimer = setInterval(refreshPush, 3000);
    } else if (pushTimer) {
      clearInterval(pushTimer);
      pushTimer = null;
    }
  }

  async function refreshPush(keepBanner) {
    try {
      var out = await fetchJson("/api/ui/instrument-update");
      if (!out.data || !out.data.ok) {
        setBanner("push-banner", (out.data && (out.data.message || out.data.error)) || "读取失败", "err");
        return;
      }
      if (!keepBanner) setBanner("push-banner", "", "");
      renderPush(out.data);
    } catch (e) {
      setBanner("push-banner", String(e.message || e), "err");
    }
  }

  async function savePushSource() {
    var out = await fetchJson("/api/ui/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        instrument_update: {
          enabled: checkedOf("push-enabled"),
          share_path: valOf("push-share"),
          username: valOf("push-user"),
          password: valOf("push-pass"),
          ftp_path_encoding: valOf("push-enc") || "gbk",
        },
      }),
    });
    var d = out.data || {};
    if (!d.ok) {
      setBanner("push-banner", d.message || d.error || "保存失败", "err");
      return;
    }
    if (d.config) lastConfigJson = d.config;
    var pass = $("push-pass");
    if (pass) pass.value = "";
    setBanner("push-banner", "已保存仪器包更新设置", "ok");
    refreshPush(true);
  }

  async function savePushToken(iid) {
    var input = document.querySelector('.push-token[data-id="' + iid + '"]');
    var token = input ? String(input.value || "") : "";
    var out = await fetchJson("/api/ui/instrument-update/tokens", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tokens: (function () { var o = {}; o[iid] = token; return o; })() }),
    });
    var d = out.data || {};
    if (!d.ok) {
      setBanner("push-banner", d.message || d.error || "保存 Token 失败", "err");
      return;
    }
    setBanner("push-banner", (d.message || "已保存") + " · " + iid, "ok");
    if (d.overview) renderPush(d.overview);
    else refreshPush();
  }

  async function pushSelected() {
    var ids = pushCheckedIds();
    if (!ids.length) {
      setBanner("push-banner", "请先勾选要推送的仪器", "err");
      return;
    }
    if (!window.confirm("把在线的 Cornerstone Mock 安装包推送到：\n" + ids.join("、") + "\n\n仪器侧需要在 Bridge 控制台确认安装。")) return;
    var out = await fetchJson("/api/ui/instrument-update/push", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true, instrument_ids: ids }),
    });
    var d = out.data || {};
    setBanner("push-banner", d.message || d.error || (d.ok ? "已开始推送" : "推送失败"), d.ok ? "ok" : "err");
    refreshPush();
  }

  async function retryPush() {
    if (!window.confirm("只重试上次失败的仪器？")) return;
    var out = await fetchJson("/api/ui/instrument-update/retry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true }),
    });
    var d = out.data || {};
    setBanner("push-banner", d.message || d.error || (d.ok ? "已开始重试" : "重试失败"), d.ok ? "ok" : "err");
    refreshPush();
  }

  function schedulePoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if ($("auto-refresh").checked) {
      pollTimer = setInterval(function () {
        if (!$("view-status").classList.contains("hidden")) refreshStatus();
        else if ($("view-timeseries") && !$("view-timeseries").classList.contains("hidden")) refreshTimeseries();
      }, 10000);
    }
  }

  document.querySelectorAll(".nav-top").forEach(function (btn) {
    btn.addEventListener("click", function () {
      showView(btn.getAttribute("data-view"));
    });
  });

  if ($("btn-push-refresh")) $("btn-push-refresh").addEventListener("click", refreshPush);
  if ($("btn-push-check")) $("btn-push-check").addEventListener("click", async function () {
    var out = await fetchJson("/api/ui/instrument-update/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    var d = out.data || {};
    var check = d.check || d;
    setBanner("push-banner", check.message || d.message || d.error || "检查完成", (check.ok || d.ok) ? "ok" : "err");
    if (d.instruments) renderPush(d);
    else refreshPush();
  });
  if ($("btn-push-go")) $("btn-push-go").addEventListener("click", function () { pushSelected().catch(function (e) { setBanner("push-banner", String(e.message || e), "err"); }); });
  if ($("btn-push-retry")) $("btn-push-retry").addEventListener("click", function () { retryPush().catch(function (e) { setBanner("push-banner", String(e.message || e), "err"); }); });
  if ($("btn-push-all")) $("btn-push-all").addEventListener("click", function () {
    document.querySelectorAll(".push-check").forEach(function (el) {
      el.checked = el.getAttribute("data-pushable") === "1";
    });
  });
  if ($("btn-push-none")) $("btn-push-none").addEventListener("click", function () {
    document.querySelectorAll(".push-check").forEach(function (el) { el.checked = false; });
  });
  if ($("btn-push-save-src")) $("btn-push-save-src").addEventListener("click", function () { savePushSource().catch(function (e) { setBanner("push-banner", String(e.message || e), "err"); }); });
  var pushBody = $("push-tbody");
  if (pushBody) pushBody.addEventListener("click", function (ev) {
    var btn = ev.target.closest ? ev.target.closest("[data-push-token]") : null;
    if (!btn) return;
    savePushToken(btn.getAttribute("data-push-token")).catch(function (e) {
      setBanner("push-banner", String(e.message || e), "err");
    });
  });

  $("btn-refresh").addEventListener("click", refreshStatus);
  $("btn-ping-all").addEventListener("click", pingAll);
  $("auto-refresh").addEventListener("change", schedulePoll);
  $("btn-cfg-refresh").addEventListener("click", refreshConfig);
  $("btn-cfg-copy").addEventListener("click", function () {
    if (!lastConfigJson) return;
    var text = JSON.stringify(lastConfigJson, null, 2);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        function () { setBanner("config-banner", "已复制到剪贴板", "ok"); },
        function () {
          $("cfg-json").hidden = false;
          setBanner("config-banner", "无法写剪贴板，已展开 JSON", "err");
        }
      );
    } else {
      $("cfg-json").hidden = false;
      setBanner("config-banner", "已展开 JSON，请手动复制", "ok");
    }
  });

  async function runConfigWrite(btn, path, okText) {
    if (!btn) return;
    btn.disabled = true;
    try {
      await submitConfig(path, okText);
    } catch (e) {
      setBanner("config-banner", String(e.message || e), "err");
    } finally {
      btn.disabled = false;
    }
  }
  if ($("btn-cfg-generate")) {
    $("btn-cfg-generate").addEventListener("click", function () {
      runConfigWrite($("btn-cfg-generate"), "/api/ui/config/generate", "已生成配置文件");
    });
  }
  if ($("wiz-port")) {
    $("wiz-port").addEventListener("change", function () { loadWizardNetwork(""); });
  }
  if ($("wiz-host")) {
    $("wiz-host").addEventListener("change", function () {
      var fw = $("wiz-fw");
      if (fw) paintFirewall({ message: fw.textContent.split("。")[0], enabled: fw.textContent.indexOf("已放行") >= 0 });
    });
  }
  if ($("wiz-fw-open")) {
    $("wiz-fw-open").addEventListener("click", async function () {
      var btn = $("wiz-fw-open");
      var port = Number($("wiz-port") && $("wiz-port").value);
      btn.disabled = true;
      try {
        var out = await fetchJson("/api/ui/setup/firewall", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ port: port }),
        });
        var data = out.data || {};
        paintFirewall(data);
        setBanner("wiz-net-banner", data.message || (data.ok ? "已开通" : "开通失败"), data.ok ? "ok" : "err");
      } catch (e) {
        setBanner("wiz-net-banner", String(e.message || e), "err");
      } finally {
        btn.disabled = false;
      }
    });
  }
  if ($("wiz-next")) {
    $("wiz-next").addEventListener("click", function () {
      var port = Number($("wiz-port") && $("wiz-port").value);
      if (!(port >= 1 && port <= 65535)) {
        setBanner("wiz-net-banner", "端口须在 1–65535", "err");
        return;
      }
      setBanner("wiz-net-banner", "", "");
      showWizardPane("inst");
    });
  }
  if ($("wiz-back")) {
    $("wiz-back").addEventListener("click", function () { showWizardPane("net"); });
  }
  if ($("wiz-inst-add")) {
    $("wiz-inst-add").addEventListener("click", function () {
      syncWizardRowsFromDom();
      wizardRows.push({ instrument_id: "", bridge_url: "http://", result: "", ok: null });
      renderWizardRows();
    });
  }
  if ($("wiz-test-all")) {
    $("wiz-test-all").addEventListener("click", async function () {
      syncWizardRowsFromDom();
      for (var i = 0; i < wizardRows.length; i++) {
        if (String(wizardRows[i].bridge_url || "").trim()) await probeWizardRow(i);
      }
    });
  }
  if ($("wiz-generate")) {
    $("wiz-generate").addEventListener("click", function () { generateFromWizard(); });
  }
  if ($("wiz-inst-tbody")) {
    $("wiz-inst-tbody").addEventListener("input", function (ev) {
      var input = ev.target;
      if (!input || input.getAttribute("data-wiz") == null) return;
      var idx = Number(input.getAttribute("data-wiz"));
      if (!wizardRows[idx]) return;
      wizardRows[idx][input.getAttribute("data-field")] = input.value;
      wizardRows[idx].result = "";
      wizardRows[idx].ok = null;
    });
    $("wiz-inst-tbody").addEventListener("click", function (ev) {
      var btn = ev.target.closest("button");
      if (!btn) return;
      if (btn.getAttribute("data-wiz-test") != null) probeWizardRow(Number(btn.getAttribute("data-wiz-test")));
      if (btn.getAttribute("data-wiz-del") != null) {
        syncWizardRowsFromDom();
        wizardRows.splice(Number(btn.getAttribute("data-wiz-del")), 1);
        if (!wizardRows.length) wizardRows.push({ instrument_id: "", bridge_url: "http://", result: "", ok: null });
        renderWizardRows();
      }
    });
  }
  if ($("btn-cfg-save")) {
    $("btn-cfg-save").addEventListener("click", function () {
      runConfigWrite($("btn-cfg-save"), "/api/ui/config", "已保存配置");
    });
  }
  if ($("btn-inst-add")) {
    $("btn-inst-add").addEventListener("click", function () {
      var lab = valOf("cfg-lab");
      var org = valOf("cfg-org");
      if (!draftInstruments) draftInstruments = [];
      draftInstruments.push({
        instrument_id: "",
        agent_id: "",
        lab_id: lab,
        org_id: org,
        bridge_url: valOf("cfg-bridge-url") || "http://127.0.0.1:8081",
      });
      renderInstrumentRows();
    });
  }
  if ($("cfg-inst-tbody")) {
    $("cfg-inst-tbody").addEventListener("input", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var idx = parseInt(t.getAttribute("data-inst"), 10);
      var field = t.getAttribute("data-field");
      if (isNaN(idx) || !field || !draftInstruments[idx]) return;
      draftInstruments[idx][field] = t.value;
    });
    $("cfg-inst-tbody").addEventListener("focusout", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      if (t.getAttribute("data-field") === "instrument_id") renderJobsEditor();
    });
    $("cfg-inst-tbody").addEventListener("click", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var del = t.getAttribute("data-del-inst");
      if (del == null) return;
      var idx = parseInt(del, 10);
      if (isNaN(idx)) return;
      draftInstruments.splice(idx, 1);
      renderInstrumentRows();
      renderJobsEditor();
    });
  }

  $("inst-tbody").addEventListener("click", function (ev) {
    var t = ev.target;
    if (!t || !t.getAttribute) return;
    var id = t.getAttribute("data-ping");
    if (id) {
      t.disabled = true;
      pingOne(id).then(function (r) {
        if (r && r.ok) {
          var verBit = r.bridge_version ? " · v" + r.bridge_version : "";
          setBanner(
            "status-banner",
            id + " · " + (r.bridge_reachable ? "Bridge 可达" : "Bridge 不可达") +
              verBit + " · " + (r.bridge_url || ""),
            r.bridge_reachable ? "ok" : "err"
          );
        } else {
          setBanner("status-banner", (r && (r.message || r.error)) || "探测失败", "err");
        }
        return refreshStatus();
      }).finally(function () { t.disabled = false; });
      return;
    }
    var tsId = t.getAttribute("data-ts");
    if (tsId) {
      var sel = $("ts-instrument");
      if (sel) {
        ensureInstrumentOption(sel, tsId);
        sel.value = tsId;
      }
      showView("timeseries");
    }
  });

  if ($("btn-ts-refresh")) {
    $("btn-ts-refresh").addEventListener("click", function () {
      refreshTimeseries({ resetSelection: true });
    });
    function refreshTsReset() {
      refreshTimeseries({ resetSelection: true });
    }
    $("ts-instrument").addEventListener("change", refreshTsReset);
    $("ts-hours").addEventListener("change", refreshTsReset);
    $("ts-metric").addEventListener("change", refreshTsReset);
    if ($("ts-job")) $("ts-job").addEventListener("change", refreshTsReset);
    if ($("ts-sample-limit")) {
      $("ts-sample-limit").addEventListener("change", function () {
        renderTsSamples();
      });
    }
    if ($("ts-sample-job")) {
      $("ts-sample-job").addEventListener("change", applySampleJobFilter);
    }
    if ($("ts-samples-tbody")) {
      $("ts-samples-tbody").addEventListener("click", function (ev) {
        var t = ev.target;
        while (t && t !== this && !(t.getAttribute && t.getAttribute("data-sid"))) {
          t = t.parentNode;
        }
        if (!t || !t.getAttribute) return;
        var sid = t.getAttribute("data-sid");
        if (sid) selectSample(sid);
      });
    }
    if ($("ts-gauges-only")) {
      $("ts-gauges-only").addEventListener("change", function () {
        refreshTimeseries();
        if (lastLatestBundle) renderLatestPoints(lastLatestBundle);
      });
    }
    $("btn-ts-collect").addEventListener("click", async function () {
      var btn = $("btn-ts-collect");
      var iid = $("ts-instrument").value;
      if (!iid) return;
      btn.disabled = true;
      try {
        var payload = { instrument_id: iid };
        var job = $("ts-job") && $("ts-job").value;
        if (job) payload.job_id = job;
        var out = await fetchJson("/api/ui/timeseries/collect-once", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        var d = out.data || {};
        setBanner(
          "ts-banner",
          d.ok
            ? iid + " 已采集 · " + (d.point_count || 0) + " 点 · " + (d.duration_ms || 0) + "ms"
            : (d.error || "采集失败"),
          d.ok ? "ok" : "err"
        );
        await refreshTimeseries();
      } catch (e) {
        setBanner("ts-banner", String(e.message || e), "err");
      } finally {
        btn.disabled = false;
      }
    });
    $("btn-ts-export").addEventListener("click", function () {
      var iid = $("ts-instrument").value;
      var hours = $("ts-hours").value || "24";
      var metric = $("ts-metric").value;
      if (!iid) return;
      var url = "/api/ui/timeseries/export.csv?instrument_id=" + encodeURIComponent(iid) +
        "&hours=" + encodeURIComponent(hours) + tsQueryExtra();
      if (metric) url += "&metric=" + encodeURIComponent(metric);
      window.location.href = url;
    });
  }

  if ($("jobs-editor")) {
    $("jobs-editor").addEventListener("input", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var idx = parseInt(t.getAttribute("data-job"), 10);
      if (isNaN(idx) || !draftJobs[idx]) return;
      var field = t.getAttribute("data-field");
      if (field === "id" || field === "label") draftJobs[idx][field] = t.value;
      if (field === "interval_s" || field === "retention_days") draftJobs[idx][field] = Number(t.value);
    });
    $("jobs-editor").addEventListener("change", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var idx = parseInt(t.getAttribute("data-job"), 10);
      if (isNaN(idx) || !draftJobs[idx]) return;
      var field = t.getAttribute("data-field");
      if (field === "enabled") draftJobs[idx].enabled = !!t.checked;
      if (field === "scope") draftJobs[idx].scope = t.value;
      if (t.getAttribute("data-ep")) {
        var alias = t.getAttribute("data-ep");
        var eps = draftJobs[idx].endpoints || [];
        if (t.checked && eps.indexOf(alias) < 0) eps.push(alias);
        if (!t.checked) eps = eps.filter(function (x) { return x !== alias; });
        draftJobs[idx].endpoints = eps;
      }
      if (t.getAttribute("data-iid")) {
        var iid = t.getAttribute("data-iid");
        var ids = draftJobs[idx].instrument_ids || [];
        if (t.checked && ids.indexOf(iid) < 0) ids.push(iid);
        if (!t.checked) ids = ids.filter(function (x) { return x !== iid; });
        draftJobs[idx].instrument_ids = ids;
      }
    });
    $("jobs-editor").addEventListener("click", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var del = t.getAttribute("data-del");
      if (del == null) return;
      var idx = parseInt(del, 10);
      if (isNaN(idx)) return;
      draftJobs.splice(idx, 1);
      renderJobsEditor();
    });
  }
  if ($("btn-job-add")) {
    $("btn-job-add").addEventListener("click", function () {
      draftJobs.push({
        id: "job-" + (draftJobs.length + 1),
        enabled: true,
        label: "自定义",
        endpoints: ["status-widgets"],
        interval_s: 60,
        retention_days: 7,
        scope: "all",
        instrument_ids: [],
      });
      renderJobsEditor();
    });
  }
  if ($("btn-jobs-save")) {
    $("btn-jobs-save").addEventListener("click", async function () {
      var btn = $("btn-jobs-save");
      btn.disabled = true;
      try {
        var ts = (lastConfigJson && lastConfigJson.timeseries) || {};
        var out = await fetchJson("/api/ui/timeseries/jobs", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            enabled: ts.enabled !== false,
            timeout_s: ts.timeout_s || 90,
            jobs: readJobsFromEditor(),
          }),
        });
        var d = out.data || {};
        if (!d.ok) {
          setBanner("jobs-banner", d.error || d.message || "保存失败", "err");
          return;
        }
        setBanner("jobs-banner", (d.created ? "已生成配置文件并热加载 " : "已保存并热加载 ") + ((d.timeseries && d.timeseries.jobs) || []).length + " 个任务", "ok");
        await refreshConfig();
      } catch (e) {
        setBanner("jobs-banner", String(e.message || e), "err");
      } finally {
        btn.disabled = false;
      }
    });
  }

  showView("status");
  schedulePoll();
})();
