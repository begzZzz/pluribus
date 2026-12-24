import QtQuick
import "."

// Original procedural avatar: the collective. A central core of light (Pluribus) with
// four smaller cores (the team's IAs) on tilted orbits, joined to it by light filaments
// where pulses travel to the centre. A faint neural sphere surrounds them.
// Performance: every shape is painted ONCE into a Canvas (again only on resize); motion
// only moves, scales, rotates or fades those finished items, so no frame repaints a path.
// One 30 fps clock drives everything (Qt's animators would render as fast as possible
// inside a QQuickWidget). With `animate` false the clock stops and a calm pose is shown.
Item {
    id: avatar
    property bool animate: true
    // What the assistant is really doing: idle, listening, hearing, transcribing, thinking, speaking.
    property string phase: "idle"
    property real level: 0              // loudness of the microphone, 0..1
    readonly property bool ears: phase === "listening" || phase === "hearing"
    readonly property bool busy: phase === "thinking" || phase === "transcribing" || phase === "preparing"
    readonly property color tone: ears ? Theme.blue : phase === "speaking" ? Theme.magenta : busy ? Theme.violet : "transparent"
    readonly property real s: Math.min(width, height)
    property real t: 0  // seconds of animation
    readonly property real tau: Math.PI * 2
    readonly property real cx: width / 2
    readonly property real cy: height / 2

    Timer {
        interval: 33
        repeat: true
        running: avatar.animate
        onTriggered: avatar.t = (avatar.t + interval / 1000 * (avatar.busy ? 5 : avatar.phase === "speaking" ? 2 : 1)) % 3600
    }

    // Deterministic pseudo-random generator: the sphere looks the same on every start.
    function rng(seed) {
        let state = seed
        return function () {
            state = (state * 1103515245 + 12345) % 2147483648
            return state / 2147483648
        }
    }

    // ---- the state, as two rings: they follow the voice when the microphone is open ----
    Repeater {
        model: 2
        Rectangle {
            required property int index
            anchors.centerIn: parent
            visible: avatar.phase !== "idle"
            width: avatar.s * (0.62 + index * 0.16) * (1 + (avatar.ears ? avatar.level * 0.35 : 0))
            height: width; radius: width / 2
            color: "transparent"
            border.width: index === 0 ? 3 : 1.5
            border.color: avatar.tone
            opacity: (index === 0 ? 0.75 : 0.4) * (avatar.animate && !avatar.ears ? 0.65 + 0.35 * Math.sin(avatar.t * 1.4 + index) : 1)
        }
    }

    // ---- soft glow behind everything (static) ----
    Canvas {
        anchors.centerIn: parent
        width: avatar.s; height: width
        onWidthChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const c = width / 2
            const glow = ctx.createRadialGradient(c, c, 0, c, c, c)
            glow.addColorStop(0.0, Qt.rgba(0.55, 0.30, 0.95, 0.30))
            glow.addColorStop(0.45, Qt.rgba(0.42, 0.20, 0.85, 0.12))
            glow.addColorStop(1.0, Qt.rgba(0.30, 0.12, 0.60, 0.0))
            ctx.fillStyle = glow
            ctx.fillRect(0, 0, width, width)
            // thin sphere edge
            ctx.strokeStyle = Qt.rgba(0.75, 0.55, 1.0, 0.28)
            ctx.lineWidth = 1
            ctx.beginPath()
            ctx.arc(c, c, c * 0.96, 0, Math.PI * 2)
            ctx.stroke()
        }
    }

    // ---- faint neural sphere, slowly turning ----
    Canvas {
        anchors.centerIn: parent
        width: avatar.s * 0.94; height: width
        opacity: 0.55
        onWidthChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const rand = avatar.rng(11)
            const c = width / 2, radius = width * 0.48
            const nodes = []
            for (let i = 0; i < 46; i++) {
                const angle = rand() * Math.PI * 2
                const r = radius * Math.sqrt(0.15 + 0.85 * rand())
                nodes.push({ x: c + Math.cos(angle) * r, y: c + Math.sin(angle) * r, blue: rand() < 0.3 })
            }
            ctx.lineWidth = 1
            for (let i = 0; i < nodes.length; i++) {
                let links = 0
                for (let j = i + 1; j < nodes.length && links < 2; j++) {
                    const dx = nodes[i].x - nodes[j].x, dy = nodes[i].y - nodes[j].y
                    if (Math.sqrt(dx * dx + dy * dy) < radius * 0.32) {
                        ctx.strokeStyle = nodes[i].blue ? Qt.rgba(0.38, 0.65, 0.98, 0.22) : Qt.rgba(0.70, 0.50, 1.0, 0.22)
                        ctx.beginPath()
                        ctx.moveTo(nodes[i].x, nodes[i].y)
                        ctx.lineTo(nodes[j].x, nodes[j].y)
                        ctx.stroke()
                        links++
                    }
                }
            }
            for (const node of nodes) {
                ctx.fillStyle = node.blue ? Qt.rgba(0.49, 0.83, 0.99, 0.7) : Qt.rgba(0.85, 0.75, 1.0, 0.7)
                ctx.beginPath()
                ctx.arc(node.x, node.y, Math.max(1, width * 0.004), 0, Math.PI * 2)
                ctx.fill()
            }
        }
        rotation: avatar.animate ? (avatar.t * 2) % 360 : 0  // one turn every 3 minutes
    }

    // ---- orbits: tilted ellipses (painted once) ----
    readonly property var orbits: [
        // radius (share of s), flattening, tilt (deg), speed (rad/s), phase, colour, size
        { r: 0.40, k: 0.36, tilt: -18, speed: 0.32, phase: 0.0, color: "#c4b5fd", size: 0.17 },
        { r: 0.40, k: 0.36, tilt: -18, speed: 0.32, phase: Math.PI, color: "#a78bfa", size: 0.155 },
        { r: 0.33, k: 0.42, tilt: 24, speed: -0.42, phase: Math.PI / 2, color: "#93c5fd", size: 0.145 },
        { r: 0.33, k: 0.42, tilt: 24, speed: -0.42, phase: Math.PI * 1.5, color: "#d8b4fe", size: 0.15 }
    ]

    Repeater {
        model: [0, 2]  // one ellipse per orbit pair
        Canvas {
            required property int modelData
            readonly property var o: avatar.orbits[modelData]
            anchors.centerIn: parent
            width: avatar.s * o.r * 2 + 4; height: avatar.s * o.r * 2 * o.k + 4
            rotation: o.tilt
            onWidthChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.reset()
                const g = ctx.createLinearGradient(0, 0, width, 0)
                g.addColorStop(0.0, Qt.rgba(0.65, 0.45, 1.0, 0.10))
                g.addColorStop(0.5, Qt.rgba(0.80, 0.65, 1.0, 0.55))
                g.addColorStop(1.0, Qt.rgba(0.38, 0.65, 0.98, 0.15))
                ctx.strokeStyle = g
                ctx.lineWidth = 1.2
                ctx.beginPath()
                ctx.ellipse(2, 2, width - 4, height - 4)
                ctx.stroke()
            }
        }
    }

    // Position of satellite i at time t: on its ellipse, then rotated by the orbit's tilt.
    // depth in [-1, 1]: positive = in front of the core.
    function orbitPoint(i) {
        const o = orbits[i]
        const a = o.phase + (animate ? t * o.speed : 0.35)
        const ex = Math.cos(a) * s * o.r
        const ey = Math.sin(a) * s * o.r * o.k
        const tilt = o.tilt * Math.PI / 180
        return { x: cx + ex * Math.cos(tilt) - ey * Math.sin(tilt),
                 y: cy + ex * Math.sin(tilt) + ey * Math.cos(tilt),
                 depth: Math.sin(a) }
    }

    // ---- filaments and pulses: core <-> each satellite (no repaint: rotated gradients) ----
    Repeater {
        model: 4
        Item {
            id: link
            required property int index
            readonly property var p: avatar.orbitPoint(index)
            readonly property real dx: p.x - avatar.cx
            readonly property real dy: p.y - avatar.cy
            readonly property real len: Math.sqrt(dx * dx + dy * dy)
            z: p.depth > 0 ? 4 : 1
            x: avatar.cx
            y: avatar.cy
            rotation: Math.atan2(dy, dx) * 180 / Math.PI
            transformOrigin: Item.TopLeft
            opacity: 0.55 + 0.35 * (p.depth + 1) / 2

            Rectangle {  // the filament
                y: -height / 2
                width: link.len
                height: Math.max(1.5, avatar.s * 0.004)
                radius: height / 2
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: Qt.rgba(0.96, 0.90, 1.0, 0.85) }
                    GradientStop { position: 0.6; color: Qt.rgba(0.66, 0.45, 1.0, 0.45) }
                    GradientStop { position: 1.0; color: avatar.orbits[link.index].color }
                }
            }
            Rectangle {  // a pulse travelling from the satellite to the core
                readonly property real f: 1 - ((avatar.t * 0.45 + link.index * 0.27) % 1)
                visible: avatar.animate
                x: link.len * f - width / 2
                y: -height / 2
                width: Math.max(4, avatar.s * 0.016); height: width; radius: width / 2
                color: link.index === 2 ? "#bae6fd" : "#f5e8ff"
                opacity: Math.sin(Math.PI * f)
            }
        }
    }

    // ---- satellites: the IAs of the team (each painted once) ----
    Repeater {
        model: 4
        Canvas {
            required property int index
            readonly property var o: avatar.orbits[index]
            readonly property var p: avatar.orbitPoint(index)
            width: avatar.s * o.size; height: width
            x: p.x - width / 2
            y: p.y - height / 2
            z: p.depth > 0 ? 5 : 0
            scale: 0.78 + 0.22 * (p.depth + 1) / 2  // nearer = bigger
            opacity: 0.70 + 0.30 * (p.depth + 1) / 2
            onWidthChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.reset()
                const c = width / 2
                const glow = ctx.createRadialGradient(c, c, 0, c, c, c)
                glow.addColorStop(0.0, Qt.rgba(1, 1, 1, 0.95))
                glow.addColorStop(0.25, o.color)
                glow.addColorStop(0.55, Qt.rgba(0.55, 0.36, 0.96, 0.45))
                glow.addColorStop(1.0, Qt.rgba(0.49, 0.23, 0.93, 0.0))
                ctx.fillStyle = glow
                ctx.beginPath()
                ctx.arc(c, c, c, 0, Math.PI * 2)
                ctx.fill()
                // inner network ring: each IA is a small mind of its own
                ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.45)
                ctx.lineWidth = 1
                ctx.beginPath()
                ctx.arc(c, c, c * 0.42, 0, Math.PI * 2)
                ctx.stroke()
            }
        }
    }

    // ---- the central core (painted once, breathing) ----
    Canvas {
        id: core
        z: 3
        anchors.centerIn: parent
        width: avatar.s * 0.50; height: width
        scale: 1.0 + (avatar.animate ? 0.035 * Math.sin(avatar.t * avatar.tau / 5.0) : 0)
                   + (avatar.ears ? avatar.level * 0.30 : 0)
                   + (avatar.phase === "speaking" && avatar.animate ? 0.06 * Math.abs(Math.sin(avatar.t * 3.1)) : 0)
        onWidthChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const c = width / 2
            // halo
            const halo = ctx.createRadialGradient(c, c, 0, c, c, c)
            halo.addColorStop(0.0, Qt.rgba(1.0, 0.97, 1.0, 1.0))
            halo.addColorStop(0.16, Qt.rgba(0.93, 0.84, 1.0, 0.95))
            halo.addColorStop(0.38, Qt.rgba(0.66, 0.45, 1.0, 0.70))
            halo.addColorStop(0.62, Qt.rgba(0.45, 0.25, 0.90, 0.25))
            halo.addColorStop(1.0, Qt.rgba(0.40, 0.20, 0.85, 0.0))
            ctx.fillStyle = halo
            ctx.beginPath()
            ctx.arc(c, c, c, 0, Math.PI * 2)
            ctx.fill()
            // inner network: six minds around one centre, each linked to the centre and its neighbours
            const pts = []
            for (let i = 0; i < 6; i++) {
                const a = -Math.PI / 2 + i * Math.PI / 3
                pts.push([c + Math.cos(a) * c * 0.27, c + Math.sin(a) * c * 0.27])
            }
            ctx.strokeStyle = Qt.rgba(0.55, 0.32, 0.92, 0.55)
            ctx.lineWidth = Math.max(1, width * 0.006)
            for (let i = 0; i < 6; i++) {
                const next = pts[(i + 1) % 6]
                ctx.beginPath()
                ctx.moveTo(c, c)
                ctx.lineTo(pts[i][0], pts[i][1])
                ctx.lineTo(next[0], next[1])
                ctx.stroke()
            }
            ctx.fillStyle = Qt.rgba(0.45, 0.22, 0.85, 0.85)
            for (const p of pts) {
                ctx.beginPath()
                ctx.arc(p[0], p[1], Math.max(1.5, width * 0.018), 0, Math.PI * 2)
                ctx.fill()
            }
            // crisp ring and a touch of blue
            ctx.strokeStyle = Qt.rgba(0.96, 0.92, 1.0, 0.75)
            ctx.lineWidth = Math.max(1, width * 0.008)
            ctx.beginPath()
            ctx.arc(c, c, c * 0.46, 0, Math.PI * 2)
            ctx.stroke()
            ctx.strokeStyle = Qt.rgba(0.49, 0.83, 0.99, 0.55)
            ctx.beginPath()
            ctx.arc(c, c, c * 0.56, -0.9, 0.7)
            ctx.stroke()
        }
    }
}
