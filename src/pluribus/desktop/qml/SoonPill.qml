import QtQuick
import "."

Rectangle {
    property string label: "Em breve"
    implicitWidth: pillText.implicitWidth + 14
    implicitHeight: 20
    radius: 10
    color: Qt.rgba(0.66, 0.33, 0.97, 0.16)
    border.color: Qt.rgba(0.66, 0.33, 0.97, 0.45)
    UiText {
        id: pillText
        anchors.centerIn: parent
        text: parent.label
        color: Theme.textMuted
        font.pixelSize: 11
    }
}
