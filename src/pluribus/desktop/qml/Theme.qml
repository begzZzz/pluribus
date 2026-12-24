pragma Singleton
import QtQuick

// Design tokens. Palette rule: ~70% purple/violet/magenta, ~30% blue accents.
QtObject {
    readonly property color bg: "#0b0814"
    readonly property color bgDeep: "#06040c"
    readonly property color surface: "#140e22"
    readonly property color surfaceHi: "#1d1531"
    readonly property color border: "#34225a"
    readonly property color borderHi: "#6d3fd0"

    readonly property color purple: "#8b5cf6"
    readonly property color violet: "#a855f7"
    readonly property color magenta: "#e45be9"
    readonly property color deepPurple: "#4c1d95"
    readonly property color blue: "#38bdf8"
    readonly property color blueSoft: "#60a5fa"

    readonly property color text: "#f3edfc"
    readonly property color textMuted: "#b6aacd"
    // Contrast (WCAG AA, >= 4.5:1) checked against bg #0b0814 and the card top #2b1c4a.
    readonly property color textDim: "#a196bb"    // 5.55:1 on cards
    readonly property color link: "#c084fc"       // 5.81:1 on cards; violet itself is for icons only

    readonly property color ok: "#34d399"
    readonly property color warning: "#fbbf24"
    readonly property color error: "#f87171"
    readonly property color neutral: "#8b80a3"

    readonly property string font: "Segoe UI"
    readonly property string iconFont: "Segoe Fluent Icons"
    readonly property int radius: 16

    // Segoe Fluent Icons code points.
    readonly property var icons: ({
        "home": "\uE80F", "conversation": "\uE8BD", "flow": "\uE8BD", "intelligences": "\uE99A",
        "departments": "\uE716", "projects": "\uE8B7", "memory": "\uE8F1",
        "routines": "\uE823", "settings": "\uE713", "analyze": "\uE721",
        "integrate": "\uE71B", "context": "\uE895", "planning": "\uE787",
        "area": "\uE8B7", "inbox": "\uE8A5", "now": "\uE9D2", "lock": "\uE72E",
        "folder": "\uE838", "refresh": "\uE72C",
        "mic": "\uE720", "send": "\uE724", "attach": "\uE723", "stop": "\uE71A",
        "history": "\uE81C", "copy": "\uE8C8", "keep": "\uE74E", "add": "\uE710", "remove": "\uE74D",
        "close": "\uE711", "check": "\uE73E"
    })

    function tone(name) {
        return name === "ok" ? ok : name === "warning" ? warning : name === "error" ? error : name === "info" ? blueSoft : neutral
    }
    function icon(name) { return icons[name] !== undefined ? icons[name] : "\uE8B7" }
}
