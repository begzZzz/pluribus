import QtQuick
import "."

// Small choice: an IA, a file. `chosen` fills it; `dot` shows a state colour when not empty.
Rectangle {
    id: chip
    property string label: ""
    property bool chosen: false
    property string dot: ""
    property string hint: ""
    property bool clickable: true
    signal clicked()

    implicitWidth: row.implicitWidth + 24
    implicitHeight: 32
    radius: 16
    opacity: enabled ? 1 : 0.5
    color: chosen ? "#5b21b6" : mouse.containsMouse && clickable ? Qt.rgba(0.55, 0.36, 0.96, 0.20) : Qt.rgba(0.55, 0.36, 0.96, 0.08)
    border.color: chosen ? Theme.link : Theme.border
    activeFocusOnTab: clickable && enabled && visible
    Accessible.role: clickable ? Accessible.RadioButton : Accessible.StaticText
    Accessible.name: label + (hint ? ". " + hint : "")
    Accessible.checked: chosen
    function activate() { if (clickable && enabled) clicked() }
    Keys.onReturnPressed: activate()
    Keys.onEnterPressed: activate()
    Keys.onSpacePressed: activate()
    Accessible.onPressAction: activate()
    FocusRing { ringRadius: 16 }
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 7
        Rectangle { visible: chip.dot !== ""; width: 8; height: 8; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: Theme.tone(chip.dot) }
        UiText { text: chip.label; font.pixelSize: 13; font.bold: chip.chosen; elide: Text.ElideNone }
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        enabled: chip.clickable
        cursorShape: chip.clickable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: chip.activate()
    }
}
