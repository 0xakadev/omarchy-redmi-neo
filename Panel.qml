import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: panel
  moduleName: "0xakadev.redmi-neo"
  ipcTarget: "0xakadev.redmi-neo"

  // ── State Properties ──
  property bool connected: false
  property bool bluetoothConnected: false
  property bool usbConnected: false
  property string connectionType: "none"
  property bool rcspConnected: false
  property bool connecting: false
  property string deviceName: "REDMI Headphones Neo"
  property string deviceMac: ""
  property string targetMac: ""
  property string saleModel: "M2546E1"
  property string firmware: ""
  property int battery: -1
  property real batteryPrecise: -1
  property bool charging: false
  property string batterySource: ""
  property bool batteryEstimated: false
  property int usbChargeAnchor: -1
  property int usbChargeGain: -1
  property real usbChargeGainPrecise: -1
  property int usbChargeMinutes: -1
  property int usbChargeSeconds: -1
  property int usbChargeEtaMinutes: -1
  property bool usbChargeFull: false
  readonly property real openPanelIndicatorWidth: barBtn.labelText !== "" && !barBtn.vertical ? barBtn.paintedContentWidth : 0
  property int batteryLeft: -1
  property int batteryRight: -1
  property int batteryCase: -1
  property string codec: ""
  property string profile: ""
  property string usbMaxPower: ""
  property string usbSerial: ""
  property string usbSinkName: ""
  property string rawUsbSinkName: ""
  property int usbVolume: -1
  property bool usbMuted: false
  property bool usbDefaultAudio: false
  readonly property bool wiredOnly: panel.usbConnected && !panel.bluetoothConnected

  // Noise Control
  property string anc: "off"
  property bool ancAvailable: true
  property string ancLevel: "balanced"
  property string transLevel: "regular"
  property bool adaptiveAnc: false

  // Equalizer
  property string eq: "balanced"
  property bool eqAvailable: true
  property var eqBands: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  property var eqFrequencies: [62, 125, 250, 500, 1000, 2000, 4000, 8000, 12000, 16000]

  // Features & MFB Controls
  property bool multipoint: false
  property bool gameMode: false
  property bool autoAnswer: false
  property bool finding: false
  property var gestures: ({
    "single": "play_pause",
    "double": "next",
    "triple": "previous",
    "long": "anc_cycle"
  })
  property string ancCycle: "all"
  property string errorText: ""

  // UI Accordion & Async IPC Synchronization State
  property bool showGestures: false
  property int writeGen: 0
  property double lastWriteMs: 0
  property var pendingCmds: []
  property var ctlQueue: []

  readonly property string ctlBin: Qt.resolvedUrl("bin/redmictl").toString().replace(/^file:\/\//, "")
  readonly property string runtimeDir: (Quickshell.env("XDG_RUNTIME_DIR") || "").trim().replace(/\/+$/, "")
  readonly property string sockPath: runtimeDir.startsWith("/") ? (runtimeDir + "/redmi-neo.sock") : ""
  readonly property color fgColor: bar ? bar.foreground : Commons.Color.foreground
  readonly property color accColor: Commons.Color.accent
  readonly property color urgColor: bar ? bar.urgent : Commons.Color.urgent
  readonly property string fontFam: bar ? bar.fontFamily : Style.font.family
  readonly property color dimColor: Qt.darker(fgColor, 1.45)
  readonly property color subtleBg: Qt.rgba(fgColor.r, fgColor.g, fgColor.b, 0.06)

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  function tr(key) {
    return strings.t(key);
  }

  readonly property var ancOpts: { void strings.language; return Model.ancOptions(panel.tr); }
  readonly property var ancLevelOpts: { void strings.language; return Model.ancLevelOptions(panel.tr); }
  readonly property var transLevelOpts: { void strings.language; return Model.transLevelOptions(panel.tr); }
  readonly property var eqOpts: { void strings.language; return Model.eqOptions(panel.tr); }
  readonly property var gestureSlotOpts: { void strings.language; return Model.gestureSlots(panel.tr); }
  readonly property var ancCycleOpts: { void strings.language; return Model.ancCycleOptions(panel.tr); }

  component SectionHeaderRow: Item {
    id: sectionRow
    property string title: ""
    property string hint: ""
    property bool showHint: false
    property color foreground: panel.fgColor
    property color hintColor: panel.dimColor
    property string fontFamily: panel.fontFam

    width: parent.width
    height: Math.max(hdr.implicitHeight, hintTxt.implicitHeight)

    PanelSectionHeader {
      id: hdr
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
      text: Model.neutralizeMarkup(sectionRow.title)
      foreground: sectionRow.foreground
      fontFamily: sectionRow.fontFamily
    }

    Text {
      id: hintTxt
      textFormat: Text.PlainText
      visible: sectionRow.showHint && sectionRow.hint !== ""
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      text: Model.neutralizeMarkup(sectionRow.hint)
      color: sectionRow.hintColor
      font.family: sectionRow.fontFamily
      font.pixelSize: Style.font.caption
    }
  }

  component HorizontalChipScroller: Column {
    id: scroller
    property var options: []
    property string value: ""
    property color foreground: panel.fgColor
    property color accent: panel.accColor
    property string fontFamily: panel.fontFam

    signal changed(string value)

    width: parent.width
    spacing: Style.space(5)

    Flickable {
      id: chipFlick
      width: parent.width
      height: chipBtnGroup.implicitHeight
      contentWidth: Math.max(width, chipBtnGroup.implicitWidth)
      contentHeight: height
      clip: true
      boundsBehavior: Flickable.StopAtBounds
      flickableDirection: Flickable.HorizontalFlick
      interactive: contentWidth > width

      WheelHandler {
        onWheel: function(event) {
          if (chipFlick.contentWidth <= chipFlick.width) return;
          var delta = event.angleDelta.x !== 0 ? event.angleDelta.x : event.angleDelta.y;
          var maxScroll = Math.max(0, chipFlick.contentWidth - chipFlick.width);
          chipFlick.contentX = Math.max(0, Math.min(maxScroll, chipFlick.contentX - delta * 0.5));
          event.accepted = true;
        }
      }

      ButtonGroup {
        id: chipBtnGroup
        spacing: Style.spacing.xs
        options: scroller.options
        value: scroller.value
        foreground: scroller.foreground
        accent: scroller.accent
        fontFamily: scroller.fontFamily
        onChanged: function(v) { scroller.changed(v); }
      }
    }

    Rectangle {
      id: chipScrollTrack
      visible: chipFlick.contentWidth > chipFlick.width
      width: parent.width
      height: Style.space(5)
      radius: height / 2
      color: Qt.rgba(scroller.foreground.r, scroller.foreground.g, scroller.foreground.b, 0.14)

      Rectangle {
        id: chipScrollThumb
        width: parent.width * Math.max(0.2, Math.min(1, chipFlick.width / Math.max(1, chipFlick.contentWidth)))
        height: parent.height
        radius: parent.radius
        x: (parent.width - width) * (chipFlick.contentX / Math.max(1, chipFlick.contentWidth - chipFlick.width))
        color: scroller.accent
      }

      MouseArea {
        anchors.fill: parent
        anchors.topMargin: -Style.space(4)
        anchors.bottomMargin: -Style.space(4)
        function seekTo(mouseX) {
          var maxScroll = Math.max(0, chipFlick.contentWidth - chipFlick.width);
          var ratio = Math.max(0, Math.min(1, (mouseX - chipScrollThumb.width / 2) / Math.max(1, chipScrollTrack.width - chipScrollThumb.width)));
          chipFlick.contentX = ratio * maxScroll;
        }
        onPressed: function(mouse) { seekTo(mouse.x); }
        onPositionChanged: function(mouse) { if (pressed) seekTo(mouse.x); }
      }
    }
  }

  function applyParsedState(s) {
    if (!s || typeof s !== "object") return;
    var prevTargetMac = panel.targetMac;
    var prevRawSink = panel.rawUsbSinkName;
    if (s.connected !== undefined) panel.connected = Boolean(s.connected);
    if (s.bluetooth_connected !== undefined) panel.bluetoothConnected = Boolean(s.bluetooth_connected);
    if (s.usb_connected !== undefined) panel.usbConnected = Boolean(s.usb_connected);
    if (s.connection_type) panel.connectionType = String(s.connection_type);
    if (s.rcsp_connected !== undefined) panel.rcspConnected = Boolean(s.rcsp_connected);
    if (s.connecting !== undefined) panel.connecting = Boolean(s.connecting);
    if (s.name) panel.deviceName = Model.neutralizeMarkup(s.name);
    if (s.mac !== undefined) {
      panel.targetMac = String(s.mac || "").trim().toUpperCase();
      panel.deviceMac = Model.neutralizeMarkup(s.mac || "");
    }
    if (s.sale_model) panel.saleModel = Model.neutralizeMarkup(s.sale_model);
    panel.firmware = s.firmware ? Model.neutralizeMarkup(s.firmware) : "";

    panel.battery = (s.battery !== null && s.battery !== undefined) ? Number(s.battery) : -1;
    panel.batteryPrecise = (s.battery_precise !== null && s.battery_precise !== undefined) ? Number(s.battery_precise) : -1;
    panel.charging = Boolean(s.charging);
    panel.batterySource = Model.neutralizeMarkup(s.battery_source || "");
    panel.batteryEstimated = Boolean(s.battery_estimated);
    panel.usbChargeAnchor = (s.usb_charge_anchor !== null && s.usb_charge_anchor !== undefined) ? Number(s.usb_charge_anchor) : -1;
    panel.usbChargeGain = (s.usb_charge_gain !== null && s.usb_charge_gain !== undefined) ? Number(s.usb_charge_gain) : -1;
    panel.usbChargeGainPrecise = (s.usb_charge_gain_precise !== null && s.usb_charge_gain_precise !== undefined) ? Number(s.usb_charge_gain_precise) : -1;
    panel.usbChargeMinutes = (s.usb_charge_minutes !== null && s.usb_charge_minutes !== undefined) ? Number(s.usb_charge_minutes) : -1;
    panel.usbChargeSeconds = (s.usb_charge_seconds !== null && s.usb_charge_seconds !== undefined) ? Number(s.usb_charge_seconds) : -1;
    panel.usbChargeEtaMinutes = (s.usb_charge_eta_minutes !== null && s.usb_charge_eta_minutes !== undefined) ? Number(s.usb_charge_eta_minutes) : -1;
    panel.usbChargeFull = Boolean(s.usb_charge_full);
    panel.batteryLeft = (s.battery_left !== null && s.battery_left !== undefined) ? Number(s.battery_left) : -1;
    panel.batteryRight = (s.battery_right !== null && s.battery_right !== undefined) ? Number(s.battery_right) : -1;
    panel.batteryCase = (s.battery_case !== null && s.battery_case !== undefined) ? Number(s.battery_case) : -1;

    panel.codec = s.codec ? Model.neutralizeMarkup(s.codec) : "";
    panel.profile = s.profile ? Model.neutralizeMarkup(s.profile) : "";
    panel.usbMaxPower = s.usb_max_power ? Model.neutralizeMarkup(s.usb_max_power) : "";
    panel.usbSerial = s.usb_serial ? Model.neutralizeMarkup(s.usb_serial) : "";
    panel.rawUsbSinkName = s.usb_sink_name ? String(s.usb_sink_name).trim() : "";
    panel.usbSinkName = s.usb_sink_name ? Model.neutralizeMarkup(s.usb_sink_name) : "";
    panel.usbVolume = (s.usb_volume !== null && s.usb_volume !== undefined) ? Number(s.usb_volume) : -1;
    panel.usbMuted = Boolean(s.usb_muted);
    panel.usbDefaultAudio = Boolean(s.usb_default_audio);

    if (prevTargetMac !== "" && panel.targetMac !== prevTargetMac) {
      panel.pendingCmds = panel.pendingCmds.filter(function(item) {
        return !item || !item.expected_mac || item.expected_mac === panel.targetMac;
      });
      panel.ctlQueue = panel.ctlQueue.filter(function(item) {
        return !item || !item.expectedMac || item.expectedMac === panel.targetMac;
      });
    }
    if (prevRawSink !== "" && panel.rawUsbSinkName !== prevRawSink) {
      panel.pendingCmds = panel.pendingCmds.filter(function(item) {
        return !item || !item.expected_sink || item.expected_sink === panel.rawUsbSinkName;
      });
      panel.ctlQueue = panel.ctlQueue.filter(function(item) {
        return !item || !item.expectedSink || item.expectedSink === panel.rawUsbSinkName;
      });
    }

    if (s.anc) panel.anc = String(s.anc);
    if (s.anc_available !== undefined) panel.ancAvailable = Boolean(s.anc_available);
    if (s.anc_level) panel.ancLevel = String(s.anc_level);
    if (s.trans_level) panel.transLevel = String(s.trans_level);
    if (s.adaptive_anc !== undefined) panel.adaptiveAnc = Boolean(s.adaptive_anc);

    if (s.eq) panel.eq = String(s.eq);
    if (s.eq_available !== undefined) panel.eqAvailable = Boolean(s.eq_available);
    if (Array.isArray(s.eq_bands) && s.eq_bands.length === 10) {
      var nextBands = s.eq_bands.map(function(v) { return Math.round(Number(v) || 0); });
      if (!Model.arraysEqual(panel.eqBands, nextBands)) {
        panel.eqBands = nextBands;
      }
    }
    if (Array.isArray(s.eq_frequencies) && s.eq_frequencies.length === 10) {
      if (!Model.arraysEqual(panel.eqFrequencies, s.eq_frequencies)) {
        panel.eqFrequencies = s.eq_frequencies;
      }
    }

    if (s.multipoint !== undefined) panel.multipoint = Boolean(s.multipoint);
    if (s.game_mode !== undefined) panel.gameMode = Boolean(s.game_mode);
    if (s.auto_answer !== undefined) panel.autoAnswer = Boolean(s.auto_answer);
    if (s.finding !== undefined) panel.finding = Boolean(s.finding);
    if (s.gestures && typeof s.gestures === "object") {
      if (!Model.gesturesEqual(panel.gestures, s.gestures)) {
        panel.gestures = s.gestures;
      }
    }
    if (s.anc_cycle) panel.ancCycle = String(s.anc_cycle);
    panel.errorText = s.error ? Model.neutralizeMarkup(s.error) : "";
  }

  function applyState(raw) {
    var trimmed = (raw || "").trim();
    if (!trimmed) return;
    var lines = trimmed.split("\n");
    var lastLine = lines[lines.length - 1].trim();
    if (!lastLine) return;
    try {
      applyParsedState(JSON.parse(lastLine));
    } catch (e) {
      // Ignore malformed output
    }
  }

  function handleSocketLine(line) {
    var trimmed = (line || "").trim();
    if (!trimmed) return;
    try {
      var s = JSON.parse(trimmed);
      var incomingMac = (s.mac !== undefined) ? String(s.mac || "").trim().toUpperCase() : panel.targetMac;
      var macChanged = (s.mac !== undefined) && (incomingMac !== panel.targetMac);
      if (s.gen !== undefined) {
        if (!macChanged && Number(s.gen) < panel.writeGen) return;
      } else if (!macChanged && !s.error && (Date.now() - panel.lastWriteMs) < 950) {
        return;
      }
      applyParsedState(s);
    } catch (e) {
      // Ignore malformed line
    }
  }

  function _isUsbSinkCmd(cmd) {
    return cmd === "usb-volume" || cmd === "usb-mute" || cmd === "usb-set-default";
  }

  function _requiresHeadsetMac(cmd) {
    return cmd !== "state" && cmd !== "scan" && cmd !== "poll" && cmd !== "usb-battery" && !panel._isUsbSinkCmd(cmd);
  }

  function _sameReqTarget(a, b) {
    if (!a || !b || !a.cmd || !b.cmd) return false;
    if (a.cmd !== b.cmd) return false;
    if ((a.expected_mac || "") !== (b.expected_mac || "")) return false;
    if ((a.expected_sink || "") !== (b.expected_sink || "")) return false;
    if (a.cmd === "gesture") return a.slot === b.slot;
    return true;
  }

  function _sameCmdTarget(a, b) {
    if (!a || !b || !a.cmd || !b.cmd) return false;
    if (a.cmd !== b.cmd) return false;
    if ((a.expectedMac || "") !== (b.expectedMac || "")) return false;
    if ((a.expectedSink || "") !== (b.expectedSink || "")) return false;
    if (a.cmd === "gesture") return a.slot === b.slot;
    return true;
  }

  function _launchNextFallbackCmd() {
    if (ctlFallbackProc.running || panel.ctlQueue.length === 0) return;
    var q = panel.ctlQueue.slice();
    var next = q.shift();
    panel.ctlQueue = q;
    ctlFallbackProc.startedGen = panel.writeGen;
    ctlFallbackProc.command = [panel.ctlBin].concat(next.args);
    ctlFallbackProc.running = true;
  }

  function ensureDaemonConnection() {
    if (panel.sockPath === "" || daemonSock.connected || bootstrapProc.running) return;
    bootstrapProc.startedGen = panel.writeGen;
    bootstrapProc.running = true;
  }

  // Snapshot of the device/sink shown at the start of a user gesture.
  function captureTarget() {
    return { mac: panel.targetMac, sink: panel.rawUsbSinkName };
  }

  // True when a gesture captured with captureTarget() still matches what is displayed.
  function isTargetCurrent(boundTarget, cmd) {
    if (!boundTarget) return true;
    if (panel._isUsbSinkCmd(cmd)) return boundTarget.sink !== "" && boundTarget.sink === panel.rawUsbSinkName;
    if (panel._requiresHeadsetMac(cmd)) return boundTarget.mac !== "" && boundTarget.mac === panel.targetMac;
    return true;
  }

  function sendCtl(reqObj, cliArgs, isWrite, boundTarget) {
    if (!reqObj || !reqObj.cmd) return;
    var cmd = String(reqObj.cmd);
    // Drop gestures whose captured target no longer matches the displayed device/sink.
    if (!panel.isTargetCurrent(boundTarget, cmd)) return;
    var curMac = boundTarget ? boundTarget.mac : panel.targetMac;
    var curSink = boundTarget ? boundTarget.sink : panel.rawUsbSinkName;
    var isUsb = panel._isUsbSinkCmd(cmd);
    var needsMac = panel._requiresHeadsetMac(cmd);

    if (isUsb && curSink === "") return;
    if (needsMac && curMac === "") {
      panel.connecting = false;
      panel.refresh(false);
      return;
    }

    var writeFlag = (isWrite === undefined) ? true : Boolean(isWrite);
    if (writeFlag) {
      panel.writeGen = panel.writeGen + 1;
      panel.lastWriteMs = Date.now();
    }
    var payload = Object.assign({}, reqObj);
    var prefixArgs = [];
    if (isUsb) {
      payload.expected_sink = curSink;
      prefixArgs.push("--sink", curSink);
    } else if (needsMac) {
      payload.expected_mac = curMac;
      if ((cmd === "connect" || cmd === "disconnect") && !payload.mac) {
        payload.mac = curMac;
      }
      prefixArgs.push("--device", curMac);
    } else if (cmd === "poll" && curMac !== "") {
      payload.expected_mac = curMac;
      prefixArgs.push("--device", curMac);
    }
    if (writeFlag) payload.gen = panel.writeGen;

    if (panel.sockPath !== "") {
      if (daemonSock.connected) {
        daemonSock.write(JSON.stringify(payload) + "\n");
        daemonSock.flush();
        return;
      }
      var q = panel.pendingCmds.slice();
      if (q.length > 0 && _sameReqTarget(q[q.length - 1], payload)) {
        q[q.length - 1] = payload;
      } else {
        if (q.length >= 16) q.shift();
        q.push(payload);
      }
      panel.pendingCmds = q;
      ensureDaemonConnection();
      return;
    }

    var baseArgs = cliArgs || [cmd];
    var entry = {
      cmd: cmd,
      slot: cmd === "gesture" ? String(reqObj.slot || "") : "",
      expectedMac: payload.expected_mac || "",
      expectedSink: payload.expected_sink || "",
      args: prefixArgs.concat(baseArgs)
    };
    var cq = panel.ctlQueue.slice();
    if (cq.length > 0 && _sameCmdTarget(cq[cq.length - 1], entry)) {
      cq[cq.length - 1] = entry;
    } else {
      if (cq.length >= 16) cq.shift();
      cq.push(entry);
    }
    panel.ctlQueue = cq;
    _launchNextFallbackCmd();
  }

  function refresh(forcePoll) {
    if (forcePoll) {
      sendCtl({ cmd: "poll" }, ["poll"], false);
    } else {
      sendCtl({ cmd: "state", fresh: panel.opened }, ["state"], false);
    }
  }

  function setAncMode(mode) {
    if (!panel.ancAvailable || !panel.rcspConnected) {
      if (panel.wiredOnly) {
        panel.errorText = Model.neutralizeMarkup(panel.tr("anc.usb_unavailable"));
      }
      return;
    }
    panel.anc = mode;
    sendCtl({ cmd: "anc", mode: mode }, ["anc", mode]);
  }

  function cycleAncMode() {
    if (!panel.ancAvailable || !panel.rcspConnected) return;
    var next = Model.nextAnc(panel.anc);
    setAncMode(next);
  }

  function setAncLevel(level) {
    if (!panel.ancAvailable || !panel.rcspConnected) return;
    panel.anc = "anc";
    panel.ancLevel = level;
    panel.adaptiveAnc = false;
    sendCtl({ cmd: "anc-level", level: level }, ["anc-level", level]);
  }

  function setTransLevel(level) {
    if (!panel.ancAvailable || !panel.rcspConnected) return;
    panel.anc = "transparency";
    panel.transLevel = level;
    sendCtl({ cmd: "trans-level", level: level }, ["trans-level", level]);
  }

  function setAdaptiveAnc(enabled) {
    if (!panel.ancAvailable || !panel.rcspConnected) return;
    if (enabled && panel.anc !== "anc") {
      panel.anc = "anc";
    }
    panel.adaptiveAnc = enabled;
    if (!enabled && panel.ancLevel === "adaptive") {
      panel.ancLevel = "balanced";
    }
    sendCtl({ cmd: "adaptive-anc", enabled: enabled }, ["adaptive-anc", enabled ? "on" : "off"]);
  }

  function setEqPreset(preset) {
    if (!panel.rcspConnected) return;
    panel.eq = preset;
    sendCtl({ cmd: "eq", preset: preset }, ["eq", preset]);
  }

  function setEqBand(index, gainDb, boundTarget) {
    if (!panel.rcspConnected) return;
    if (!panel.isTargetCurrent(boundTarget, "eq-bands")) return;
    var nextBands = panel.eqBands.slice();
    while (nextBands.length < 10) nextBands.push(0);
    nextBands[index] = Math.max(-6, Math.min(6, Math.round(gainDb)));
    panel.eqBands = nextBands;
    panel.eq = "custom";
    sendCtl({ cmd: "eq-bands", bands: nextBands }, ["eq-bands", nextBands.join(",")], true, boundTarget);
  }

  function resetEqBands() {
    if (!panel.rcspConnected) return;
    panel.eqBands = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
    sendCtl({ cmd: "eq-reset" }, ["eq-reset"]);
  }

  function setUsbVolume(pct, boundTarget) {
    if (!panel.usbConnected || panel.rawUsbSinkName === "") return;
    if (!panel.isTargetCurrent(boundTarget, "usb-volume")) return;
    var clamped = Math.max(0, Math.min(100, Math.round(pct)));
    panel.usbVolume = clamped;
    sendCtl({ cmd: "usb-volume", volume: clamped }, ["usb-volume", String(clamped)], true, boundTarget);
  }

  function toggleUsbMute() {
    if (!panel.usbConnected || panel.rawUsbSinkName === "") return;
    panel.usbMuted = !panel.usbMuted;
    sendCtl({ cmd: "usb-mute", muted: panel.usbMuted }, ["usb-mute", panel.usbMuted ? "on" : "off"]);
  }

  function setUsbDefaultOutput() {
    if (!panel.usbConnected || panel.rawUsbSinkName === "") return;
    panel.usbDefaultAudio = true;
    sendCtl({ cmd: "usb-set-default" }, ["usb-set-default"]);
  }

  function toggleConnection() {
    if (panel.wiredOnly) {
      panel.refresh(true);
      return;
    }
    panel.connecting = true;
    var cmd = panel.bluetoothConnected ? "disconnect" : "connect";
    sendCtl({ cmd: cmd }, [cmd]);
  }

  function cycleGestureAction(slot) {
    if (!panel.rcspConnected) return;
    var opts = Model.gestureActionOptions(panel.tr, slot);
    var fallback = slot === "long" ? "anc_cycle" : "play_pause";
    var cur = (panel.gestures && panel.gestures[slot]) ? String(panel.gestures[slot]) : fallback;
    var idx = 0;
    for (var i = 0; i < opts.length; i++) {
      if (opts[i].value === cur) {
        idx = i;
        break;
      }
    }
    var nextVal = opts[(idx + 1) % opts.length].value;
    var updated = Object.assign({}, panel.gestures);
    updated[slot] = nextVal;
    panel.gestures = updated;
    sendCtl({ cmd: "gesture", slot: slot, action: nextVal }, ["gesture", slot, nextVal]);
  }

  onOpenedChanged: {
    if (panel.opened) {
      panel.refresh(false);
    }
  }

  Socket {
    id: daemonSock
    path: panel.sockPath
    connected: panel.sockPath !== ""

    parser: SplitParser {
      onRead: function(line) {
        panel.handleSocketLine(line);
      }
    }

    onConnectionStateChanged: {
      if (daemonSock.connected) {
        daemonSock.write(JSON.stringify({ cmd: "subscribe", gen: panel.writeGen }) + "\n");
        if (panel.pendingCmds.length > 0) {
          var q = panel.pendingCmds.slice();
          panel.pendingCmds = [];
          for (var i = 0; i < q.length; i++) {
            var item = q[i];
            if (!item || !item.cmd) continue;
            if (panel._isUsbSinkCmd(item.cmd) && !item.expected_sink) continue;
            if (panel._requiresHeadsetMac(item.cmd) && !item.expected_mac) continue;
            daemonSock.write(JSON.stringify(item) + "\n");
          }
        }
        daemonSock.flush();
      }
    }
  }

  Process {
    id: bootstrapProc
    property int startedGen: 0
    command: [panel.ctlBin, "state"]
    stdout: StdioCollector {
      onStreamFinished: {
        if (bootstrapProc.startedGen === panel.writeGen && panel.pendingCmds.length === 0) {
          panel.applyState(text);
        }
      }
    }
    onExited: {
      if (panel.sockPath !== "" && !daemonSock.connected) {
        daemonSock.connected = false;
        daemonSock.connected = true;
      }
    }
  }

  Process {
    id: ctlFallbackProc
    property int startedGen: 0
    command: [panel.ctlBin, "state"]
    stdout: StdioCollector {
      onStreamFinished: {
        if (ctlFallbackProc.startedGen === panel.writeGen && panel.ctlQueue.length === 0) {
          panel.applyState(text);
        }
      }
    }
    onExited: {
      Qt.callLater(panel._launchNextFallbackCmd);
    }
  }

  Timer {
    id: reconnectTimer
    interval: 2000
    running: panel.sockPath !== "" && !daemonSock.connected && !bootstrapProc.running
    repeat: true
    triggeredOnStart: true
    onTriggered: panel.ensureDaemonConnection()
  }

  function refreshLiveCharge() {
    if (panel.sockPath !== "" && daemonSock.connected) {
      daemonSock.write("{\"cmd\":\"state\",\"live_charge\":true}\n");
      daemonSock.flush();
    }
  }

  Timer {
    id: liveChargeTimer
    interval: 1000
    repeat: true
    running: panel.opened && panel.usbConnected && panel.charging && !panel.usbChargeFull && daemonSock.connected
    onTriggered: panel.refreshLiveCharge()
  }

  ShellIpc {
    target: "0xakadev.redmi-neo.anc"
    function set(mode: string): void {
      if (mode === "cycle") panel.cycleAncMode();
      else if (mode === "on" || mode === "anc") panel.setAncMode("anc");
      else if (mode === "off") panel.setAncMode("off");
      else if (mode === "transparency") panel.setAncMode("transparency");
    }
  }

  implicitWidth: barBtn.implicitWidth
  implicitHeight: barBtn.implicitHeight

  // ── Bar Trigger Widget ──
  BarIconButton {
    id: barBtn
    anchors.fill: parent
    bar: panel.bar
    active: panel.opened || panel.connected
    text: Model.barIcon(panel.connected, panel.anc, panel.finding, panel.usbConnected, panel.bluetoothConnected)
    labelText: !barBtn.vertical
      ? Model.barChargingLabel(panel.charging, panel.battery, panel.usbConnected, panel.usbChargeGain)
      : ""
    tooltipText: {
      var parts = [
        Model.connectionStatusLabel(
          panel.tr,
          panel.connected,
          panel.connecting,
          panel.usbConnected,
          panel.bluetoothConnected
        )
      ];
      if (panel.charging) {
        parts.push(panel.usbChargeFull ? panel.tr("battery.full") : panel.tr("battery.charging"));
      }
      if (panel.battery >= 0) {
        parts.push(Model.formatBattery(panel.battery, panel.batteryEstimated));
      } else if (panel.usbConnected && panel.usbChargeGain > 0) {
        parts.push("+" + panel.usbChargeGain + "%");
      }
      if (panel.usbConnected && panel.usbChargeEtaMinutes > 0) {
        parts.push(Model.formatChargeEta(panel.tr, panel.usbChargeEtaMinutes));
      }
      if (panel.connected && panel.codec !== "") parts.push(panel.codec);
      return Model.neutralizeMarkup(panel.deviceName + " — " + parts.join(" · "));
    }
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton || buttonCode === Qt.MiddleButton) {
        if (panel.wiredOnly || (panel.bluetoothConnected && !panel.rcspConnected)) panel.refresh(true);
        else if (panel.bluetoothConnected && panel.ancAvailable) panel.cycleAncMode();
        else panel.toggleConnection();
      } else {
        panel.toggle();
      }
    }
  }

  // ── Popup Panel Overlay ──
  KeyboardPanel {
    id: kbPanel
    anchorItem: barBtn
    owner: panel
    bar: panel.bar
    open: panel.opened
    focusTarget: keyCatcher
    contentWidth: kbPanel.fittedContentWidth(Style.space(385))
    contentHeight: kbPanel.fittedContentHeight(column.implicitHeight, Style.space(740))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent

      onCloseRequested: panel.close()
      onTabRequested: function(direction) { panel.switchPanel(direction) }
      onTextKey: function(t) {
        if (t === "n" || t === "N") {
          panel.cycleAncMode();
        } else if (t === "r" || t === "R") {
          panel.refresh(true);
        } else if (t === "c" || t === "C") {
          panel.toggleConnection();
        }
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.spacing.md

    // ── Header Row ──
    Item {
      width: parent.width
      height: Math.max(headerCol.implicitHeight, headerActions.implicitHeight)

      Row {
        id: headerLeft
        anchors.left: parent.left
        anchors.right: headerActions.left
        anchors.rightMargin: Style.spacing.sm
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.spacing.md

        Text {
          textFormat: Text.PlainText
          anchors.verticalCenter: parent.verticalCenter
          text: Model.barIcon(panel.connected, panel.anc, panel.finding, panel.usbConnected, panel.bluetoothConnected)
          color: panel.connected ? panel.accColor : panel.dimColor
          font.family: panel.fontFam
          font.pixelSize: Style.font.iconLarge
        }

        Column {
          id: headerCol
          width: Math.max(0, parent.width - Style.space(34))
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(2)

          Text {
            textFormat: Text.PlainText
            width: parent.width
            text: Model.neutralizeMarkup(panel.deviceName || panel.tr("title"))
            color: panel.fgColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.heading
            font.bold: true
            elide: Text.ElideRight
          }

          Text {
            textFormat: Text.PlainText
            width: parent.width
            text: {
              var parts = [
                Model.connectionStatusLabel(
                  panel.tr,
                  panel.connected,
                  panel.connecting,
                  panel.usbConnected,
                  panel.bluetoothConnected
                )
              ];
              if (panel.connected && panel.codec !== "") parts.push(panel.codec);
              if (panel.saleModel !== "") parts.push(panel.saleModel);
              if (panel.firmware !== "") parts.push("v" + panel.firmware);
              return Model.neutralizeMarkup(parts.join(" · "));
            }
            color: panel.connected ? panel.accColor : panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
            font.bold: true
            elide: Text.ElideRight
          }
        }
      }

      Row {
        id: headerActions
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.spacing.xs

        Button {
          text: Model.neutralizeMarkup(
            panel.connecting
              ? panel.tr("status.connecting")
              : (panel.wiredOnly
                  ? panel.tr("status.usb_cable")
                  : (panel.bluetoothConnected ? panel.tr("action.disconnect") : panel.tr("action.connect")))
          )
          iconText: panel.connecting
            ? "󰑐"
            : (panel.wiredOnly
                ? "󰚥"
                : (panel.bluetoothConnected ? "󰂲" : "󰂯"))
          iconSpinning: panel.connecting
          bordered: true
          selected: panel.connected
          foreground: panel.fgColor
          accent: panel.accColor
          fontFamily: panel.fontFam
          fontSize: Style.font.caption
          horizontalPadding: Style.spacing.sm
          verticalPadding: Style.space(4)
          onClicked: panel.toggleConnection()
        }

        PanelActionButton {
          iconText: "󰑐"
          tooltipText: Model.neutralizeMarkup(panel.tr("action.refresh"))
          foreground: panel.fgColor
          fontFamily: panel.fontFam
          onClicked: panel.refresh(true)
        }
      }
    }

    // ── Cable Connection Card (shown when plugged in via USB-C) ──
    Rectangle {
      visible: panel.usbConnected
      width: parent.width
      height: cableCardCol.implicitHeight + Style.spacing.md * 2
      radius: Style.cornerRadius
      color: panel.subtleBg

      Column {
        id: cableCardCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: Style.spacing.md
        anchors.rightMargin: Style.spacing.md
        spacing: Style.spacing.xs

        Item {
          width: parent.width
          height: Math.max(cableTitleRow.implicitHeight, cableMetaText.implicitHeight)

          Row {
            id: cableTitleRow
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.spacing.sm

            Text {
              textFormat: Text.PlainText
              anchors.verticalCenter: parent.verticalCenter
              text: "󰚥"
              color: panel.accColor
              font.family: panel.fontFam
              font.pixelSize: Style.font.icon
            }

            Text {
              textFormat: Text.PlainText
              anchors.verticalCenter: parent.verticalCenter
              text: Model.neutralizeMarkup(panel.tr("cable.title"))
              color: panel.fgColor
              font.family: panel.fontFam
              font.pixelSize: Style.font.body
              font.bold: true
            }
          }

          Text {
            id: cableMetaText
            textFormat: Text.PlainText
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: Model.neutralizeMarkup(
              [panel.profile || panel.tr("status.usb_short"), panel.usbMaxPower]
                .filter(function(x) { return x !== ""; })
                .join(" · ")
            )
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }
        }

        Item {
          width: parent.width
          height: Math.max(cableCodecText.implicitHeight, cableDefaultBtn.implicitHeight)

          Text {
            id: cableCodecText
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: cableDefaultBtn.left
            anchors.rightMargin: Style.spacing.sm
            anchors.verticalCenter: parent.verticalCenter
            text: Model.neutralizeMarkup(panel.codec !== "" ? panel.codec : "USB Audio")
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }

          Button {
            id: cableDefaultBtn
            visible: panel.usbSinkName !== ""
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            bordered: true
            selected: panel.usbDefaultAudio
            text: Model.neutralizeMarkup(
              panel.usbDefaultAudio ? panel.tr("cable.default_active") : panel.tr("cable.set_default")
            )
            foreground: panel.fgColor
            accent: panel.accColor
            fontFamily: panel.fontFam
            fontSize: Style.font.caption
            horizontalPadding: Style.spacing.sm
            verticalPadding: Style.space(2)
            onClicked: {
              if (!panel.usbDefaultAudio) panel.setUsbDefaultOutput();
            }
          }
        }

        Item {
          visible: panel.usbSinkName !== "" && panel.usbVolume >= 0
          width: parent.width
          height: Math.max(usbMuteBtn.implicitHeight, Style.space(22))

          Button {
            id: usbMuteBtn
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            iconText: panel.usbMuted ? "󰝟" : "󰕾"
            selected: panel.usbMuted
            bordered: true
            foreground: panel.fgColor
            accent: panel.accColor
            fontFamily: panel.fontFam
            fontSize: Style.font.caption
            horizontalPadding: Style.spacing.xs
            verticalPadding: Style.space(2)
            onClicked: panel.toggleUsbMute()
          }

          PanelSlider {
            id: usbVolSlider
            bar: panel.bar
            anchors.left: usbMuteBtn.right
            anchors.right: usbVolText.left
            anchors.leftMargin: Style.spacing.xs
            anchors.rightMargin: Style.spacing.xs
            anchors.verticalCenter: parent.verticalCenter
            minimum: 0
            maximum: 100
            step: 2
            integer: true
            value: panel.usbVolume >= 0 ? panel.usbVolume : 0
            // Gesture is bound to the sink shown when the drag starts; a sink switch mid-drag cancels it.
            property var gestureTarget: null
            property bool gestureCancelled: false
            onDraggingChanged: {
              if (dragging) {
                gestureTarget = panel.captureTarget();
                gestureCancelled = false;
              }
            }
            onReleased: function(v) {
              var bound = gestureTarget || panel.captureTarget();
              var cancelled = gestureCancelled;
              gestureTarget = null;
              gestureCancelled = false;
              if (cancelled) return;
              panel.setUsbVolume(v, bound);
            }
            onRightClicked: panel.toggleUsbMute()

            Connections {
              target: panel
              function onRawUsbSinkNameChanged() {
                if (usbVolSlider.dragging) usbVolSlider.gestureCancelled = true;
              }
            }
          }

          Text {
            id: usbVolText
            textFormat: Text.PlainText
            width: Style.space(38)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            horizontalAlignment: Text.AlignRight
            text: Model.neutralizeMarkup(
              panel.usbMuted
                ? panel.tr("cable.muted")
                : Math.round(usbVolSlider.dragging ? usbVolSlider.liveValue : Math.max(0, panel.usbVolume)) + "%"
            )
            color: panel.usbMuted ? panel.urgColor : panel.fgColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    // ── Battery Status Card ──
    Rectangle {
      visible: panel.battery >= 0 || panel.charging || panel.usbConnected
      width: parent.width
      height: battCardCol.implicitHeight + Style.spacing.md * 2
      radius: Style.cornerRadius
      color: panel.subtleBg

      Column {
        id: battCardCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: Style.spacing.md
        anchors.rightMargin: Style.spacing.md
        spacing: Style.spacing.xs

        Row {
          width: parent.width
          spacing: Style.spacing.sm

          Text {
            textFormat: Text.PlainText
            anchors.verticalCenter: parent.verticalCenter
            text: Model.batteryGlyph(panel.battery, panel.charging)
            color: (panel.battery >= 0 && panel.battery <= 15 && !panel.charging)
              ? panel.urgColor
              : (panel.charging ? panel.accColor : panel.fgColor)
            font.family: panel.fontFam
            font.pixelSize: Style.font.icon
          }

          Text {
            textFormat: Text.PlainText
            anchors.verticalCenter: parent.verticalCenter
            text: Model.neutralizeMarkup(
              panel.battery >= 0
                ? (panel.tr("battery.headset") + "  " + Model.formatLiveBattery(panel.battery, panel.batteryPrecise, panel.charging, panel.batteryEstimated))
                : ((panel.usbConnected && panel.usbChargeGain > 0)
                    ? (panel.tr("battery.headset") + "  " + panel.tr("battery.charging") + " (+" + panel.usbChargeGain + "%)")
                    : (panel.tr("battery.headset") + "  " + panel.tr("battery.charging")))
            )
            color: panel.fgColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.body
            font.bold: true
          }

          Text {
            textFormat: Text.PlainText
            anchors.verticalCenter: parent.verticalCenter
            visible: panel.charging || !panel.connected || panel.rcspConnected || panel.usbConnected
            text: Model.neutralizeMarkup(
              panel.usbConnected
                ? ((panel.usbChargeFull || panel.battery >= 100)
                    ? ("· " + panel.tr("battery.full"))
                    : (panel.batteryEstimated
                        ? ("· " + panel.tr("battery.charging") + " · " + panel.tr("status.usb_estimated"))
                        : (panel.battery >= 0
                            ? ("· " + panel.tr("battery.charging") + " · " + (panel.rcspConnected ? panel.tr("status.rcsp_live") : panel.tr("status.usb_live")))
                            : ("· " + panel.tr("status.usb_short")))))
                : (panel.charging
                    ? ("· " + panel.tr("battery.charging"))
                    : (!panel.connected
                        ? ("· " + (panel.batteryEstimated ? panel.tr("status.cached") : panel.tr("status.beacon")))
                        : (panel.rcspConnected ? ("· " + panel.tr("status.rcsp_live")) : "")))
            )
            color: (panel.charging && !(panel.usbConnected && panel.battery < 0)) ? panel.accColor : panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }
        }

        // Smooth Battery Level Progress Bar
        Rectangle {
          width: parent.width
          height: Style.space(6)
          radius: height / 2
          color: Qt.rgba(panel.fgColor.r, panel.fgColor.g, panel.fgColor.b, 0.14)

          Rectangle {
            width: parent.width * Model.batteryProgressRatio(
              panel.battery, panel.usbConnected, panel.rcspConnected, panel.usbChargeGain, panel.batteryPrecise
            )
            height: parent.height
            radius: parent.radius
            color: (panel.battery >= 0 && panel.battery <= 15 && !panel.charging)
              ? panel.urgColor
              : panel.accColor
            opacity: (panel.battery < 0 && panel.usbConnected) ? 0.72 : (panel.batteryEstimated ? 0.88 : 1.0)

            Behavior on width {
              NumberAnimation {
                duration: Style.duration(180)
                easing.type: Easing.OutCubic
              }
            }
          }
        }

        Text {
          textFormat: Text.PlainText
          visible: panel.usbConnected && (!panel.rcspConnected || panel.usbChargeEtaMinutes >= 0)
          width: parent.width
          text: Model.neutralizeMarkup(
            (panel.battery >= 0 && !panel.batteryEstimated)
              ? ((panel.usbChargeFull || panel.battery >= 100)
                  ? panel.tr("battery.full")
                  : Model.formatChargeEta(panel.tr, panel.usbChargeEtaMinutes))
              : (panel.battery >= 0
                  ? ((panel.usbChargeFull || panel.battery >= 100)
                      ? panel.tr("battery.usb_full_hint")
                      : Model.fmt(
                          panel.tr("battery.usb_est_detail"),
                          panel.usbChargeAnchor >= 0 ? panel.usbChargeAnchor : panel.battery,
                          panel.usbChargeGainPrecise >= 0 ? panel.usbChargeGainPrecise.toFixed(1) : Math.max(0, panel.usbChargeGain),
                          [Model.formatElapsedDuration(panel.usbChargeSeconds), Model.formatChargeEta(panel.tr, panel.usbChargeEtaMinutes)]
                            .filter(function(x) { return x !== ""; })
                            .join(" · ")))
                  : (panel.usbChargeMinutes > 0
                      ? Model.fmt(panel.tr("battery.usb_gain_detail"), Math.max(0, panel.usbChargeGain), panel.usbChargeMinutes)
                      : panel.tr("battery.usb_unknown_hint")))
          )
          color: panel.dimColor
          font.family: panel.fontFam
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
        }

        // Optional Left / Right / Case breakdown if reported
        Row {
          visible: panel.batteryLeft >= 0 || panel.batteryRight >= 0 || panel.batteryCase >= 0
          spacing: Style.spacing.lg

          Text {
            textFormat: Text.PlainText
            visible: panel.batteryLeft >= 0
            text: Model.neutralizeMarkup(panel.tr("battery.left") + ": " + Model.formatBattery(panel.batteryLeft))
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }

          Text {
            textFormat: Text.PlainText
            visible: panel.batteryRight >= 0
            text: Model.neutralizeMarkup(panel.tr("battery.right") + ": " + Model.formatBattery(panel.batteryRight))
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }

          Text {
            textFormat: Text.PlainText
            visible: panel.batteryCase >= 0
            text: Model.neutralizeMarkup(panel.tr("battery.case") + ": " + Model.formatBattery(panel.batteryCase))
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    // ── Error Banner (if any) ──
    Text {
      textFormat: Text.PlainText
      visible: panel.errorText !== ""
      width: parent.width
      text: Model.neutralizeMarkup(panel.errorText)
      color: panel.urgColor
      font.family: panel.fontFam
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    PanelSeparator { foreground: panel.fgColor }

    // ── Noise Control (ANC / Transparency / Off) ──
    SectionHeaderRow {
      title: panel.tr("section.anc")
      hint: panel.tr("anc.usb_unavailable")
      showHint: panel.wiredOnly || !panel.ancAvailable
    }

    ButtonGroup {
      width: parent.width
      enabled: panel.ancAvailable && panel.rcspConnected
      opacity: (panel.ancAvailable && panel.rcspConnected) ? 1.0 : 0.45
      options: panel.ancOpts
      value: panel.anc
      foreground: panel.fgColor
      accent: panel.accColor
      fontFamily: panel.fontFam
      onChanged: function(v) { panel.setAncMode(v); }
    }

    // ANC Strength Level (Light / Balanced / Deep) + Adaptive ANC when ANC is active
    Column {
      visible: panel.anc === "anc" && panel.ancAvailable
      enabled: panel.ancAvailable && panel.rcspConnected
      opacity: (panel.ancAvailable && panel.rcspConnected) ? 1.0 : 0.45
      width: parent.width
      spacing: Style.spacing.sm

      PanelSectionHeader {
        text: Model.neutralizeMarkup(panel.tr("section.anc_level"))
        foreground: panel.fgColor
        fontFamily: panel.fontFam
      }

      ButtonGroup {
        width: parent.width
        options: panel.ancLevelOpts
        value: panel.ancLevel
        foreground: panel.fgColor
        accent: panel.accColor
        fontFamily: panel.fontFam
        onChanged: function(v) { panel.setAncLevel(v); }
      }

      Toggle {
        width: parent.width
        label: Model.neutralizeMarkup(panel.tr("anc.adaptive"))
        checked: panel.adaptiveAnc
        foreground: panel.fgColor
        accent: panel.accColor
        fontFamily: panel.fontFam
        onClicked: panel.setAdaptiveAnc(!panel.adaptiveAnc)
      }
    }

    // Transparency Sub-Mode (Regular / Enhance Voice / Ambient) when Transparency is active
    Column {
      visible: panel.anc === "transparency" && panel.ancAvailable
      enabled: panel.ancAvailable && panel.rcspConnected
      opacity: (panel.ancAvailable && panel.rcspConnected) ? 1.0 : 0.45
      width: parent.width
      spacing: Style.spacing.sm

      PanelSectionHeader {
        text: Model.neutralizeMarkup(panel.tr("section.trans_level"))
        foreground: panel.fgColor
        fontFamily: panel.fontFam
      }

      ButtonGroup {
        width: parent.width
        options: panel.transLevelOpts
        value: panel.transLevel
        foreground: panel.fgColor
        accent: panel.accColor
        fontFamily: panel.fontFam
        onChanged: function(v) { panel.setTransLevel(v); }
      }
    }

    PanelSeparator { foreground: panel.fgColor }

    // ── Equalizer Presets & 10-Band Custom EQ ──
    SectionHeaderRow {
      title: panel.tr("section.eq")
      hint: (panel.wiredOnly || !panel.eqAvailable) ? panel.tr("eq.usb_unavailable") : panel.tr("section.bt_only")
      showHint: panel.wiredOnly || !panel.eqAvailable || !panel.rcspConnected
    }

    HorizontalChipScroller {
      enabled: panel.eqAvailable && panel.rcspConnected
      opacity: (panel.eqAvailable && panel.rcspConnected) ? 1.0 : 0.45
      options: panel.eqOpts
      value: panel.eq
      onChanged: function(v) { panel.setEqPreset(v); }
    }

    // 10-Band Custom Equalizer Sliders (shown when Custom EQ is selected)
    Column {
      visible: panel.eq === "custom" && panel.eqAvailable
      enabled: panel.eqAvailable && panel.rcspConnected
      opacity: (panel.eqAvailable && panel.rcspConnected) ? 1.0 : 0.45
      width: parent.width
      spacing: Style.spacing.xs

      Item {
        width: parent.width
        height: Math.max(eqHeaderLabel.implicitHeight, eqResetBtn.implicitHeight)

        Text {
          id: eqHeaderLabel
          textFormat: Text.PlainText
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          text: Model.neutralizeMarkup(panel.tr("eq.custom_bands"))
          color: panel.dimColor
          font.family: panel.fontFam
          font.pixelSize: Style.font.caption
          font.bold: true
        }

        Button {
          id: eqResetBtn
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: Model.neutralizeMarkup(panel.tr("eq.reset"))
          bordered: true
          foreground: panel.fgColor
          accent: panel.accColor
          fontFamily: panel.fontFam
          fontSize: Style.font.caption
          horizontalPadding: Style.spacing.sm
          verticalPadding: Style.space(2)
          onClicked: panel.resetEqBands()
        }
      }

      Repeater {
        model: 10

        Item {
          required property int index
          width: parent.width
          height: Style.space(22)

          readonly property int bandFreq: (panel.eqFrequencies && index < panel.eqFrequencies.length)
            ? Number(panel.eqFrequencies[index])
            : 1000
          readonly property int bandGain: (panel.eqBands && index < panel.eqBands.length)
            ? Number(panel.eqBands[index])
            : 0

          Text {
            id: freqText
            textFormat: Text.PlainText
            width: Style.space(36)
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: Model.neutralizeMarkup(Model.formatFreqLabel(parent.bandFreq) + "Hz")
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }

          PanelSlider {
            id: bandSlider
            bar: panel.bar
            anchors.left: freqText.right
            anchors.right: gainText.left
            anchors.leftMargin: Style.spacing.xs
            anchors.rightMargin: Style.spacing.xs
            anchors.verticalCenter: parent.verticalCenter
            minimum: -6
            maximum: 6
            step: 1
            integer: true
            tickCount: 13
            value: parent.bandGain
            // Gesture is bound to the headset shown when the drag starts; a device switch mid-drag cancels it.
            property var gestureTarget: null
            property bool gestureCancelled: false
            onDraggingChanged: {
              if (dragging) {
                gestureTarget = panel.captureTarget();
                gestureCancelled = false;
              }
            }
            onReleased: function(v) {
              var bound = gestureTarget || panel.captureTarget();
              var cancelled = gestureCancelled;
              gestureTarget = null;
              gestureCancelled = false;
              if (cancelled) return;
              panel.setEqBand(parent.index, v, bound);
            }
            onRightClicked: {
              panel.setEqBand(parent.index, 0);
            }

            Connections {
              target: panel
              function onTargetMacChanged() {
                if (bandSlider.dragging) bandSlider.gestureCancelled = true;
              }
            }
          }

          Text {
            id: gainText
            textFormat: Text.PlainText
            width: Style.space(42)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            horizontalAlignment: Text.AlignRight
            text: Model.neutralizeMarkup(Model.formatGainDb(bandSlider.dragging ? bandSlider.liveValue : parent.bandGain))
            color: panel.fgColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.caption
          }
        }
      }
    }

    PanelSeparator { foreground: panel.fgColor }

    // ── Device Features & Controls ──
    SectionHeaderRow {
      title: panel.tr("section.features")
      hint: panel.tr("section.bt_only")
      showHint: !panel.rcspConnected
    }

    Column {
      width: parent.width
      enabled: panel.rcspConnected
      opacity: panel.rcspConnected ? 1.0 : 0.45
      spacing: Style.spacing.sm

    Toggle {
      width: parent.width
      label: Model.neutralizeMarkup(panel.tr("feature.multipoint"))
      checked: panel.multipoint
      foreground: panel.fgColor
      accent: panel.accColor
      fontFamily: panel.fontFam
      onClicked: {
        if (!panel.rcspConnected) return;
        panel.multipoint = !panel.multipoint;
        panel.sendCtl({ cmd: "multipoint", enabled: panel.multipoint }, ["multipoint", panel.multipoint ? "on" : "off"]);
      }
    }

    Toggle {
      width: parent.width
      label: Model.neutralizeMarkup(panel.tr("feature.game_mode"))
      checked: panel.gameMode
      foreground: panel.fgColor
      accent: panel.accColor
      fontFamily: panel.fontFam
      onClicked: {
        if (!panel.rcspConnected) return;
        panel.gameMode = !panel.gameMode;
        panel.sendCtl({ cmd: "game-mode", enabled: panel.gameMode }, ["game-mode", panel.gameMode ? "on" : "off"]);
      }
    }

    Toggle {
      width: parent.width
      label: Model.neutralizeMarkup(panel.tr("feature.auto_answer"))
      checked: panel.autoAnswer
      foreground: panel.fgColor
      accent: panel.accColor
      fontFamily: panel.fontFam
      onClicked: {
        if (!panel.rcspConnected) return;
        panel.autoAnswer = !panel.autoAnswer;
        panel.sendCtl({ cmd: "auto-answer", enabled: panel.autoAnswer }, ["auto-answer", panel.autoAnswer ? "on" : "off"]);
      }
    }

    // Find My Headphones Row
    Item {
      width: parent.width
      height: Math.max(findLabel.implicitHeight, findBtn.implicitHeight)

      Text {
        id: findLabel
        textFormat: Text.PlainText
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        text: Model.neutralizeMarkup(panel.tr("feature.find"))
        color: panel.fgColor
        font.family: panel.fontFam
        font.pixelSize: Style.font.body
      }

      Button {
        id: findBtn
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        iconText: panel.finding ? "󰂞" : "󰂜"
        text: Model.neutralizeMarkup(panel.finding ? panel.tr("feature.find_stop") : panel.tr("feature.find_ring"))
        selected: panel.finding
        bordered: true
        foreground: panel.fgColor
        accent: panel.accColor
        fontFamily: panel.fontFam
        fontSize: Style.font.caption
        horizontalPadding: Style.spacing.sm
        verticalPadding: Style.space(4)
        onClicked: {
          if (!panel.rcspConnected) return;
          panel.finding = !panel.finding;
          panel.sendCtl({ cmd: "find", enabled: panel.finding }, ["find", panel.finding ? "on" : "off"]);
        }
      }
    }
    }

    PanelSeparator { foreground: panel.fgColor }

    // ── Collapsible MFB Button Controls Section ──
    Button {
      width: parent.width
      leftAlign: true
      iconText: panel.showGestures ? "󰅀" : (Commons.I18n.rightToLeft ? "󰅁" : "󰅂")
      text: Model.neutralizeMarkup(panel.tr("section.gestures"))
      foreground: panel.fgColor
      accent: panel.accColor
      fontFamily: panel.fontFam
      fontSize: Style.font.caption
      onClicked: panel.showGestures = !panel.showGestures
    }

    Column {
      visible: panel.showGestures
      enabled: panel.rcspConnected
      opacity: panel.rcspConnected ? 1.0 : 0.45
      width: parent.width
      spacing: Style.spacing.xs

      Repeater {
        model: panel.gestureSlotOpts

        Item {
          required property var modelData
          width: parent.width
          height: Math.max(slotText.implicitHeight, slotBtn.implicitHeight)

          Text {
            id: slotText
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: Model.neutralizeMarkup(modelData.label)
            color: panel.dimColor
            font.family: panel.fontFam
            font.pixelSize: Style.font.bodySmall
          }

          Button {
            id: slotBtn
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            bordered: true
            text: Model.neutralizeMarkup(Model.gestureActionLabel(panel.tr, panel.gestures, modelData.key))
            foreground: panel.fgColor
            accent: panel.accColor
            fontFamily: panel.fontFam
            fontSize: Style.font.caption
            horizontalPadding: Style.spacing.sm
            verticalPadding: Style.space(3)
            onClicked: panel.cycleGestureAction(modelData.key)
          }
        }
      }

      // Long-press ANC cycle modes
      Text {
        textFormat: Text.PlainText
        text: Model.neutralizeMarkup(panel.tr("gesture.anc_cycle"))
        color: panel.dimColor
        font.family: panel.fontFam
        font.pixelSize: Style.font.caption
      }

      HorizontalChipScroller {
        options: panel.ancCycleOpts
        value: panel.ancCycle
        onChanged: function(v) {
          panel.ancCycle = v;
          panel.sendCtl({ cmd: "anc-cycle", mode: v }, ["anc-cycle", v]);
        }
      }
    }
        }
      }
    }
  }
}
