import QtQuick
import "."

// Visible keyboard-focus outline. Place inside any item with activeFocusOnTab.
Rectangle {
    property real ringRadius: 12
    property real outset: 4  // 0 for items that fill a clipped card
    anchors.fill: parent
    anchors.margins: -outset
    radius: ringRadius + outset
    color: "transparent"
    border.color: Theme.link
    border.width: 2
    visible: parent.activeFocus
    z: 10
}
