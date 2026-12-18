"use strict";
const $ = id => document.getElementById(id);
const switches = ["auto_paste", "autostart", "sound"];
let state, selected, editing = false, busy = false, pinDirty = false, pairedPinDirty = false, toastTimer, lastList, lastHistory;
let activeTab = "settings";
let detailId = null;
let revision = 0;

function message(text, error = false) {
  clearTimeout(toastTimer);
  $("message").hidden = !text;
  $("message").textContent = text || "";
  $("message").classList.toggle("error", error);
  if (text) toastTimer = setTimeout(() => { $("message").hidden = true; }, error ? 4800 : 1800);
}

function showKeys() {
  const keys = $("keys");
  keys.replaceChildren();
  $("hotkey").classList.toggle("recording", editing);
  $("reset").hidden = editing || state.settings.hotkey === state.default_hotkey;
  if (editing) {
    keys.textContent = "Нажмите сочетание…";
    return;
  }
  const parts = state.settings.hotkey.split("+");
  keys.classList.toggle("many", parts.length > 3);
  for (const key of parts) {
    if (keys.childNodes.length) keys.append("+");
    const cap = document.createElement("kbd");
    cap.textContent = key;
    keys.append(cap);
  }
  $("hotkey").setAttribute("aria-label", "Изменить сочетание " + state.settings.hotkey);
}

function closeHistoryDetail() {
  detailId = null;
  $("history-detail").hidden = true;
  $("detail-image").src = "";
  $("detail-text").textContent = "";
  $("detail-image-wrap").hidden = true;
  $("detail-text-wrap").hidden = true;
  $("detail-truncated").hidden = true;
}

function setTab(tab) {
  activeTab = tab;
  closeHistoryDetail();
  const inDevices = !$("devices").hidden;
  $("tabs").hidden = inDevices;
  $("settings").hidden = inDevices || tab !== "settings";
  $("history").hidden = inDevices || tab !== "history";
  $("tab-settings").classList.toggle("active", tab === "settings");
  $("tab-history").classList.toggle("active", tab === "history");
  $("tab-settings").setAttribute("aria-selected", String(tab === "settings"));
  $("tab-history").setAttribute("aria-selected", String(tab === "history"));
  if (tab === "history" && state) renderHistory();
}

async function openHistoryDetail(itemId) {
  if (!state || busy) return;
  busy = true;
  try {
    const res = await window.pywebview.api.history_detail(itemId);
    if (res.error) {
      message(res.error, true);
      return;
    }
    detailId = res.id;
    $("detail-title").textContent = res.direction === "in" ? "↓ От " + res.peer : "↑ На " + res.peer;
    $("detail-meta").textContent = res.time + " · " + res.meta + (res.kind === "image" ? " · " + res.summary : "");
    $("detail-image-wrap").hidden = res.kind !== "image";
    $("detail-text-wrap").hidden = res.kind !== "text";
    if (res.kind === "image") {
      $("detail-image").src = res.preview || "";
      $("detail-text").textContent = "";
      $("detail-truncated").hidden = true;
      $("detail-open").textContent = "Открыть";
    } else {
      $("detail-image").src = "";
      $("detail-text").textContent = res.text || "";
      $("detail-truncated").hidden = !res.truncated;
      $("detail-open").textContent = "В блокноте";
    }
    $("tabs").hidden = true;
    $("settings").hidden = true;
    $("history").hidden = true;
    $("devices").hidden = true;
    $("history-detail").hidden = false;
  } catch {
    message("Не удалось открыть запись.", true);
  } finally {
    busy = false;
  }
}

