.pragma library

// Neutralizes HTML/StyledText markup characters (<, >, &) and control characters
// so untrusted strings (Bluetooth device aliases, error messages, codecs) never
// activate rich-text rendering in any UI component.
function neutralizeMarkup(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/g, "")
    .replace(/&/g, "\uFF06")
    .replace(/</g, "\uFF1C")
    .replace(/>/g, "\uFF1E");
}

function finiteOr(val, fallback) {
  if (val === null || val === undefined || typeof val === "boolean") return fallback;
  var n = Number(val);
  return isFinite(n) ? n : fallback;
}

function isValidPct(val) {
  var n = finiteOr(val, -1);
  return n >= 0 && n <= 100;
}

// Bar icon reflects connection state, wired USB-C mode, Find-device alarm, and active ANC mode.
function barIcon(connected, anc, finding, usbConnected, bluetoothConnected) {
  if (!connected) return "󰟎";                              // nf-md-headphones_off
  if (finding) return "󰂞";                                 // nf-md-bell_ring
  if (usbConnected && !bluetoothConnected) return "󰋎";     // nf-md-headset (wired USB-C)
  if (anc === "anc") return "󰥰";                           // nf-md-headphones_bluetooth / ANC active
  if (anc === "transparency") return "󰟅";                  // nf-md-ear_hearing / ambient
  return "󰋋";                                              // nf-md-headphones
}

function connectionStatusLabel(tr, connected, connecting, usbConnected, bluetoothConnected) {
  var t = tr || function(k) { return k; };
  if (connecting) return t("status.connecting");
  if (!connected) return t("status.disconnected");
  if (usbConnected && bluetoothConnected) return t("status.connected_usb_bt");
  if (usbConnected) return t("status.connected_usb");
  return t("status.connected");
}

function batteryGlyph(pct, charging) {
  if (charging) return "󰂄";
  var n = finiteOr(pct, -1);
  if (n < 0) return "󰂑";
  if (n >= 90) return "󰁹";
  if (n >= 70) return "󰂀";
  if (n >= 50) return "󰁾";
  if (n >= 30) return "󰁼";
  if (n >= 15) return "󰁺";
  return "󰂎";
}

// Single-pass %1..%3 placeholder substitution (translated strings may reorder arguments).
function fmt(template, a, b, c) {
  var args = [a, b, c];
  return String(template === null || template === undefined ? "" : template).replace(/%([1-3])/g, function(m, idx) {
    var val = args[Number(idx) - 1];
    return (val === null || val === undefined) ? "" : String(val);
  });
}

function formatBattery(pct, estimated) {
  if (!isValidPct(pct)) return "—";
  return (estimated ? "~" : "") + Math.round(finiteOr(pct, 0)) + "%";
}

function barChargingLabel(charging, pct, usbConnected, usbChargeGain) {
  if (!charging) return "";
  if (isValidPct(pct)) {
    return "󰂄 " + Math.round(finiteOr(pct, 0)) + "%";
  }
  var gain = finiteOr(usbChargeGain, -1);
  if (usbConnected && gain > 0) {
    return "󰂄 +" + Math.round(gain) + "%";
  }
  return "󰂄";
}

function formatLiveBattery(pct, pctPrecise, charging, estimated) {
  var pp = finiteOr(pctPrecise, -1);
  if (charging && estimated && pp >= 0 && pp < 100) {
    return pp.toFixed(1) + "%";
  }
  if (!isValidPct(pct)) return "—";
  return (estimated && !charging ? "~" : "") + Math.round(finiteOr(pct, 0)) + "%";
}

function formatElapsedDuration(seconds) {
  var raw = finiteOr(seconds, -1);
  if (raw < 0) return "";
  var total = Math.max(0, Math.floor(raw));
  var h = Math.floor(total / 3600);
  var m = Math.floor((total % 3600) / 60);
  var s = total % 60;
  var pad2 = function(n) { return n < 10 ? ("0" + n) : String(n); };
  if (h > 0) return h + "h " + pad2(m) + "m " + pad2(s) + "s";
  return m + "m " + pad2(s) + "s";
}

function formatChargeEta(tr, etaMinutes) {
  var t = tr || function(k) { return k; };
  var raw = finiteOr(etaMinutes, -1);
  if (raw < 0) return "";
  var mins = Math.round(raw);
  if (mins <= 0) return t("battery.full");
  if (mins >= 60) {
    var h = Math.floor(mins / 60);
    var m = mins % 60;
    if (m === 0) return fmt(t("battery.eta_hours"), h);
    return fmt(t("battery.eta_hm"), h, m);
  }
  return fmt(t("battery.eta_min"), mins);
}

