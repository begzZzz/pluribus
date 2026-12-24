import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// "Integrar IAs": a free canvas with notes, the live map of the demand and (0.8d) terminals.
// Data comes from `canvas` (CanvasBridge). Blocks live in a ListModel synced by id, so
// an update never recreates a block (a note being typed, later a running terminal).
Rectangle {
    id: root
    color: Theme.bg
    implicitWidth: 1170
    implicitHeight: 900

    // Local view state; the bridge saves it after a short pause.
    property real zoom: canvas ? canvas.viewport.zoom : 1
    property real vx: canvas ? canvas.viewport.x : 0
    property real vy: canvas ? canvas.viewport.y : 0
    property int cascade: 0
    property int blockCount: 0          // blocks of the workspace on screen
    readonly property real minZoom: 0.25
    readonly property real maxZoom: 2.0

    ListModel { id: blockModel }

    function syncBlocks() {
        if (!canvas) return
        var blocks = canvas.canvasBlocks, shownCount = 0
        var wanted = {}
        for (var i = 0; i < blocks.length; i++) wanted[blocks[i].id] = i
        for (var j = blockModel.count - 1; j >= 0; j--)
            if (wanted[blockModel.get(j).blockId] === undefined) blockModel.remove(j)
        for (var k = 0; k < blocks.length; k++) {
            var b = blocks[k], found = -1
            for (var m = 0; m < blockModel.count; m++) if (blockModel.get(m).blockId === b.id) { found = m; break }
            var data = { blockId: b.id, kind: b.kind, title: b.title, noteText: b.text, bx: b.x, by: b.y,
                         bw: b.width, bh: b.height, order: k, shown: b.shown }
            if (b.shown) shownCount += 1
            if (found < 0) blockModel.append(data)
            else for (var key in data) if (blockModel.get(found)[key] !== data[key]) blockModel.setProperty(found, key, data[key])
        }
        blockCount = shownCount
    }
    function pushViewport() { if (canvas) canvas.setViewport(zoom, vx, vy) }
    function zoomAt(factor, px, py) {
        var nz = Math.min(maxZoom, Math.max(minZoom, zoom * factor))
        var wx = vx + px / zoom, wy = vy + py / zoom   // canvas point under the cursor stays put
        vx = wx - px / nz; vy = wy - py / nz; zoom = nz
        pushViewport()
    }
    // Where a new block goes: the middle of what is on screen, a little lower each time.
    function newSpot(w, h) {
        cascade = (cascade + 1) % 6
        return Qt.point(vx + (view.width / zoom - w) / 2 + cascade * 24, vy + (view.height / zoom - h) / 2 + cascade * 24)
    }
    function fitAll() {
        if (blockCount === 0) { zoom = 1; vx = 0; vy = 0; pushViewport(); return }
        var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9
        for (var i = 0; i < blockModel.count; i++) {
            var b = blockModel.get(i)
            if (!b.shown) continue
            x0 = Math.min(x0, b.bx); y0 = Math.min(y0, b.by); x1 = Math.max(x1, b.bx + b.bw); y1 = Math.max(y1, b.by + b.bh)
        }
        var margin = 40
        zoom = Math.min(maxZoom, Math.max(minZoom, Math.min(1, (view.width - 2 * margin) / (x1 - x0),
                                                            (view.height - 2 * margin) / (y1 - y0))))
        vx = x0 - (view.width / zoom - (x1 - x0)) / 2
        vy = y0 - (view.height / zoom - (y1 - y0)) / 2
        pushViewport()
    }

    Connections {
        target: canvas
        function onBlocksChanged() { root.syncBlocks() }
        function onWorkspaceSwitched() {
            root.zoom = canvas.viewport.zoom; root.vx = canvas.viewport.x; root.vy = canvas.viewport.y
            root.syncBlocks()
        }
    }
    Connections { target: canvas; function onFitRequested() { Qt.callLater(root.fitAll) } }
    Component.onCompleted: syncBlocks()

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 24
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                spacing: 2
                UiText { text: "Integrar IAs"; font.pixelSize: 30; font.bold: true }
                UiText {
                    text: "Um espaço livre para notas, o mapa da demanda, terminais e conversas entre as IAs."
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                    color: Theme.textMuted
                    font.pixelSize: 14
                }
            }
            Item { Layout.fillWidth: true }
            PButton {
                objectName: "addNoteButton"
                label: "Nova nota"
                onClicked: { var p = root.newSpot(280, 200); canvas.addNote(p.x, p.y) }
            }
            PButton {
                objectName: "addDemandButton"
                label: "Mapa da demanda"
                enabled: canvas && !canvas.hasDemandBlock
                onClicked: { var p = root.newSpot(900, 420); canvas.addDemand(p.x, p.y) }
            }
            PButton {
                objectName: "addTeamButton"
                label: "Conversa do time"
                enabled: canvas && !canvas.hasTeamBlock
                onClicked: { var p = root.newSpot(720, 640); canvas.addTeam(p.x, p.y) }
            }
            PButton {
                objectName: "addConversationButton"
                label: "Conversa entre IAs"
                onClicked: { var p = root.newSpot(720, 560); canvas.addConversation(p.x, p.y) }
            }
            PButton {
                objectName: "addTerminalButton"
                label: "Terminal"
                enabled: canvas && canvas.terminalsAvailable
                onClicked: { var p = root.newSpot(760, 460); canvas.addTerminal(p.x, p.y) }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            visible: canvas && canvas.notice.length > 0
            implicitHeight: noticeRow.implicitHeight + 16
            radius: 10
            color: Qt.rgba(0.98, 0.75, 0.14, 0.10)
            border.color: Theme.warning
            RowLayout {
                id: noticeRow
                anchors { fill: parent; margins: 8 }
                UiText { objectName: "noticeText"; Layout.fillWidth: true; text: canvas ? canvas.notice : ""; wrapMode: Text.Wrap }
                PButton { label: "Ok"; implicitHeight: 30; onClicked: canvas.dismissNotice() }
            }
        }

        WorkspaceBar { Layout.fillWidth: true }

        // ---------- the canvas ----------
        Rectangle {
            id: view
            objectName: "canvasView"
            Layout.fillWidth: true
            Layout.fillHeight: true
            radius: 16
            color: Theme.bgDeep
            border.color: Theme.border
            clip: true
            activeFocusOnTab: true
            Accessible.role: Accessible.Pane
            Accessible.name: "Canvas. Setas movem a visão, mais e menos mudam o zoom, 0 ajusta à tela."
            FocusRing { ringRadius: 16 }
            Keys.onPressed: function (event) {
                var step = 60 / root.zoom
                if (event.key === Qt.Key_Left) root.vx -= step
                else if (event.key === Qt.Key_Right) root.vx += step
                else if (event.key === Qt.Key_Up) root.vy -= step
                else if (event.key === Qt.Key_Down) root.vy += step
                else if (event.key === Qt.Key_Plus || event.key === Qt.Key_Equal) { root.zoomAt(1.2, width / 2, height / 2); event.accepted = true; return }
                else if (event.key === Qt.Key_Minus) { root.zoomAt(1 / 1.2, width / 2, height / 2); event.accepted = true; return }
                else if (event.key === Qt.Key_0) { root.fitAll(); event.accepted = true; return }
                else return
                root.pushViewport()
                event.accepted = true
            }

            // Dot grid that follows pan and zoom (painted only when the view changes).
            Canvas {
                id: grid
                anchors.fill: parent
                readonly property real spacing: 32 * root.zoom
                onPaint: {
                    var c = getContext("2d"); c.clearRect(0, 0, width, height)
                    if (spacing < 8) return
                    c.fillStyle = "rgba(139, 92, 246, 0.22)"
                    var ox = -((root.vx * root.zoom) % spacing), oy = -((root.vy * root.zoom) % spacing)
                    for (var x = ox; x < width; x += spacing)
                        for (var y = oy; y < height; y += spacing) c.fillRect(x, y, 2, 2)
                }
                Connections {
                    target: root
                    function onZoomChanged() { grid.requestPaint() }
                    function onVxChanged() { grid.requestPaint() }
                    function onVyChanged() { grid.requestPaint() }
                }
                onWidthChanged: requestPaint()
                onHeightChanged: requestPaint()
            }

            // Background: drag to move the view, wheel to zoom around the cursor.
            MouseArea {
                anchors.fill: parent
                cursorShape: pressed ? Qt.ClosedHandCursor : Qt.ArrowCursor
                property point start
                property real startVx
                property real startVy
                onPressed: function (mouse) { view.forceActiveFocus(); start = Qt.point(mouse.x, mouse.y); startVx = root.vx; startVy = root.vy }
                onPositionChanged: function (mouse) {
                    root.vx = startVx - (mouse.x - start.x) / root.zoom
                    root.vy = startVy - (mouse.y - start.y) / root.zoom
                }
                onReleased: root.pushViewport()
                onWheel: function (wheel) { root.zoomAt(wheel.angleDelta.y > 0 ? 1.1 : 1 / 1.1, wheel.x, wheel.y); wheel.accepted = true }
            }

            Item {
                id: world
                objectName: "canvasWorld"
                x: -root.vx * root.zoom
                y: -root.vy * root.zoom
                scale: root.zoom
                transformOrigin: Item.TopLeft
                Repeater {
                    model: blockModel
                    delegate: CanvasBlock {
                        z: order
                        space: world
                        viewZoom: root.zoom
                        demand: canvas ? canvas.demand : ({})
                    }
                }
            }

            UiText {
                anchors.centerIn: parent
                visible: root.blockCount === 0
                horizontalAlignment: Text.AlignHCenter
                text: "O canvas está vazio.\nUse \"Terminal\" para abrir uma IA, ou \"Nova nota\" para escrever."
                color: Theme.textMuted
            }

            // Zoom controls.
            Row {
                anchors { right: parent.right; bottom: parent.bottom; margins: 12 }
                spacing: 6
                PButton { implicitHeight: 32; implicitWidth: 36; label: "−"; Accessible.name: "Diminuir zoom"; onClicked: root.zoomAt(1 / 1.2, view.width / 2, view.height / 2) }
                Rectangle {
                    width: 64; height: 32; radius: 10; color: Theme.surface; border.color: Theme.border
                    UiText { objectName: "zoomLabel"; anchors.centerIn: parent; text: Math.round(root.zoom * 100) + "%" }
                }
                PButton { implicitHeight: 32; implicitWidth: 36; label: "+"; Accessible.name: "Aumentar zoom"; onClicked: root.zoomAt(1.2, view.width / 2, view.height / 2) }
                PButton { objectName: "fitButton"; implicitHeight: 32; label: "Ajustar à tela"; onClicked: root.fitAll() }
            }
        }
    }
}