function render(next) {
  const prev = state;
  state = next;
  if (!prev || state.settings.hotkey !== prev.settings.hotkey) showKeys();
  for (const key of switches) $(key).checked = state.settings[key];
  if (document.activeElement !== $("pin") && !pinDirty) {
    $("pin").value = state.settings.pin || "";
    $("pin-save").hidden = true;
  }
  if (document.activeElement !== $("paired-pin") && !pairedPinDirty) {
    $("paired-pin").value = state.settings.pin || "";
    $("paired-pin-save").hidden = true;
  }
  $("version").textContent = "v" + state.version + (state.update ? " · ↑" : "");
  $("my-name").textContent = state.local.name;
  document.body.classList.toggle("online", state.online);

  const count = (state.history || []).length;
  $("history-count").textContent = String(count);
  $("history-count").hidden = !count;

  const upd = state.update;
  $("update-banner").hidden = !upd;
  if (upd) {
    $("update-title").textContent = "Доступна версия v" + upd.version;
    $("update-sub").textContent = upd.asset_name || "GitHub Releases";
    $("update-btn").disabled = !!state.updating;
    $("update-btn").textContent = state.updating ? "Загрузка…" : "Обновить";
  }

  let title = "Поиск устройств…";
  let detail = "Откройте AirClip на втором компьютере в этой сети.";
  if (state.paired) {
    if (state.online) {
      title = "Подключено";
      detail = state.paired.name;
    } else {
      title = "Ожидание связи";
      detail = state.peers.length ? "Подтвердите пару на втором компьютере." : state.paired.name;
    }
  } else if (state.peers.length) {
    title = state.peers.length === 1 ? "Есть устройство" : "Устройства рядом";
    detail = state.peers.length === 1 ? state.peers[0].name : "Выберите компьютер для обмена буфером.";
  }
  if (state.notice && !state.online) detail = state.notice;
  $("status").textContent = title;
  $("detail").textContent = detail;
  $("detail").title = detail;
  $("manage").firstChild.nodeValue = !state.paired && state.peers.length ? "Подключить " : "Устройства ";
  if (state.warning && prev?.warning !== state.warning) message(state.warning, true);
  $("hotkey").classList.toggle("unavailable", !!state.warning || !!state.accessibility_missing);
  $("hotkey").title = state.warning || "Изменить горячую клавишу";
  $("access-banner").hidden = !state.accessibility_missing;
  if (!$("devices").hidden) renderDevices();
  if (!$("history").hidden) renderHistory();
}

function renderHistory() {
  const items = state.history || [];
  const sig = JSON.stringify(items);
  if (lastHistory === sig) return;
  lastHistory = sig;
  $("history-empty").hidden = !!items.length;
  $("history-clear").hidden = !items.length;
  const list = $("history-list");
  list.replaceChildren();
  for (const item of items) {
    const card = document.createElement("div");
    card.className = "panel h-item";

    const iconWrap = document.createElement("div");
    iconWrap.className = "h-icon";
    if (item.kind === "image" && item.thumb) {
      const img = document.createElement("img");
      img.src = item.thumb;
      img.alt = "";
      iconWrap.append(img);
    } else {
      iconWrap.innerHTML = '<svg><use href="#text"/></svg>';
    }

    const body = document.createElement("div");
    body.className = "h-body";

    const top = document.createElement("div");
    top.className = "h-top";
    const dir = document.createElement("span");
    dir.className = "h-dir " + item.direction;
    dir.textContent = item.direction === "in" ? "↓ От " + item.peer : "↑ На " + item.peer;
    const meta = document.createElement("span");
    meta.className = "h-meta";
    meta.textContent = "· " + item.time + " · " + item.meta;
    top.append(dir, meta);

    const summary = document.createElement("div");
    summary.className = "h-summary";
    summary.textContent = item.summary;
    summary.title = item.summary;
    body.append(top, summary);

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "h-copy";
    copyBtn.title = "Скопировать в буфер";
    copyBtn.setAttribute("aria-label", "Скопировать в буфер");
    copyBtn.innerHTML = '<svg><use href="#copy"/></svg>';
    copyBtn.onclick = e => {
      e.stopPropagation();
      action("copy_history", item.id);
    };

    card.onclick = () => openHistoryDetail(item.id);
    card.append(iconWrap, body, copyBtn);
    list.append(card);
  }
}

