import QtQuick
import QtQuick.Layouts
import "."

// Second step of the first opening: sign in to at least one IA.
Item {
    id: root
    property QtObject steps: null
    readonly property var s: steps ? steps.state : ({})
    visible: s.open === true

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.01, 0.05, 0.78)
        MouseArea { anchors.fill: parent; hoverEnabled: true; onWheel: (wheel) => wheel.accepted = true }
    }
    Panel {
        glow: true
        anchors.centerIn: parent
        width: Math.min(720, parent.width - 80)
        height: box.implicitHeight + padding * 2
        ColumnLayout {
            id: box
            anchors { left: parent.left; right: parent.right; top: parent.top }
            spacing: 14
            RowLayout {
                Layout.fillWidth: true
                UiText { Layout.fillWidth: true; text: "Ligue as suas IAs"; font.pixelSize: 22; font.bold: true }
                IconButton { objectName: "setupHide"; icon: "close"; size: 32; label: "Fechar"; onClicked: root.steps.hide() }
            }
            UiText {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textMuted
                text: "Uma já basta. Duas ou três formam um time. O botão abre uma janela com o programa oficial, e você entra com a sua conta lá. O Pluribus não vê a sua senha."
            }
            Repeater {
                model: root.s.ias || []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.minimumHeight: 44
                    spacing: 12
                    Rectangle { width: 10; height: 10; radius: 5; color: Theme.tone(modelData.state === "verified" ? "ok" : modelData.state === "failed" ? "error" : modelData.state === "missing" ? "neutral" : "info") }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        UiText { text: modelData.name; font.bold: true; font.pixelSize: 15 }
                        UiText { objectName: "setupText-" + modelData.id; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; text: modelData.text; color: Theme.textMuted; font.pixelSize: 13 }
                    }
                    PButton { objectName: "setup-" + modelData.id; visible: modelData.action !== ""; implicitHeight: 36; label: modelData.action; onClicked: root.steps.connect_ia(modelData.id) }
                }
            }
            UiText { visible: text !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.warning; text: root.s.error || "" }
            RowLayout {
                Layout.fillWidth: true
                PButton { objectName: "setupCheck"; visible: root.s.canCheck === true; primary: root.s.ready === 0; label: "Já entrei, conferir"; onClicked: root.steps.checkAll() }
                Item { Layout.fillWidth: true }
                PButton { objectName: "setupDone"; primary: (root.s.ready || 0) > 0; label: (root.s.ready || 0) > 0 ? "Começar" : "Depois"; onClicked: root.steps.hide() }
            }
        }
    }
}
