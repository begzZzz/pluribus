import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// Over the home: the summary of the day, and what each IA adds to its context. One thing at a time.
Item {
    id: root
    property QtObject day: null
    readonly property var s: day ? day.state : ({})
    readonly property string stage: s.stage || "idle"
    readonly property bool busy: stage === "writing" || stage === "asking"
    visible: s.open === true

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.01, 0.05, 0.78)
        MouseArea { anchors.fill: parent; hoverEnabled: true; onWheel: (wheel) => wheel.accepted = true }
    }
    Panel {
        glow: true
        anchors.centerIn: parent
        width: Math.min(860, parent.width - 80)
        height: root.stage === "review" || root.stage === "additions" ? Math.min(760, parent.height - 60) : box.implicitHeight + padding * 2
        ColumnLayout {
            id: box
            anchors { left: parent.left; right: parent.right; top: parent.top }
            height: root.stage === "review" || root.stage === "additions" ? parent.height : implicitHeight
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                UiText {
                    objectName: "dayTitle"
                    Layout.fillWidth: true
                    font.pixelSize: 22
                    font.bold: true
                    text: ["asking", "additions", "taught"].indexOf(root.stage) >= 0 ? "Atualizar as IAs" : "Resumo do dia"
                }
                IconButton { objectName: "dayHide"; icon: "close"; size: 32; label: root.busy ? "Fechar e continuar em segundo plano" : "Fechar"; onClicked: root.day.hide() }
            }
            UiText {
                objectName: "dayNote"
                visible: text !== ""
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                color: Theme.textMuted
                text: root.s.note || ""
            }

            // ----- the summary, to read and change -----
            TextBox {
                id: digest
                objectName: "dayText"
                visible: root.stage === "review"
                Layout.fillWidth: true
                Layout.fillHeight: true
                accessibleName: "Resumo do dia"
                area.onTextChanged: if (root.stage === "review" && area.activeFocus) root.day.setText(area.text)
                Connections {
                    target: root.day
                    function onChanged() { if (digest.text !== root.s.text && !digest.area.activeFocus) digest.text = root.s.text }
                }
                Component.onCompleted: text = root.s.text || ""
            }

            // ----- what each IA wants to add -----
            ListView {
                objectName: "dayIas"
                visible: root.stage === "additions"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 12
                boundsBehavior: Flickable.StopAtBounds
                model: root.stage === "additions" ? (root.s.ias || []).length : 0
                ScrollBar.vertical: ScrollBar {}
                delegate: ColumnLayout {
                    id: row
                    required property int index
                    readonly property var ia: (root.s.ias || [])[index] || ({})
                    width: ListView.view.width - 14
                    spacing: 6
                    RowLayout {
                        Layout.fillWidth: true
                        CheckBox {
                            id: pick
                            objectName: "use-" + (row.ia.id || "")
                            enabled: (row.ia.text || "") !== ""
                            checked: row.ia.use === true
                            onToggled: root.day.use(row.ia.id, checked)
                            contentItem: UiText { text: row.ia.name || ""; font.bold: true; font.pixelSize: 15; leftPadding: 28; verticalAlignment: Text.AlignVCenter }
                            indicator: Rectangle {
                                y: (pick.height - height) / 2
                                width: 20; height: 20; radius: 5
                                color: pick.checked ? "#7c3aed" : "transparent"
                                border.color: Theme.borderHi
                                opacity: pick.enabled ? 1 : 0.4
                                UiText { anchors.centerIn: parent; visible: pick.checked; text: "✓"; font.bold: true }
                            }
                        }
                        Item { Layout.fillWidth: true }
                        PButton { objectName: "copy-" + (row.ia.id || ""); visible: (row.ia.text || "") !== ""; implicitHeight: 32; label: "Copiar para o app"; onClicked: root.day.copyFor(row.ia.id) }
                    }
                    UiText { visible: text !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textMuted; font.pixelSize: 12; text: row.ia.note || "" }
                    Rectangle {
                        visible: (row.ia.text || "") !== ""
                        Layout.fillWidth: true
                        implicitHeight: lines.implicitHeight
                        radius: 12
                        color: Qt.rgba(0.04, 0.03, 0.08, 0.75)
                        border.color: lines.activeFocus ? Theme.link : Theme.border
                        TextArea {
                            id: lines
                            objectName: "lines-" + (row.ia.id || "")
                            anchors { left: parent.left; right: parent.right }
                            wrapMode: TextArea.Wrap
                            padding: 12
                            color: Theme.text
                            selectionColor: "#6d28d9"
                            font.family: Theme.font
                            font.pixelSize: 14
                            background: null
                            selectByMouse: true
                            Accessible.name: "O que " + (row.ia.name || "") + " acrescenta"
                            Component.onCompleted: text = row.ia.text || ""
                            onTextChanged: if (activeFocus) root.day.setLines(row.ia.id, text)
                        }
                    }
                }
            }

            UiText { objectName: "dayWarning"; visible: text !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.warning; textFormat: Text.PlainText; text: root.s.warning || "" }
            UiText { objectName: "dayError"; visible: text !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.warning; textFormat: Text.PlainText; text: root.s.error || "" }

            // ----- what to do -----
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                PButton { objectName: "daySave"; visible: root.stage === "review"; primary: true; label: "Guardar no cérebro"; onClicked: root.day.saveDigest() }
                PButton { objectName: "dayTeachNow"; visible: root.stage === "saved"; primary: true; label: "Atualizar as IAs agora"; onClicked: root.day.teach() }
                PButton { objectName: "dayGoOn"; visible: (root.s.goOn || "") !== ""; label: root.s.goOn || ""; onClicked: root.day.goOn() }
                PButton { objectName: "daySaveLessons"; visible: root.stage === "additions"; primary: true; label: "Guardar no contexto das IAs"; onClicked: root.day.saveLessons() }
                Item { Layout.fillWidth: true }
                PButton { objectName: "dayDiscard"; visible: root.stage === "review" || root.stage === "additions"; label: "Descartar"; onClicked: root.day.discard() }
                PButton { objectName: "dayCancel"; visible: root.busy; label: "Cancelar"; onClicked: root.day.cancel() }
                PButton { objectName: "dayClose"; visible: !root.busy && root.stage !== "review" && root.stage !== "additions"; label: "Fechar"; onClicked: root.day.hide() }
            }
        }
    }
}