function renderDevices() {
  if (state.paired) selected = null;
  $("nearby").hidden = !!(state.paired || selected);
  $("paired").hidden = !state.paired;
  $("pairing").hidden = !selected;
  if (state.paired) {
    $("their-name").textContent = state.paired.name;
    $("their-status").textContent = state.online ?
      state.paired.system + " · Подключено · " + state.latency + " мс" :
      (state.peers.length ? "Ожидаем подтверждения" : "Нет связи");
    $("explain").textContent = state.online ?
      "Для вставки из буфера нажмите " + state.settings.hotkey + " или выберите «Вставить из сети» в меню AirClip." :
      (state.peers.length ? "Сверьте код на втором компьютере и подтвердите совпадение. Код пары " + state.peers[0].code :
        "Проверьте, что оба компьютера в одной сети и AirClip запущен на каждом из них.");
  } else if (selected) {
    $("peer-name").textContent = selected.name;
    $("code").textContent = selected.code;
    const available = state.peers.some(p => p.id === selected.id && p.code === selected.code);
    $("confirm").disabled = !available;
    $("confirm").textContent = available ? "Коды совпадают" : "Устройство недоступно";
  } else if (lastList !== JSON.stringify(state.peers)) {
    lastList = JSON.stringify(state.peers);
    $("empty").hidden = !!state.peers.length;
    $("list").replaceChildren();
    for (const peer of state.peers) {
      const row = document.createElement("button");
      row.className = "peer panel";
      row.innerHTML = '<svg><use href="#laptop"/></svg><div><strong></strong><small></small></div><svg><use href="#right"/></svg>';
      row.querySelector("strong").textContent = peer.name;
      row.querySelector("small").textContent = peer.system;
      row.onclick = () => {
        selected = peer;
        $("pair-pin").value = state.settings.pin || "";
        renderDevices();
      };
      $("list").append(row);
    }
  }
}

async function action(method, ...args) {
  if (busy || !state) return;
  ++revision;
  busy = true;
  if (method === "install_update") {
    $("update-btn").disabled = true;
    $("update-btn").textContent = "Загрузка…";
  }
  try {
    const result = await window.pywebview.api[method](...args);
    if (result.error) {
      render(state);
      message(result.error, true);
    } else {
      render(result);
      if (result.notice_toast) message(result.notice_toast);
      else if (method === "change") message("Сохранено");
      else if (method === "copy_history") message("Скопировано в буфер");
      else if (method === "clear_history") message("Журнал очищен");
    }
  } catch {
    render(state);
    message("Не удалось применить изменения.", true);
  } finally {
    busy = false;
  }
}

function endEdit() {
  if (!editing) return;
  editing = false;
  showKeys();
}

function back() {
  selected = null;
  $("devices").hidden = true;
  $("keep").click();
  setTab(activeTab);
}

function closeWindow() {
  endEdit();
  resetPinEdit();
  back();
  window.pywebview.api.hide();
}

function resetPinEdit() {
  pinDirty = false;
  pairedPinDirty = false;
  if (state) {
    $("pin").value = state.settings.pin || "";
    $("paired-pin").value = state.settings.pin || "";
  }
  $("pin-save").hidden = true;
  $("paired-pin-save").hidden = true;
}

async function savePin(value = $("pin").value, inputEl = $("pin"), saveBtn = $("pin-save")) {
  if (!state || busy) return;
  const trimmed = value.trim();
  if (trimmed === state.settings.pin) {
    resetPinEdit();
    inputEl.blur();
    return;
  }
  pinDirty = false;
  pairedPinDirty = false;
  await action("change", "pin", trimmed);
  $("pin").value = state.settings.pin || "";
  $("paired-pin").value = state.settings.pin || "";
  saveBtn.hidden = true;
  inputEl.blur();
}

