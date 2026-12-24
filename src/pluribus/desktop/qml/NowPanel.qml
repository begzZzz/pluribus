import QtQuick
import QtQuick.Layouts
import "."

// "Demanda agora": what the team is doing and whose turn it is.
// (The state of each app lives on the IA cards; this panel does not repeat it.)
Panel {
    id: panel
    property var demand: ({})
    property bool compact: false
    signal open()

    readonly property bool active: demand.active === true
    readonly property int total: demand.total || 0
    readonly property int done: demand.done || 0

    ColumnLayout {
        anchors.fill: parent
        spacing: panel.compact ? 6 : 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Icon { name: "now"; font.pixelSize: 26; color: Theme.violet }
            UiText { text: "Demanda agora"; font.pixelSize: 18; font.bold: true; Layout.fillWidth: true }
            Rectangle {  // "your turn" pill
                visible: panel.active && panel.demand.yourTurn === true
                implicitWidth: turnText.implicitWidth + 16
                implicitHeight: 22
                radius: 11
                color: Qt.rgba(0.98, 0.75, 0.14, 0.14)
                border.color: Theme.warning
                UiText { id: turnText; anchors.centerIn: parent; text: "Sua vez"; font.pixelSize: 12; color: Theme.warning }
            }
        }

        // ----- no demand -----
        UiText {
            visible: !panel.active
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            text: "Nenhuma demanda em andamento."
            font.pixelSize: 15
        }
        UiText {
            visible: !panel.active
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            color: Theme.textMuted
            font.pixelSize: 13
            text: "Escreva o que você precisa. O CEO planeja, o time executa e revisa, e a entrega volta pronta."
        }

        // ----- demand in progress -----
        UiText {
            objectName: "nowDemand"
            visible: panel.active
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideRight
            maximumLineCount: panel.compact ? 2 : 3
            text: "\u201C" + (panel.demand.demand || "") + "\u201D"
            font.pixelSize: 14
        }
        UiText {
            visible: panel.active
            Layout.fillWidth: true
            text: (panel.demand.phase || "") + (panel.total > 0 ? " · " + panel.done + " de " + panel.total + " etapas" : "")
            color: Theme.textMuted
            font.pixelSize: 13
        }
        Rectangle {  // progress through the plan's steps
            visible: panel.active && panel.total > 0
            Layout.fillWidth: true
            height: 6
            radius: 3
            color: Qt.rgba(1, 1, 1, 0.06)
            Rectangle {
                width: parent.width * (panel.total > 0 ? panel.done / panel.total : 0)
                height: parent.height
                radius: 3
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: "#7c3aed" }
                    GradientStop { position: 1.0; color: Theme.blue }
                }
            }
        }
        UiText {
            objectName: "nowStatus"
            visible: panel.active
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            text: panel.demand.status || ""
            color: panel.demand.yourTurn ? Theme.text : Theme.link
            font.pixelSize: 14
        }

        Item { Layout.fillHeight: true }
        PButton {
            objectName: "openDemandButton"
            Layout.fillWidth: true
            primary: true
            label: panel.active ? (panel.demand.finished ? "Ver a entrega" : "Continuar a demanda") : "Nova demanda"
            onClicked: panel.open()
        }
    }
}
