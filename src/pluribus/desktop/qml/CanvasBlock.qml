import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// One block on the canvas: title bar (drag to move, double-click to rename),
// a corner to resize, and the content of its kind. Positions are in canvas units;
// `space` is the scaled world item, so mouse moves are converted with mapToItem.
Rectangle {
    id: block
    required property string blockId
    required property string kind
    required property string title
    required property string noteText
    required property real bx
    required property real by
    required property real bw
    required property real bh
    required property int order
    required property bool shown         // false = a terminal kept alive for another workspace
    property Item space: null
    property real viewZoom: 1            // zoom of the canvas; the terminal is drawn at its final size
    property var demand: ({})
    property bool confirmRemove: false
    property string keepState: ""        // "Salvar no cérebro": "", "ready" or "kept"
    function refreshKeep() { keepState = canvas && kind !== "terminal" && kind !== "demanda" ? canvas.keepState(blockId, noteArea.text) : "" }
    onNoteTextChanged: Qt.callLater(refreshKeep)
    onTitleChanged: Qt.callLater(refreshKeep)
    Component.onCompleted: refreshKeep()
    Connections { target: canvas; function onKeptChanged() { block.refreshKeep() } }
    Connections { target: block.kind === "conversa" && canvas ? canvas.conversation(block.blockId) : null; function onChanged() { block.refreshKeep() } }

    objectName: "block_" + blockId
    x: bx; y: by; width: bw; height: bh
    visible: shown
    radius: 14
    color: Theme.surface
    border.color: activeFocus ? Theme.link : Theme.border
    border.width: activeFocus ? 2 : 1
    activeFocusOnTab: true
    Accessible.role: Accessible.Grouping
    Accessible.name: (kind === "nota" ? "Nota " : kind === "demanda" ? "Mapa da demanda "
                      : kind === "conversa" ? "Conversa " : kind === "resultado" ? "Resultado " : kind === "time" ? "Time " : "Terminal ") + title
    FocusRing { ringRadius: 14 }

    function rebind() {
        x = Qt.binding(function () { return bx })
        y = Qt.binding(function () { return by })
        width = Qt.binding(function () { return bw })
        height = Qt.binding(function () { return bh })
    }
    // Keyboard: arrows move the block (Shift = farther).
    Keys.onPressed: function (event) {
        var step = (event.modifiers & Qt.ShiftModifier) ? 50 : 10
        var dx = event.key === Qt.Key_Left ? -step : event.key === Qt.Key_Right ? step : 0
        var dy = event.key === Qt.Key_Up ? -step : event.key === Qt.Key_Down ? step : 0
        if (dx !== 0 || dy !== 0) {
            canvas.moveBlock(blockId, bx + dx, by + dy)
            event.accepted = true
        }
    }

    // ---------- title bar ----------
    Rectangle {
        id: bar
        anchors { top: parent.top; left: parent.left; right: parent.right }
        height: 38
        radius: 14
        color: Theme.surfaceHi
        Rectangle { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } height: 14; color: parent.color }

        MouseArea {
            id: dragArea
            anchors.fill: parent
            cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
            property point start
            property real startX
            property real startY
            onPressed: function (mouse) {
                block.forceActiveFocus()
                canvas.bringToFront(block.blockId)
                start = mapToItem(block.space, mouse.x, mouse.y)
                startX = block.x; startY = block.y
            }
            onPositionChanged: function (mouse) {
                var p = mapToItem(block.space, mouse.x, mouse.y)
                block.x = startX + p.x - start.x
                block.y = startY + p.y - start.y
            }
            onReleased: {
                var nx = block.x, ny = block.y
                block.rebind()
                if (nx !== block.bx || ny !== block.by) canvas.moveBlock(block.blockId, nx, ny)
            }
            onDoubleClicked: { titleEdit.text = block.title; titleEdit.visible = true; titleEdit.forceActiveFocus() }
        }

        UiText {
            anchors { left: parent.left; leftMargin: 14; right: tools.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
            text: block.title
            font.bold: true
            visible: !titleEdit.visible
        }
        TextInput {
            id: titleEdit
            visible: false
            objectName: "titleEdit"
            anchors { left: parent.left; leftMargin: 14; right: tools.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
            color: Theme.text
            font.family: Theme.font
            font.pixelSize: 14
            font.bold: true
            maximumLength: 80
            selectByMouse: true
            onAccepted: { visible = false; if (text.trim().length > 0 && text !== block.title) canvas.renameBlock(block.blockId, text) }
            onActiveFocusChanged: if (!activeFocus) visible = false
            Keys.onEscapePressed: visible = false
        }

        Row {
            id: tools
            anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
            spacing: 6
            PButton {
                visible: block.kind === "demanda" && !block.confirmRemove
                implicitHeight: 28
                label: "Abrir em Demandas"
                onClicked: canvas.openDemands()
            }
            PButton {
                objectName: "runSiteButton"
                visible: block.kind === "terminal" && canvas && canvas.hasTools && block.width >= 420 && !block.confirmRemove
                implicitHeight: 28
                label: "▶ Ver rodando"
                onClicked: canvas.runSite()
            }
            PButton {
                objectName: "giveImageButton"
                visible: block.kind === "terminal" && canvas && canvas.hasTools && block.width >= 420 && !block.confirmRemove
                implicitHeight: 28
                label: "Entregar imagem"
                onClicked: canvas.giveImage()
            }
            PButton {
                objectName: "copyResultButton"
                visible: block.kind === "resultado" && !block.confirmRemove
                implicitHeight: 28
                label: "Copiar"
                onClicked: { canvas.copyResult(block.blockId); label = "Copiado"; copied.restart() }
                Timer { id: copied; interval: 1500; onTriggered: parent.label = "Copiar" }
            }
            PButton {
                objectName: "keepBlockButton"
                visible: block.keepState !== "" && !block.confirmRemove
                enabled: block.keepState === "ready"
                implicitHeight: 28
                label: block.keepState === "kept" ? "No cérebro" : block.width < 340 ? "Salvar"
                       : block.kind === "conversa" ? "Salvar conversa no cérebro" : "Salvar no cérebro"
                Accessible.name: "Salvar no cérebro: " + block.title
                onClicked: canvas.keepBlock(block.blockId, noteArea.text)
            }
            PButton {
                visible: !block.confirmRemove
                objectName: "removeButton"
                implicitHeight: 28
                implicitWidth: 32
                label: "✕"
                Accessible.name: "Remover bloco " + block.title
                onClicked: block.confirmRemove = true
            }
            UiText { visible: block.confirmRemove; text: "Remover?"; anchors.verticalCenter: parent.verticalCenter }
            PButton {
                visible: block.confirmRemove
                objectName: "confirmRemoveButton"
                implicitHeight: 28
                label: "Remover"
                onClicked: canvas.removeBlock(block.blockId)
            }
            PButton {
                visible: block.confirmRemove
                implicitHeight: 28
                label: "Cancelar"
                onClicked: block.confirmRemove = false
            }
        }
    }

    // ---------- content ----------
    Item {
        id: body
        anchors { top: bar.bottom; left: parent.left; right: parent.right; bottom: parent.bottom; margins: 10 }
        clip: true

        ScrollView {
            anchors.fill: parent
            visible: block.kind === "nota"
            TextArea {
                id: noteArea
                objectName: "noteArea"
                text: block.noteText
                wrapMode: TextEdit.Wrap
                color: Theme.text
                font.family: Theme.font
                font.pixelSize: 14
                placeholderText: "Escreva aqui. Fica salvo neste PC."
                placeholderTextColor: Theme.textDim
                background: null
                selectByMouse: true
                Accessible.name: "Texto da nota " + block.title
                onTextChanged: { block.refreshKeep(); if (text !== block.noteText) saveTimer.restart() }
                onActiveFocusChanged: if (!activeFocus && saveTimer.running) { saveTimer.stop(); save() }
                function save() { if (text.length <= 20000) canvas.setNoteText(block.blockId, text) }
                Timer { id: saveTimer; interval: 500; onTriggered: noteArea.save() }
            }
        }

        Loader {
            anchors.fill: parent
            active: block.kind === "conversa"
            sourceComponent: ConversationView { session: canvas ? canvas.conversation(block.blockId) : null }
        }
        Loader {
            anchors.fill: parent
            active: block.kind === "resultado"
            sourceComponent: TextBox {
                objectName: "resultText"
                readOnly: true
                text: block.noteText
                area.textFormat: TextEdit.PlainText
                accessibleName: block.title
            }
        }

        Loader {
            anchors.fill: parent
            active: block.kind === "time"
            sourceComponent: ColumnLayout {
                readonly property var team: canvas ? canvas.team : ({})
                spacing: 8
                Row {
                    visible: team.demanda > 0 && team.terminais > 0
                    spacing: 6
                    Chip { objectName: "talkDemand"; label: "Demanda"; chosen: team.tab === "demanda"; onClicked: canvas.showTalk("demanda") }
                    Chip { objectName: "talkTerminals"; label: "Terminais"; chosen: team.tab === "terminais"; onClicked: canvas.showTalk("terminais") }
                }
                TeamChat {
                    objectName: "teamChat"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    messages: team.messages || []
                    live: canvas ? canvas.teamLive : []
                    emptyText: "Aqui você vê as IAs conversando.\nComece uma demanda, ou peça a uma IA num terminal: \"pergunte ao Codex e ao Agy\"."
                }
                Row {
                    visible: !!(team.ask && team.ask.text)
                    Layout.alignment: Qt.AlignRight
                    spacing: 8
                    PButton { objectName: "refuseDemandButton"; label: "Agora não"; onClicked: canvas.answerDemand(false) }
                    PButton { objectName: "acceptDemandButton"; primary: true; label: "Começar a demanda"; onClicked: canvas.answerDemand(true) }
                }
            }
        }

        DemandMap {
            anchors.fill: parent
            visible: block.kind === "demanda" && hasDemand
            readonly property bool hasDemand: !!(block.demand && block.demand.nodes && block.demand.nodes.length > 0)
            graph: block.demand
        }
        Column {
            anchors.centerIn: parent
            spacing: 10
            visible: block.kind === "demanda" && !(block.demand && block.demand.nodes && block.demand.nodes.length > 0)
            UiText { anchors.horizontalCenter: parent.horizontalCenter; text: "Nenhuma demanda em andamento."; color: Theme.textMuted }
            UiText { anchors.horizontalCenter: parent.horizontalCenter; text: "Comece uma em Demandas e o mapa aparece aqui."; color: Theme.textDim; font.pixelSize: 12 }
        }

        // ---------- terminal: a plain PowerShell; the user types everything ----------
        Item {
            id: terminalBody
            anchors.fill: parent
            visible: block.kind === "terminal"
            readonly property QtObject session: block.kind === "terminal" && canvas ? canvas.terminal(block.blockId) : null
            readonly property string tstate: session ? session.state : ""
            property bool everStarted: false   // keeps the page (and what it printed) after the shell ends
            function noteStart() { if (tstate === "rodando" || tstate === "esperando") everStarted = true }
            onTstateChanged: noteStart()
            Component.onCompleted: noteStart()

            Row {
                id: terminalStatus
                anchors { top: parent.top; left: parent.left; right: parent.right }
                height: 28
                spacing: 8
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 10; height: 10; radius: 5
                    color: terminalBody.tstate === "esperando" ? Theme.warning
                         : terminalBody.tstate === "rodando" ? Theme.ok
                         : terminalBody.tstate === "falhou" ? Theme.error : Theme.neutral
                }
                UiText {
                    objectName: "terminalState"
                    anchors.verticalCenter: parent.verticalCenter
                    text: terminalBody.session ? terminalBody.session.stateLabel : ""
                    font.bold: terminalBody.tstate === "esperando"
                    font.pixelSize: 13
                }
                PButton {
                    objectName: "startTerminalButton"
                    visible: canvas && canvas.terminalsAvailable && terminalBody.session && !terminalBody.session.running
                    implicitHeight: 26
                    label: terminalBody.tstate === "encerrado" ? "Abrir de novo" : "Abrir terminal"
                    onClicked: terminalBody.session.start()
                }
            }
            UiText {
                id: terminalHint
                objectName: "terminalHint"
                anchors { top: terminalStatus.bottom; left: parent.left; right: parent.right }
                readonly property bool failed: terminalBody.tstate === "falhou" && !!terminalBody.session
                text: failed ? terminalBody.session.problem : (canvas ? canvas.terminalHint : "")
                color: failed ? Theme.error : Theme.textDim
                font.pixelSize: 12
                wrapMode: Text.Wrap
                maximumLineCount: 3
                elide: Text.ElideRight
            }

            Rectangle {
                id: pageArea
                anchors { top: terminalHint.bottom; topMargin: 6; left: parent.left; right: parent.right; bottom: parent.bottom }
                radius: 8
                color: "#120b1f"
                border.color: Theme.border
                clip: true

                Loader {
                    id: pageLoader
                    // Sharp text: a page drawn at 100% and then shrunk by the canvas gets blurry. So the
                    // page is as large as it looks on screen, the canvas zoom is undone here (scale) and
                    // given to the page instead (zoomFactor), and its corner sits on a whole screen pixel.
                    readonly property real zoom: block.viewZoom
                    readonly property real dpr: Screen.devicePixelRatio
                    function snapped(world, inside) {   // distance to the next whole pixel, in canvas units
                        var at = world + inside * zoom
                        return (Math.round(at * dpr) / dpr - at) / zoom
                    }
                    readonly property real insideX: block.x + body.x + pageArea.x + 1
                    readonly property real insideY: block.y + body.y + pageArea.y + 1
                    x: 1 + (block.space ? snapped(block.space.x, insideX) : 0)
                    y: 1 + (block.space ? snapped(block.space.y, insideY) : 0)
                    width: Math.floor((pageArea.width - 2) * zoom * dpr) / dpr
                    height: Math.floor((pageArea.height - 2) * zoom * dpr) / dpr
                    transformOrigin: Item.TopLeft
                    scale: 1 / zoom
                    // The web page exists only for a terminal that was started in this run.
                    active: !!(canvas && canvas.terminalsAvailable && block.kind === "terminal" && terminalBody.everStarted)
                    source: "TerminalView.qml"
                    onLoaded: { item.viewZoom = Qt.binding(function () { return pageLoader.zoom }); item.session = terminalBody.session }
                }
                Column {
                    anchors.centerIn: parent
                    width: parent.width - 40
                    spacing: 8
                    visible: !pageLoader.active
                    UiText {
                        objectName: "terminalMessage"
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        color: Theme.textMuted
                        text: !canvas || !canvas.terminalsAvailable
                              ? "O terminal precisa do componente web do Pluribus, que não carregou nesta janela."
                              : terminalBody.tstate === "falhou" ? terminalBody.session.problem
                              : "Terminal fechado. Abra para começar um PowerShell nesta pasta:"
                    }
                    UiText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        visible: canvas && canvas.terminalsAvailable && terminalBody.tstate === "nao_iniciado"
                        text: canvas ? canvas.terminalFolder(block.blockId) : ""
                        color: Theme.textDim
                        font.pixelSize: 12
                        elide: Text.ElideMiddle
                    }
                }
            }
        }
    }

    // ---------- resize corner ----------
    Rectangle {
        objectName: "resizeHandle"
        width: 18; height: 18
        anchors { right: parent.right; bottom: parent.bottom }
        color: "transparent"
        Canvas {
            anchors.fill: parent
            onPaint: {
                var c = getContext("2d"); c.strokeStyle = "#6d3fd0"; c.lineWidth = 2
                c.beginPath(); c.moveTo(16, 6); c.lineTo(6, 16); c.moveTo(16, 11); c.lineTo(11, 16); c.stroke()
            }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.SizeFDiagCursor
            property point start
            property real startW
            property real startH
            onPressed: function (mouse) {
                canvas.bringToFront(block.blockId)
                start = mapToItem(block.space, mouse.x, mouse.y); startW = block.width; startH = block.height
            }
            onPositionChanged: function (mouse) {
                var p = mapToItem(block.space, mouse.x, mouse.y)
                block.width = Math.max(200, startW + p.x - start.x)
                block.height = Math.max(120, startH + p.y - start.y)
            }
            onReleased: {
                var nw = block.width, nh = block.height
                block.rebind()
                canvas.resizeBlock(block.blockId, nw, nh)
            }
        }
    }
}
