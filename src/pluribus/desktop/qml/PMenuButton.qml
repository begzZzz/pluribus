import QtQuick
import QtQuick.Controls.Basic
import "."

// A button that opens a short list of actions: what is used now and then stays out of the way.
PButton {
    id: opener
    property string title: ""
    property var items: []            // [{key, label}]
    signal picked(string key)
    label: title + "  ▾"
    Accessible.name: title + ", abre opções"
    onClicked: list.opened ? list.close() : list.open()

    Popup {
        id: list
        objectName: opener.objectName + "List"
        y: -height - 6
        padding: 6
        focus: true
        background: Rectangle { radius: 12; color: "#1b1230"; border.color: Theme.borderHi }
        contentItem: Column {
            spacing: 4
            Repeater {
                model: opener.items
                PButton {
                    required property var modelData
                    objectName: opener.objectName + "-" + modelData.key
                    width: Math.max(implicitWidth, 250)
                    label: modelData.label
                    onClicked: { list.close(); opener.picked(modelData.key) }
                }
            }
        }
    }
}
