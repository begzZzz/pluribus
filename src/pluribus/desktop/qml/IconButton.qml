import QtQuick
import QtQuick.Controls.Basic
import "."

// Round icon button with a name for screen readers and a tooltip.
Rectangle {
    id: button
    property string icon: ""
    property string label: ""
    property bool primary: false
    property color tint: Theme.text
    property int size: 40
    signal clicked()

    implicitWidth: size; implicitHeight: size; radius: size / 2
    opacity: enabled ? 1 : 0.4
    color: primary ? "#6d28d9" : mouse.containsMouse ? Qt.rgba(0.55, 0.36, 0.96, 0.22) : Qt.rgba(0.55, 0.36, 0.96, 0.08)
    border.color: primary ? Theme.link : Theme.border
    activeFocusOnTab: enabled && visible
    Accessible.role: Accessible.Button
    Accessible.name: label
    function activate() { if (enabled) clicked() }
    Keys.onReturnPressed: activate()
    Keys.onEnterPressed: activate()
    Keys.onSpacePressed: activate()
    Accessible.onPressAction: activate()
    FocusRing { ringRadius: button.radius }
    Icon { anchors.centerIn: parent; name: button.icon; color: button.tint; font.pixelSize: Math.round(button.size * 0.42) }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        enabled: button.enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: button.clicked()
    }
    ToolTip.visible: mouse.containsMouse
    ToolTip.delay: 500
    ToolTip.text: label
}
