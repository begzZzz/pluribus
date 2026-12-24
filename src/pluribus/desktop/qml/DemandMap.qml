import QtQuick
import QtQuick.Shapes
import QtQuick.Controls.Basic
import "."

// The current demand as blocks and arrows (data from orchestration/canvas.py).
// Read-only: it shows where the demand stands; actions stay on the Demandas screen.
Item {
    id: map
    property var graph: ({})
    readonly property var nodes: graph && graph.nodes ? graph.nodes : []
    readonly property var edges: graph && graph.edges ? graph.edges : []
    readonly property real cellW: 200
    readonly property real cellH: 104
    readonly property real gapX: 56
    readonly property real gapY: 22
    readonly property real contentW: (maxColumn() + 1) * (cellW + gapX) - gapX
    readonly property real contentH: (maxRow() + 1) * (cellH + gapY) - gapY
    // Shrink to fit, but never below 70% (text must stay readable); beyond that, scroll.
    readonly property real fit: nodes.length ? Math.max(0.7, Math.min(1, width / contentW, height / contentH)) : 1

    function maxColumn() { var m = 0; for (var i = 0; i < nodes.length; i++) m = Math.max(m, nodes[i].column); return m }
    function maxRow() { var m = 0; for (var i = 0; i < nodes.length; i++) m = Math.max(m, nodes[i].row); return m }
    function nodeById(id) { for (var i = 0; i < nodes.length; i++) if (nodes[i].id === id) return nodes[i]; return null }
    function nodeX(n) { return n.column * (cellW + gapX) }
    function nodeY(n) { return n.row * (cellH + gapY) }
    function stateColor(state) {
        switch (state) {
        case "concluido": return Theme.ok
        case "com_aviso": return Theme.warning
        case "dado_sensivel": return Theme.error
        case "aguardando_aprovacao": case "aprovado": return Theme.violet
        case "liberado": case "pego_pela_ia": return Theme.blue
        case "pronta": return Theme.link
        default: return Theme.neutral
        }
    }

    Flickable {
        id: scroller
        objectName: "demandMapScroller"
        anchors.fill: parent
        clip: true
        contentWidth: map.contentW * map.fit
        contentHeight: map.contentH * map.fit
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.horizontal: ScrollBar { policy: scroller.contentWidth > scroller.width ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded }
        ScrollBar.vertical: ScrollBar { }

    Item {
        id: content
        width: map.contentW
        height: map.contentH
        scale: map.fit
        transformOrigin: Item.TopLeft
        x: Math.max(0, (scroller.width - width * scale) / 2)
        y: Math.max(0, (scroller.height - height * scale) / 2)

        Repeater {
            model: map.edges
            delegate: Shape {
                id: edge
                required property var modelData
                readonly property var from: map.nodeById(modelData.from)
                readonly property var to: map.nodeById(modelData.to)
                readonly property real sx: from ? map.nodeX(from) + map.cellW : 0
                readonly property real sy: from ? map.nodeY(from) + map.cellH / 2 : 0
                readonly property real ex: to ? map.nodeX(to) : 0
                readonly property real ey: to ? map.nodeY(to) + map.cellH / 2 : 0
                visible: from !== null && to !== null
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeColor: Qt.rgba(0.66, 0.55, 0.97, 0.55)
                    strokeWidth: 2
                    fillColor: "transparent"
                    startX: edge.sx; startY: edge.sy
                    PathCubic {
                        x: edge.ex; y: edge.ey
                        control1X: edge.sx + map.gapX * 0.6; control1Y: edge.sy
                        control2X: edge.ex - map.gapX * 0.6; control2Y: edge.ey
                    }
                }
            }
        }

        Repeater {
            model: map.nodes
            delegate: Rectangle {
                required property var modelData
                objectName: "mapNode_" + modelData.id
                x: map.nodeX(modelData); y: map.nodeY(modelData)
                width: map.cellW; height: map.cellH
                radius: 12
                color: Theme.surfaceHi
                border.color: map.stateColor(modelData.state)
                border.width: 2
                Accessible.role: Accessible.StaticText
                Accessible.name: modelData.title + ". " + modelData.stateLabel
                Column {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 3
                    UiText { width: parent.width; text: modelData.title; font.bold: true; font.pixelSize: 14 }
                    UiText { width: parent.width; text: modelData.subtitle; color: Theme.textMuted; font.pixelSize: 12 }
                    Row {
                        spacing: 6
                        Rectangle { width: 9; height: 9; radius: 5; anchors.verticalCenter: parent.verticalCenter
                                    color: map.stateColor(modelData.state) }
                        UiText { text: modelData.stateLabel; font.pixelSize: 12; color: Theme.text }
                    }
                    UiText {
                        width: parent.width
                        font.pixelSize: 11
                        color: Theme.textDim
                        visible: text.length > 0
                        text: [modelData.files > 0 ? modelData.files + (modelData.files === 1 ? " arquivo" : " arquivos") : "",
                               modelData.pendingFiles > 0 ? modelData.pendingFiles + " a confirmar" : "",
                               modelData.hasImage ? "imagem" : ""].filter(function (s) { return s.length > 0 }).join(" · ")
                    }
                }
            }
        }
    }
    }
}
