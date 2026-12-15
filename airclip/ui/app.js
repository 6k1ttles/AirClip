"use strict";
const $ = id => document.getElementById(id);
const switches = ["auto_paste", "autostart", "sound"];
let state, selected, editing = false, busy = false, pinDirty = false, toastTimer, lastList;
let revision = 0;

function message(text, error = false) {
  clearTimeout(toastTimer);
  $("message").hidden = !text;
  $("message").textContent = text || "";
  $("message").classList.toggle("error", error);
  if (text) toastTimer = setTimeout(() => { $("message").hidden = true; }, error ? 4800 : 1600);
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

function render(next) {
  const prev = state;
  state = next;
  if (!prev || state.settings.hotkey !== prev.settings.hotkey) showKeys();
  for (const key of switches) $(key).checked = state.settings[key];
  if (document.activeElement !== $("pin") && !pinDirty) {
    $("pin").value = state.settings.pin || "";
    $("pin-save").hidden = true;
  }
  $("version").textContent = "v" + state.version;
  $("my-name").textContent = state.local.name;
  document.body.classList.toggle("online", state.online);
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
  $("hotkey").classList.toggle("unavailable", !!state.warning);
  $("hotkey").title = state.warning || "Изменить горячую клавишу";
  if (!$("devices").hidden) renderDevices();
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
      row.onclick = () => { selected = peer; renderDevices(); };
      $("list").append(row);
    }
  }
}

async function action(method, ...args) {
  if (busy || !state) return;
  ++revision;
  busy = true;
  try {
    const result = await window.pywebview.api[method](...args);
    if (result.error) {
      render(state);
      message(result.error, true);
    } else {
      render(result);
      if (method === "change") message("Сохранено");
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
  $("settings").hidden = false;
  $("devices").hidden = true;
  $("keep").click();
}

function closeWindow() {
  endEdit();
  resetPinEdit();
  back();
  window.pywebview.api.hide();
}

function resetPinEdit() {
  pinDirty = false;
  if (state) $("pin").value = state.settings.pin || "";
  $("pin-save").hidden = true;
}

async function savePin(value = $("pin").value) {
  if (!state || busy) return;
  const trimmed = value.trim();
  if (trimmed === state.settings.pin) {
    resetPinEdit();
    $("pin").blur();
    return;
  }
  pinDirty = false;
  await action("change", "pin", trimmed);
  $("pin").value = state.settings.pin || "";
  $("pin-save").hidden = true;
  $("pin").blur();
}

$("close").onclick = closeWindow;
$("connection").onclick = () => {
  if (!state) return;
  resetPinEdit();
  $("devices").hidden = false;
  $("settings").hidden = true;
  renderDevices();
};
$("pin").oninput = () => {
  pinDirty = !!state && $("pin").value.trim() !== state.settings.pin;
  $("pin-save").hidden = !pinDirty;
};
$("pin").onkeydown = e => {
  if (e.key === "Enter") {
    e.preventDefault();
    savePin();
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    resetPinEdit();
    $("pin").blur();
  }
};
$("pin-save").onclick = () => savePin();
$("pin-gen").onclick = () => {
  if (!state || busy) return;
  const arr = new Uint32Array(1);
  crypto.getRandomValues(arr);
  const code = String(arr[0] % 1000000).padStart(6, "0");
  pinDirty = false;
  action("change", "pin", code);
};
$("to-settings").onclick = () => selected ? $("cancel").click() : back();
$("cancel").onclick = () => { selected = null; renderDevices(); };
$("confirm").onclick = () => action("pair", selected.id, selected.code);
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
window.addEventListener("pywebviewready", async () => {
  render(await window.pywebview.api.state());
  window.addEventListener("focus", refresh);
  document.addEventListener("visibilitychange", refresh);
  setInterval(refresh, 1500);
});
