import QtQuick
import QtQuick.Controls.Basic
import "."

// Multi-line text field in the Pluribus style, scrollable. readOnly for previews.
ScrollView {
    id: box
    property alias text: area.text
    property alias placeholder: area.placeholderText
    property alias readOnly: area.readOnly
    property alias area: area
    property string accessibleName: ""
    clip: true

    background: Rectangle {
        radius: 12
        color: Qt.rgba(0.04, 0.03, 0.08, 0.75)
        border.color: area.activeFocus ? Theme.link : Theme.border
        border.width: area.activeFocus ? 2 : 1
    }

    TextArea {
        id: area
        wrapMode: TextArea.Wrap
        color: Theme.text
        placeholderTextColor: Theme.textDim
        selectionColor: "#6d28d9"
        selectedTextColor: Theme.text
        font.family: Theme.font
        font.pixelSize: 14
        padding: 12
        background: null
        activeFocusOnTab: true
        selectByMouse: true
        Accessible.name: box.accessibleName
        KeyNavigation.priority: KeyNavigation.BeforeItem
        Keys.onTabPressed: (event) => { area.nextItemInFocusChain(true).forceActiveFocus(); event.accepted = true }
        Keys.onBacktabPressed: (event) => { area.nextItemInFocusChain(false).forceActiveFocus(); event.accepted = true }
    }
}
