import QtQuick
import "."

// Button with keyboard focus (Tab, Enter, Space) and a visible focus ring.
Rectangle {
    id: button
    property string label: ""
    property bool primary: false
    signal clicked()

    implicitHeight: 40
    implicitWidth: caption.implicitWidth + 32
    radius: 12
    opacity: enabled ? 1.0 : 0.45
    color: primary ? "transparent"
                   : (mouse.containsMouse ? Qt.rgba(0.55, 0.36, 0.96, 0.18) : Qt.rgba(0.55, 0.36, 0.96, 0.08))
    gradient: primary ? primaryGradient : null
    border.color: primary ? Theme.borderHi : Theme.border
    border.width: 1

    activeFocusOnTab: enabled
    Accessible.role: Accessible.Button
    Accessible.name: label
    function activate() { if (enabled) clicked() }
    Keys.onReturnPressed: activate()
    Keys.onEnterPressed: activate()
    Keys.onSpacePressed: activate()
    Accessible.onPressAction: activate()
    FocusRing { ringRadius: 12 }

    Gradient {
        id: primaryGradient
        orientation: Gradient.Horizontal
        GradientStop { position: 0.0; color: "#6d28d9" }
        GradientStop { position: 1.0; color: "#7c3aed" }
    }

    UiText {
        id: caption
        anchors.centerIn: parent
        text: button.label
        font.pixelSize: 14
        font.bold: button.primary
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        enabled: button.enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: button.clicked()
    }
}
