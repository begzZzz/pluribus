import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// Two or three IAs talking, with a stop for the user after the chosen number of messages.
Item {
    id: view
    property QtObject session: null
    readonly property string mode: session ? session.state : ""

    // The step chooser is used before starting and when letting them go on.
    component StepRow: RowLayout {
        spacing: 6
        PButton { objectName: "stepLess"; implicitHeight: 30; implicitWidth: 34; label: "−"; Accessible.name: "Menos mensagens"; onClicked: view.session.setStep(view.session.step - 1) }
        UiText { objectName: "stepValue"; text: view.session ? view.session.step : ""; font.bold: true; Layout.minimumWidth: 22; horizontalAlignment: Text.AlignHCenter }
        PButton { objectName: "stepMore"; implicitHeight: 30; implicitWidth: 34; label: "+"; Accessible.name: "Mais mensagens"; onClicked: view.session.setStep(view.session.step + 1) }
    }

    // ---------- new conversation ----------
    ColumnLayout {
        anchors.fill: parent
        visible: view.mode === "nova"
        spacing: 10
        UiText { text: "O que elas devem fazer?"; font.bold: true }
        TextBox {
            id: task
            objectName: "conversationTask"
            Layout.fillWidth: true
            Layout.fillHeight: true
            accessibleName: "Tarefa para as IAs"
            placeholder: "Ex.: escrevam um texto de 10 linhas sobre economia de água para um post. Uma escreve, a outra revisa."
            text: view.session ? view.session.draft : ""
            onTextChanged: if (view.session) view.session.setDraft(text)
        }
        Flow {   // wraps when the block is narrow
            objectName: "conversationOptions"
            Layout.fillWidth: true
            spacing: 10
            RowLayout {
                spacing: 8
                UiText { text: "Quem participa:" }
                Repeater {
                    model: view.session ? view.session.participants : []
                    PButton {
                        required property var modelData
                        objectName: "join_" + modelData.name
                        implicitHeight: 30
                        label: (modelData.chosen ? "✓ " : "+ ") + modelData.name
                        primary: modelData.chosen
                        Accessible.name: modelData.name + (modelData.chosen ? ", participa" : ", não participa")
                        onClicked: view.session.toggle(modelData.name)
                    }
                }
            }
            RowLayout {
                spacing: 8
                UiText { text: "Quem começa:" }
                Repeater {
                    model: view.session ? view.session.participants : []
                    PButton {
                        required property var modelData
                        objectName: "first_" + modelData.name
                        visible: modelData.chosen
                        implicitHeight: 30
                        label: modelData.name
                        primary: modelData.first
                        Accessible.name: "Começar por " + modelData.name
                        onClicked: view.session.setFirst(modelData.name)
                    }
                }
            }
            RowLayout {
                spacing: 8
                UiText { text: "Parar para eu avaliar após" }
                StepRow {}
                UiText { text: "mensagens" }
            }
        }
        UiText {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: Theme.textDim
            font.pixelSize: 12
            text: "O texto vai para as IAs que participam e cada mensagem gasta o limite do seu plano. Elas só trocam texto: não abrem arquivos nem mexem no PC."
                  + (view.session && view.session.note.length > 0 ? " " + view.session.note : "")
        }
        PButton {
            objectName: "beginConversation"
            Layout.alignment: Qt.AlignRight
            primary: true
            label: view.session && view.session.warning.length > 0 ? "Enviar assim mesmo" : "Começar"
            onClicked: view.session.begin(task.text)
        }
    }

    // ---------- the conversation ----------
    ColumnLayout {
        anchors.fill: parent
        visible: view.mode !== "nova" && view.mode !== ""
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Rectangle {
                width: 10; height: 10; radius: 5
                color: view.mode === "conversando" ? Theme.ok : view.mode === "avaliar" ? Theme.warning : Theme.neutral
            }
            UiText {
                objectName: "conversationStatus"
                Layout.fillWidth: true
                text: view.session ? view.session.status : ""
                font.bold: view.mode === "avaliar"
                wrapMode: Text.Wrap
            }
            PButton { objectName: "stopConversation"; visible: view.mode === "conversando"; implicitHeight: 30; label: "Parar"; onClicked: view.session.stop() }
        }
        ListView {
            id: list
            objectName: "conversationMessages"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 8
            boundsBehavior: Flickable.StopAtBounds
            model: view.session ? view.session.messages : []
            // Heights settle over a few frames, so the end is asked for again when they change.
            onCountChanged: toEnd.restart()
            onContentHeightChanged: if (toEnd.running) toEnd.restart()
            onHeightChanged: toEnd.restart()
            Timer { id: toEnd; interval: 60; onTriggered: list.positionViewAtEnd() }
            ScrollBar.vertical: ScrollBar {}
            delegate: Rectangle {
                id: bubble
                required property var modelData
                width: list.width - 12
                implicitHeight: words.implicitHeight + who.implicitHeight + 26
                radius: 10
                color: modelData.user ? Qt.rgba(0.55, 0.36, 0.96, 0.14) : Theme.surfaceHi
                UiText { id: who; x: 12; y: 9; text: bubble.modelData.speaker; font.bold: true; font.pixelSize: 12; color: Theme.textMuted }
                TextEdit {
                    id: words
                    anchors { left: parent.left; right: parent.right; top: who.bottom; leftMargin: 12; rightMargin: 12; topMargin: 4 }
                    text: bubble.modelData.text
                    textFormat: TextEdit.PlainText
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    color: Theme.text
                    selectionColor: "#6d28d9"
                    font.family: Theme.font
                    font.pixelSize: 14
                }
            }
        }
        TextBox {
            id: guidance
            objectName: "conversationGuidance"
            visible: view.mode !== "conversando" && view.session && view.session.canContinue
            Layout.fillWidth: true
            Layout.preferredHeight: 64
            accessibleName: "Orientação para as IAs"
            placeholder: view.mode === "avaliar" ? "Orientação para elas (opcional)" : "Pedir uma mudança no resultado"
        }
        RowLayout {
            visible: view.mode !== "conversando"
            Layout.fillWidth: true
            spacing: 8
            UiText { visible: guidance.visible; text: "Mais" }
            StepRow { visible: guidance.visible }
            PButton {
                objectName: "resumeConversation"
                visible: guidance.visible
                label: view.session && view.session.warning.length > 0 ? "Enviar assim mesmo" : "Continuar"
                onClicked: if (view.session.resume(guidance.text)) guidance.text = ""
            }
            Item { Layout.fillWidth: true }
            PButton { objectName: "restartConversation"; label: "Nova conversa"; onClicked: { guidance.text = ""; view.session.restart() } }
            PButton { objectName: "acceptConversation"; visible: view.session && view.session.canAccept; primary: true; label: "Aceitar e encerrar"; onClicked: view.session.accept() }
        }
    }

    UiText {
        id: notice
        objectName: "conversationProblem"
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; bottomMargin: 52 }
        rightPadding: 12; leftPadding: 12; topPadding: 8; bottomPadding: 8
        visible: text.length > 0
        text: view.session ? (view.session.problem || view.session.warning) : ""
        color: view.session && view.session.problem.length > 0 ? Theme.error : Theme.warning
        wrapMode: Text.Wrap
        Rectangle { anchors.fill: parent; z: -1; radius: 10; color: Theme.bgDeep; border.color: notice.color }
    }
}
