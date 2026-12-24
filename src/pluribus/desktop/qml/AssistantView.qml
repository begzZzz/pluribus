import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// The assistant: the living core, the conversation and one bar to type or talk.
// Layout inspired by the HUD of Open Ultron (Apache-2.0), rebuilt for Pluribus.
Item {
    id: view
    property QtObject bot: null
    property bool animate: true
    property bool firstRun: false
    signal chooseMemory()
    signal newBrain()
    signal useFound()
    property string foundBrain: ""
    readonly property var messages: bot ? bot.messages : []
    readonly property bool talkingNow: messages.length > 0
    readonly property string phase: bot ? bot.phase : "idle"
    property bool showHistory: false

    function submit() { if (view.bot && view.bot.send(input.text)) input.text = "" }

    ColumnLayout {
        anchors.fill: parent
        spacing: 10

        // ----- who answers, and past conversations -----
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                model: view.bot ? view.bot.ias : []
                delegate: Chip {
                    required property var modelData
                    objectName: "ia-" + modelData.id
                    label: modelData.name
                    chosen: modelData.chosen
                    enabled: modelData.state !== "missing"
                    hint: modelData.detail
                    dot: modelData.id === "auto" ? "" : modelData.state === "verified" ? "ok" : modelData.state === "failed" ? "error"
                         : modelData.state === "missing" ? "neutral" : "info"
                    onClicked: view.bot.chooseIa(modelData.id)
                }
            }
            Item { Layout.fillWidth: true }
            IconButton { objectName: "newChatButton"; icon: "add"; size: 32; label: "Nova conversa"; visible: view.talkingNow; onClicked: { view.showHistory = false; view.bot.newChat() } }
            IconButton { objectName: "historyButton"; icon: "history"; size: 32; label: "Conversas anteriores"; onClicked: { view.showHistory = !view.showHistory; if (view.showHistory) view.bot.refreshHistory() } }
        }

        // ----- the core: large while there is nothing to read -----
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: !view.talkingNow && !view.showHistory
            Layout.preferredHeight: view.talkingNow || view.showHistory ? Math.min(190, view.height * 0.24) : 300
            Avatar {
                id: avatarItem
                objectName: "avatar"
                anchors.centerIn: parent
                width: Math.min(parent.width, parent.height * (view.talkingNow || view.showHistory ? 1.0 : 0.94), 460)
                height: width
                animate: view.animate
                phase: view.phase
                level: view.bot ? view.bot.level : 0
                Accessible.role: Accessible.Graphic
                Accessible.name: "Assistente: " + status.text
            }
            MouseArea {
                anchors.fill: avatarItem
                enabled: view.bot && view.bot.voiceAvailable && !view.firstRun
                cursorShape: Qt.PointingHandCursor
                onClicked: view.bot.toggleVoice()
            }
            Panel {   // first use: no memory chosen yet
                visible: view.firstRun
                glow: true
                width: Math.min(500, parent.width * 0.92); height: firstBox.implicitHeight + padding * 2
                anchors.centerIn: parent
                ColumnLayout {
                    id: firstBox
                    anchors { left: parent.left; right: parent.right; top: parent.top }
                    spacing: 10
                    UiText { objectName: "firstTitle"; Layout.fillWidth: true; font.pixelSize: 18; font.bold: true
                             text: view.foundBrain ? "Este é o seu cérebro?" : "Você já tem a pasta do cérebro?" }
                    UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textMuted; font.pixelSize: 13
                             text: view.foundBrain ? "Encontrei a pasta " + view.foundBrain + " em Documentos."
                                   : "É uma pasta sua, com textos sobre você e os seus projetos, que todas as IAs consultam. Se não tem, eu crio em Documentos, já organizada. Não precisa de conta." }
                    RowLayout {
                        spacing: 8
                        PButton { objectName: "useFoundButton"; visible: view.foundBrain !== ""; primary: true; label: "Sim, usar esta"; onClicked: view.useFound() }
                        PButton { objectName: "newBrainButton"; primary: view.foundBrain === ""; label: "Criar pasta Cérebro"; onClicked: view.newBrain() }
                        PButton { objectName: "chooseMemoryButton"; label: view.foundBrain ? "Escolher outra" : "Já tenho uma pasta"; onClicked: view.chooseMemory() }
                    }
                }
            }
        }

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 8
            Rectangle {
                width: 9; height: 9; radius: 5
                color: view.phase === "idle" ? Theme.neutral : view.phase === "listening" || view.phase === "hearing" ? Theme.blue
                       : view.phase === "speaking" ? Theme.magenta : Theme.violet
            }
            UiText { id: status; objectName: "assistantStatus"; text: view.bot ? view.bot.status : ""; color: Theme.textMuted; font.pixelSize: 14 }
        }

        // ----- nothing said yet: real things to try -----
        Column {
            visible: !view.talkingNow && !view.showHistory
            Layout.fillWidth: true
            spacing: 14
            UiText { anchors.horizontalCenter: parent.horizontalCenter; text: "O que vamos fazer?"; font.pixelSize: 28; font.weight: Font.DemiBold }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 8
                Repeater {
                    model: ["O que você sabe fazer?", "Crie um site para …", "Gere uma imagem de …", "Crie uma demanda para …", "Ver a Inbox"]
                    delegate: Chip {
                        required property string modelData
                        required property int index
                        objectName: "suggestion"
                        visible: index < (view.width > 780 ? 5 : view.width > 480 ? 3 : 2)
                        label: modelData
                        onClicked: {        // "…": the user finishes the sentence
                            if (modelData.endsWith("…")) { input.text = modelData.slice(0, -1); input.cursorPosition = input.text.length; input.forceActiveFocus() }
                            else view.bot.send(modelData)
                        }
                    }
                }
            }
            Item { width: 1; height: 4 }
        }

        // ----- past conversations -----
        ListView {
            objectName: "chatHistory"
            visible: view.showHistory
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 8
            model: view.showHistory && view.bot ? view.bot.history : []
            header: UiText { text: parent && ListView.view.count === 0 ? "Nenhuma conversa guardada ainda." : "Conversas anteriores"; font.bold: true; bottomPadding: 10 }
            ScrollBar.vertical: ScrollBar {}
            delegate: RowLayout {
                required property var modelData
                width: ListView.view.width - 12
                PButton { objectName: "openChat"; Layout.fillWidth: true; label: modelData.title; onClicked: { view.showHistory = false; view.bot.openChat(modelData.id) } }
                UiText { text: modelData.date; color: Theme.textDim; font.pixelSize: 12 }
                IconButton { icon: "remove"; size: 32; label: "Tirar do histórico"; onClicked: view.bot.removeChat(modelData.id) }
            }
        }

        // ----- the conversation -----
        ListView {
            id: list
            objectName: "assistantMessages"
            visible: view.talkingNow && !view.showHistory
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 10
            boundsBehavior: Flickable.StopAtBounds
            model: view.messages
            onCountChanged: toEnd.restart()
            onContentHeightChanged: if (toEnd.running) toEnd.restart()
            onHeightChanged: toEnd.restart()
            footer: Item {      // the answer while it is written
                width: list.width - 14
                height: live.text === "" ? 0 : live.implicitHeight + 32
                opacity: live.text === "" ? 0 : 1
                onHeightChanged: toEnd.restart()
                Rectangle {
                    anchors { fill: parent; topMargin: 10 }
                    radius: 14
                    color: Qt.rgba(0.11, 0.08, 0.19, 0.92)
                    border.color: Theme.borderHi
                    UiText { id: live; objectName: "partialAnswer"; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 11; leftMargin: 14; rightMargin: 14 }
                             text: view.bot ? view.bot.partial : ""; textFormat: Text.PlainText; wrapMode: Text.Wrap; elide: Text.ElideNone; font.pixelSize: 15 }
                }
            }
            Timer { id: toEnd; interval: 60; onTriggered: list.positionViewAtEnd() }
            ScrollBar.vertical: ScrollBar {}
            delegate: Item {
                id: entry
                required property var modelData
                readonly property bool mine: modelData.role === "user"
                readonly property bool own: modelData.role === "system"
                width: list.width - 14
                height: bubble.height
                Rectangle {
                    id: bubble
                    anchors.right: entry.mine ? parent.right : undefined
                    width: entry.mine ? Math.min(parent.width * 0.78, Math.max(80, measure.advanceWidth + 32)) : parent.width
                    height: column.implicitHeight + 22
                    radius: 14
                    color: entry.mine ? Qt.rgba(0.43, 0.16, 0.85, 0.45) : entry.own ? "transparent" : Qt.rgba(0.11, 0.08, 0.19, 0.92)
                    border.color: entry.mine ? Theme.borderHi : entry.own ? "transparent" : Theme.border
                    TextMetrics { id: measure; text: entry.modelData.text.split("\n")[0]; font.family: Theme.font; font.pixelSize: 15 }
                    ColumnLayout {
                        id: column
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 11; leftMargin: 14; rightMargin: 14 }
                        spacing: 6
                        UiText { visible: !entry.mine; text: entry.modelData.author; color: Theme.link; font.pixelSize: 12; font.bold: true }
                        TextEdit {
                            objectName: "messageText"
                            Layout.fillWidth: true
                            text: entry.modelData.text
                            textFormat: TextEdit.PlainText
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.Wrap
                            color: entry.own ? Theme.textMuted : Theme.text
                            selectionColor: "#6d28d9"
                            font.family: Theme.font
                            font.pixelSize: 15
                        }
                        Image {
                            objectName: "assistantImage"
                            visible: entry.modelData.image !== ""
                            source: entry.modelData.image
                            sourceSize.width: 1040
                            fillMode: Image.PreserveAspectFit
                            horizontalAlignment: Image.AlignLeft
                            Layout.preferredWidth: Math.min(column.width, 520)
                            Layout.preferredHeight: implicitWidth > 0 ? Math.min(Layout.preferredWidth * implicitHeight / implicitWidth, 420) : 0
                            Accessible.role: Accessible.Graphic
                            Accessible.name: "Imagem gerada"
                        }
                        UiText { visible: entry.modelData.imageLost; text: "A imagem não está mais neste PC."; color: Theme.textDim; font.pixelSize: 12 }
                        UiText {
                            visible: !entry.mine && entry.modelData.files.length > 0
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: "Consultou no cérebro: " + entry.modelData.files.join(", ")
                            color: Theme.textDim
                            font.pixelSize: 12
                        }
                        RowLayout {
                            visible: entry.modelData.waiting.length > 0
                            Layout.fillWidth: true
                            UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.warning; font.pixelSize: 12
                                     text: "Também ajudariam, mas pedem a sua confirmação: " + entry.modelData.waiting.join(", ") }
                            PButton { objectName: "allowFiles"; implicitHeight: 32; label: "Liberar e perguntar de novo"; onClicked: view.bot.allowFiles(entry.modelData.index) }
                        }
                        UiText {        // what exactly will be asked, before the user accepts
                            objectName: "proposalText"
                            visible: entry.modelData.proposal !== "" && !entry.own
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            maximumLineCount: 6
                            textFormat: Text.PlainText
                            text: "Pedido: " + entry.modelData.proposalText
                            color: Theme.textMuted
                            font.pixelSize: 13
                        }
                        RowLayout {
                            readonly property bool answer: entry.modelData.role === "assistant"
                            readonly property bool picture: entry.modelData.image !== "" || entry.modelData.imageLost
                            id: actions
                            visible: answer || entry.modelData.proposal !== "" || entry.modelData.optimize
                            spacing: 8
                            PButton { objectName: "keepAnswer"; visible: actions.answer && !actions.picture; implicitHeight: 32; enabled: !entry.modelData.kept
                                      label: entry.modelData.kept ? "No cérebro" : "Salvar no cérebro"; onClicked: view.bot.keep(entry.modelData.index) }
                            PButton { visible: actions.answer && !actions.picture; implicitHeight: 32; label: "Copiar"; onClicked: view.bot.copy(entry.modelData.index) }
                            PButton { objectName: "copyAnswerImage"; visible: entry.modelData.image !== ""; implicitHeight: 32; label: "Copiar imagem"; onClicked: view.bot.copyImage(entry.modelData.index) }
                            PButton { objectName: "saveAnswerImage"; visible: entry.modelData.image !== ""; implicitHeight: 32; label: "Salvar imagem"; onClicked: view.bot.saveImage(entry.modelData.index) }
                            PButton { objectName: "acceptProposal"; visible: entry.modelData.proposal !== ""; implicitHeight: 32; primary: true
                                      label: entry.modelData.proposal; onClicked: view.bot.acceptProposal(entry.modelData.index) }
                            PButton { objectName: "optimizeAnswer"; visible: entry.modelData.optimize; implicitHeight: 32
                                      label: "Como otimizar?"; onClicked: view.bot.optimize(entry.modelData.index) }
                        }
                    }
                }
            }
        }

        // ----- warnings, and the one-time question about the voice -----
        Rectangle {
            visible: message.text !== ""
            Layout.fillWidth: true
            implicitHeight: message.implicitHeight + 18
            radius: 12
            readonly property bool warn: view.bot && view.bot.warning !== ""
            color: warn ? Qt.rgba(0.98, 0.75, 0.14, 0.10) : Qt.rgba(0.22, 0.74, 0.97, 0.08)
            border.color: warn ? Theme.warning : Theme.blueSoft
            UiText { id: message; objectName: "assistantNotice"; anchors { fill: parent; margins: 9 } wrapMode: Text.WordWrap; elide: Text.ElideNone
                     text: view.bot ? (view.bot.warning || view.bot.notice) : "" }
        }
        Panel {
            visible: view.bot && view.bot.askingVoice
            Layout.fillWidth: true
            Layout.preferredHeight: 132
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; text: view.bot ? view.bot.voiceNote : "" }
                RowLayout {
                    PButton { objectName: "acceptVoice"; primary: true; label: "Ativar a voz"; onClicked: view.bot.acceptVoice() }
                    PButton { objectName: "declineVoice"; label: "Agora não"; onClicked: view.bot.declineVoice() }
                }
            }
        }
        Flow {
            visible: view.bot && view.bot.attachments.length > 0
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: view.bot ? view.bot.attachments : []
                delegate: Chip { required property string modelData; label: modelData + "  ✕"; hint: "Tirar o anexo"; onClicked: view.bot.detach(modelData) }
            }
        }

        // ----- the bar -----
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(150, Math.max(60, input.implicitHeight + 16))
            radius: 30
            color: Qt.rgba(0.08, 0.05, 0.14, 0.95)
            border.color: input.activeFocus ? Theme.link : Theme.borderHi
            border.width: input.activeFocus ? 2 : 1
            RowLayout {
                anchors { fill: parent; leftMargin: 10; rightMargin: 10 }
                spacing: 8
                IconButton { objectName: "attachButton"; icon: "attach"; label: "Anexar arquivo"; onClicked: view.bot.attach() }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.topMargin: 8
                    Layout.bottomMargin: 8
                    TextArea {
                        id: input
                        objectName: "assistantInput"
                        placeholderText: "Pergunte, peça ou dê um comando…"
                        placeholderTextColor: Theme.textDim
                        wrapMode: TextArea.Wrap
                        verticalAlignment: TextArea.AlignVCenter
                        color: Theme.text
                        selectionColor: "#6d28d9"
                        font.family: Theme.font
                        font.pixelSize: 16
                        background: null
                        activeFocusOnTab: true
                        selectByMouse: true
                        Accessible.name: "Mensagem para o assistente"
                        KeyNavigation.priority: KeyNavigation.BeforeItem
                        Keys.onTabPressed: (event) => { nextItemInFocusChain(true).forceActiveFocus(); event.accepted = true }
                        Keys.onBacktabPressed: (event) => { nextItemInFocusChain(false).forceActiveFocus(); event.accepted = true }
                        Keys.onPressed: (event) => {   // Enter sends, Shift+Enter breaks the line
                            if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && !(event.modifiers & Qt.ShiftModifier)) {
                                view.submit()
                                event.accepted = true
                            }
                        }
                    }
                }
                IconButton { objectName: "sendButton"; visible: view.phase !== "thinking"; icon: "send"; label: "Enviar"; enabled: input.text.trim().length > 0; onClicked: view.submit() }
                IconButton { objectName: "stopButton"; visible: view.phase === "thinking"; icon: "stop"; label: "Parar"; onClicked: view.bot.stop() }
                IconButton {
                    objectName: "voiceButton"
                    visible: view.bot && view.bot.voiceAvailable
                    readonly property bool on: ["listening", "hearing", "transcribing", "speaking"].indexOf(view.phase) >= 0
                    icon: on && view.phase !== "hearing" ? "stop" : "mic"
                    primary: true
                    size: 44
                    enabled: view.phase !== "preparing"
                    label: view.phase === "hearing" ? "Terminei de falar" : on ? "Parar" : "Falar (Ctrl+Espaço)"
                    onClicked: view.bot.toggleVoice()
                }
            }
        }
    }
}
