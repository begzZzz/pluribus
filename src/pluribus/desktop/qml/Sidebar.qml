import QtQuick
import QtQuick.Layouts
import "."

Item {
    id: root
    property var items: []
    property string current: "home"
    signal activated(string key)

    Rectangle {  // subtle separator glow on the right edge
        anchors.right: parent.right
        width: 1
        height: parent.height
        gradient: Gradient {
            GradientStop { position: 0.0; color: "transparent" }
            GradientStop { position: 0.5; color: Qt.rgba(0.55, 0.36, 0.96, 0.45) }
            GradientStop { position: 1.0; color: "transparent" }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 6

        RowLayout {
            spacing: 9
            Layout.bottomMargin: 26
            UiText {
                text: "\u221E"
                font.pixelSize: 38
                font.bold: true
                color: Theme.violet
            }
            ColumnLayout {
                spacing: 0
                UiText { text: "PLURIBUS"; font.pixelSize: 21; font.bold: true; font.letterSpacing: 2 }
                UiText { text: "Central de Inteligência Pessoal"; font.pixelSize: 10; color: Theme.textMuted }
            }
        }

        Repeater {
            model: root.items
            delegate: Rectangle {
                id: navItem
                required property var modelData
                readonly property bool selected: modelData.key === root.current
                Layout.fillWidth: true
                Layout.preferredHeight: 48
                radius: 12
                opacity: modelData.enabled ? 1.0 : 0.5
                color: selected ? "transparent" : (hover.containsMouse && modelData.enabled
                                                    ? Qt.rgba(0.55, 0.36, 0.96, 0.10) : "transparent")
                gradient: selected ? selectedGradient : null
                border.color: selected ? Theme.borderHi : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: modelData.label
                // Keyboard: Tab reaches enabled items; Enter/Space opens them.
                objectName: "nav-" + modelData.key
                activeFocusOnTab: modelData.enabled
                function activate() { if (modelData.enabled) root.activated(modelData.key) }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onSpacePressed: activate()
                Accessible.onPressAction: activate()
                FocusRing { ringRadius: 12 }

                Gradient {
                    id: selectedGradient
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: "#7c3aed" }
                    GradientStop { position: 1.0; color: "#4c1d95" }
                }

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 16
                    anchors.rightMargin: 12
                    spacing: 14
                    Icon {
                        name: navItem.modelData.key
                        color: navItem.selected ? Theme.text : Theme.textMuted
                        font.pixelSize: 18
                    }
                    UiText {
                        text: navItem.modelData.label
                        font.pixelSize: 16
                        color: navItem.selected ? Theme.text : Theme.textMuted
                        Layout.fillWidth: true
                    }
                }

                MouseArea {
                    id: hover
                    anchors.fill: parent
                    hoverEnabled: true
                    enabled: navItem.modelData.enabled
                    cursorShape: navItem.modelData.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: navItem.activate()
                }
            }
        }

        Item { Layout.fillHeight: true }
    }
}