$("close").onclick = closeWindow;
$("tab-settings").onclick = () => setTab("settings");
$("tab-history").onclick = () => { endEdit(); resetPinEdit(); setTab("history"); };
$("history-clear").onclick = () => action("clear_history");
$("detail-back").onclick = () => setTab("history");
$("detail-copy").onclick = () => { if (detailId !== null) action("copy_history", detailId); };
$("detail-open").onclick = () => { if (detailId !== null) action("open_history_item", detailId); };
$("detail-image").onclick = () => { if (detailId !== null) action("open_history_item", detailId); };
$("check-update").onclick = () => action("check_updates");
$("update-btn").onclick = () => action("install_update");
$("open-accessibility").onclick = () => action("open_accessibility");
$("reset-accessibility").onclick = () => action("reset_accessibility");
$("connection").onclick = () => {
  if (!state) return;
  resetPinEdit();
  $("devices").hidden = false;
  $("tabs").hidden = true;
  $("settings").hidden = true;
  $("history").hidden = true;
  renderDevices();
};
$("pin").oninput = () => {
  pinDirty = !!state && $("pin").value.trim() !== state.settings.pin;
  $("pin-save").hidden = !pinDirty;
};
$("pin").onkeydown = e => {
  if (e.key === "Enter") {
    e.preventDefault();
    savePin($("pin").value, $("pin"), $("pin-save"));
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    resetPinEdit();
    $("pin").blur();
  }
};
$("pin-save").onclick = () => savePin($("pin").value, $("pin"), $("pin-save"));
$("pin-copy").onclick = () => action("copy_pin", $("pin").value);
$("pair-pin-copy").onclick = () => action("copy_pin", $("pair-pin").value);
$("pair-pin").onkeydown = e => {
  if (e.key === "Enter") {
    e.preventDefault();
    $("confirm").click();
  }
};
$("paired-pin").oninput = () => {
  pairedPinDirty = !!state && $("paired-pin").value.trim() !== state.settings.pin;
  $("paired-pin-save").hidden = !pairedPinDirty;
};
$("paired-pin").onkeydown = e => {
  if (e.key === "Enter") {
    e.preventDefault();
    savePin($("paired-pin").value, $("paired-pin"), $("paired-pin-save"));
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    resetPinEdit();
    $("paired-pin").blur();
  }
};
$("paired-pin-save").onclick = () => savePin($("paired-pin").value, $("paired-pin"), $("paired-pin-save"));
$("paired-pin-copy").onclick = () => action("copy_pin", $("paired-pin").value);
$("pin-gen").onclick = () => {
  if (!state || busy) return;
  const arr = new Uint32Array(1);
  crypto.getRandomValues(arr);
  const code = String(arr[0] % 1000000).padStart(6, "0");
  pinDirty = false;
  pairedPinDirty = false;
  action("change", "pin", code);
};
$("to-settings").onclick = () => selected ? $("cancel").click() : back();
$("cancel").onclick = () => { selected = null; renderDevices(); };
$("confirm").onclick = () => action("pair", selected.id, selected.code, $("pair-pin").value);
$("unpair").onclick = () => { $("unpair").hidden = true; $("confirm-forget").hidden = false; };
$("keep").onclick = () => { $("unpair").hidden = false; $("confirm-forget").hidden = true; };
$("forget").onclick = () => { $("keep").click(); action("forget"); };
$("reset").onclick = () => action("change", "hotkey", state.default_hotkey);
$("hotkey").onclick = () => {
  if (!state) return;
  editing = !editing;
  $("hotkey").focus();
  showKeys();
};
$("hotkey").onblur = endEdit;
window.addEventListener("blur", endEdit);
for (const key of switches) {
  $(key).onchange = () => {
    if (!state || busy) {
      $(key).checked = !!state?.settings[key];
      return;
    }
    action("change", key, $(key).checked);
  };
}

document.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    e.preventDefault();
    if (editing) endEdit();
    else if (!$("history-detail").hidden) setTab("history");
    else if (!$("confirm-forget").hidden) $("keep").click();
    else if (!$("devices").hidden) $("to-settings").click();
    else closeWindow();
    return;
  }
  if (!editing || e.key === "Tab") return;
  e.preventDefault();
  if (e.repeat || /^(Shift|Control|Meta|Alt)(Left|Right)$/.test(e.code)) return;
  const mac = state.local.system === "macOS";
  const mods = [];
  if (e.ctrlKey) mods.push("Ctrl");
  if (mac && e.metaKey) mods.push("Cmd");
  if (e.altKey) mods.push(mac ? "Option" : "Alt");
  if (e.shiftKey) mods.push("Shift");
  if (!/^(Key[A-Z]|Digit[0-9]|F([1-9]|1[0-2]))$/.test(e.code)
      || !mods.length || mods.join("") === "Shift" || (!mac && e.metaKey)) {
    message(mac ? "Добавьте Cmd, Ctrl или Option к букве, цифре или F1–F12." :
      "Добавьте Ctrl или Alt к букве, цифре или F1–F12.", true);
    return;
  }
  const key = e.code.replace(/^(Key|Digit)/, "");
  endEdit();
  action("change", "hotkey", [...mods, key].join("+"));
});

async function refresh() {
  const current = revision;
  if (busy || document.hidden) return;
  const result = await window.pywebview.api.state();
  if (current === revision && !busy) render(result);
}
async function onWindowFocus() {
  if (busy) return;
  if (state?.accessibility_missing) {
    const current = revision;
    const result = await window.pywebview.api.recheck_accessibility();
    if (current === revision && !busy) render(result);
    return;
  }
  refresh();
}
window.addEventListener("pywebviewready", async () => {
  render(await window.pywebview.api.state());
  window.addEventListener("focus", onWindowFocus);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) onWindowFocus();
  });
  setInterval(refresh, 1500);
});
