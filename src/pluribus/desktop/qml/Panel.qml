import QtQuick
import "."

// Glassy card with a soft purple edge glow.
Rectangle {
    id: panel
    default property alias content: inner.data
    property int padding: 18
    property bool glow: false
    radius: Theme.radius
    color: Theme.surface
    border.color: glow ? Theme.borderHi : Theme.border
    border.width: 1
    gradient: Gradient {
        GradientStop { position: 0.0; color: Qt.rgba(0.17, 0.11, 0.29, 0.92) }
        GradientStop { position: 1.0; color: Qt.rgba(0.08, 0.05, 0.14, 0.92) }
    }

    Rectangle {  // outer halo
        visible: panel.glow
        anchors.fill: parent
        anchors.margins: -3
        radius: panel.radius + 3
        color: "transparent"
        border.color: Qt.rgba(0.55, 0.36, 0.96, 0.25)
        border.width: 3
        z: -1
    }

    Item {
        id: inner
        anchors.fill: parent
        anchors.margins: panel.padding
        clip: true  // small windows: content is cut at the card edge, never drawn over neighbours
    }
}