function batteryProgressRatio(pct, usbConnected, rcspConnected, usbChargeGain, pctPrecise) {
  var pp = finiteOr(pctPrecise, -1);
  if (pp >= 0 && pp <= 100) {
    return Math.max(0, Math.min(1, pp / 100.0));
  }
  if (isValidPct(pct)) {
    return Math.max(0, Math.min(1, finiteOr(pct, 0) / 100.0));
  }
  var gain = finiteOr(usbChargeGain, -1);
  if (usbConnected && gain > 0) {
    return Math.max(0.06, Math.min(1, gain / 100.0));
  }
  if (usbConnected && !rcspConnected) return 0.15;
  return 0;
}

function formatGainDb(val) {
  var n = Math.round(finiteOr(val, 0));
  if (n > 0) return "+" + n + " dB";
  return n + " dB";
}

function arraysEqual(a, b) {
  if (a === b) return true;
  if (!a || !b || a.length !== b.length) return false;
  for (var i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function gesturesEqual(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  var ka = Object.keys(a);
  var kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  for (var i = 0; i < ka.length; i++) {
    var k = ka[i];
    if (a[k] !== b[k]) return false;
  }
  return true;
}

function formatFreqLabel(hz) {
  var n = finiteOr(hz, 0);
  if (n >= 1000) {
    if (n % 1000 === 0) return (n / 1000) + "k";
    return (n / 1000).toFixed(1) + "k";
  }
  return String(n);
}

function nextAnc(current) {
  var order = ["off", "anc", "transparency"];
  var idx = order.indexOf(current);
  if (idx < 0) return "anc";
  return order[(idx + 1) % order.length];
}

function ancOptions(tr) {
  var t = tr || function(k) { return k; };
  return [
    { value: "off",          label: t("anc.off") },
    { value: "anc",          label: t("anc.on") },
    { value: "transparency", label: t("anc.transparency") }
  ];
}

function ancLevelOptions(tr) {
  var t = tr || function(k) { return k; };
  return [
    { value: "light",    label: t("anc_level.light") },
    { value: "balanced", label: t("anc_level.balanced") },
    { value: "deep",     label: t("anc_level.deep") }
  ];
}

function transLevelOptions(tr) {
  var t = tr || function(k) { return k; };
  return [
    { value: "regular", label: t("trans_level.regular") },
    { value: "voice",   label: t("trans_level.voice") },
    { value: "ambient", label: t("trans_level.ambient") }
  ];
}

function eqOptions(tr) {
  var t = tr || function(k) { return k; };
  return [
    { value: "balanced", label: t("eq.balanced") },
    { value: "bass",     label: t("eq.bass") },
    { value: "treble",   label: t("eq.treble") },
    { value: "voice",    label: t("eq.voice") },
    { value: "custom",   label: t("eq.custom") }
  ];
}

function gestureSlots(tr) {
  var t = tr || function(k) { return k; };
  return [
    { key: "single", label: t("gesture.single") },
    { key: "double", label: t("gesture.double") },
    { key: "triple", label: t("gesture.triple") },
    { key: "long",   label: t("gesture.long") }
  ];
}

function gestureActionOptions(tr, slot) {
  var t = tr || function(k) { return k; };
  if (slot === "long") {
    return [
      { value: "anc_cycle",       label: t("action.anc_cycle") },
      { value: "voice_assistant", label: t("action.voice_assistant") },
      { value: "game_mode",       label: t("action.game_mode") },
      { value: "none",            label: t("action.none") }
    ];
  }
  if (slot === "single" || slot === "double" || slot === "triple") {
    return [
      { value: "play_pause",      label: t("action.play_pause") },
      { value: "next",            label: t("action.next") },
      { value: "previous",        label: t("action.previous") },
      { value: "volume_up",       label: t("action.volume_up") },
      { value: "volume_down",     label: t("action.volume_down") },
      { value: "voice_assistant", label: t("action.voice_assistant") },
      { value: "none",            label: t("action.none") }
    ];
  }
  return [
    { value: "play_pause",      label: t("action.play_pause") },
    { value: "next",            label: t("action.next") },
    { value: "previous",        label: t("action.previous") },
    { value: "volume_up",       label: t("action.volume_up") },
    { value: "volume_down",     label: t("action.volume_down") },
    { value: "anc_cycle",       label: t("action.anc_cycle") },
    { value: "voice_assistant", label: t("action.voice_assistant") },
    { value: "game_mode",       label: t("action.game_mode") },
    { value: "none",            label: t("action.none") }
  ];
}

function gestureActionLabel(tr, gestures, slot) {
  var opts = gestureActionOptions(tr);
  var fallback = slot === "long" ? "anc_cycle" : "play_pause";
  var cur = (gestures && gestures[slot]) ? String(gestures[slot]) : fallback;
  for (var i = 0; i < opts.length; i++) {
    if (opts[i].value === cur) return opts[i].label;
  }
  return cur;
}

function ancCycleOptions(tr) {
  var t = tr || function(k) { return k; };
  return [
    { value: "all",       label: t("cycle.all") },
    { value: "anc_trans", label: t("cycle.anc_trans") },
    { value: "anc_off",   label: t("cycle.anc_off") },
    { value: "trans_off", label: t("cycle.trans_off") }
  ];
}
