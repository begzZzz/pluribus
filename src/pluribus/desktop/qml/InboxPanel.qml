import QtQuick
import QtQuick.Layouts
import "."

// Marking an item as reviewed only takes it from this list: the memory does not change.
Panel {
    id: panel
    property var inbox: ({})
    signal open()
    signal openItem(string path)
    signal done(string path)
    // Show only the rows that fit whole; never half a line.
    readonly property int rowHeight: 27
    readonly property int fit: Math.max(0, Math.floor((height - padding * 2 - 52 - 24) / rowHeight))

    ColumnLayout {
        anchors.fill: parent
        spacing: 8
        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Icon { name: "inbox"; font.pixelSize: 28; color: Theme.violet }
            ColumnLayout {
                spacing: 0
                Layout.fillWidth: true
                UiText { text: "Pendências (Inbox)"; font.pixelSize: 18; font.bold: true }
                UiText { text: "Itens para sua revisão"; font.pixelSize: 12; color: Theme.textMuted }
            }
            Rectangle {
                visible: (panel.inbox.total || 0) > 0
                width: 30; height: 30; radius: 15
                color: "#7c3aed"  // darker than Theme.violet so the white count keeps >= 4.5:1
                UiText { anchors.centerIn: parent; text: panel.inbox.total || 0; font.bold: true }
            }
        }
        Repeater {
            model: panel.inbox.items || []
            delegate: RowLayout {
                required property var modelData
                required property int index
                visible: index < panel.fit
                Layout.fillWidth: true
                Layout.preferredHeight: panel.rowHeight - 8
                spacing: 10
                Rectangle { width: 6; height: 6; radius: 3; color: Theme.purple }
                UiText {
                    objectName: "inboxItem"
                    text: modelData; Layout.fillWidth: true; font.pixelSize: 14; textFormat: Text.PlainText
                    color: over.containsMouse ? Theme.link : Theme.text
                    MouseArea { id: over; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: panel.openItem(panel.inbox.paths[index]) }
                }
                IconButton { objectName: "inboxDone"; icon: "check"; size: 22; label: "Já revisei: tirar da lista"; onClicked: panel.done(panel.inbox.paths[index]) }
            }
        }
        UiText {
            visible: !panel.inbox.available || (panel.inbox.total || 0) === 0
            text: panel.inbox.empty_text || ""
            color: Theme.textMuted
            font.pixelSize: 13
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
        }
        Item { Layout.fillHeight: true }
        UiText {
            visible: panel.inbox.available === true
            Layout.alignment: Qt.AlignRight
            readonly property int shown: Math.min(panel.fit, (panel.inbox.items || []).length)
            readonly property int rest: (panel.inbox.total || 0) - shown
            text: (rest > 0 ? "+" + rest + " · " : "") + "Abrir no cérebro \u2192"
            color: Theme.link
            font.pixelSize: 13
            objectName: "inboxLink"
            Accessible.role: Accessible.Link
            Accessible.name: text
            activeFocusOnTab: visible
            Keys.onReturnPressed: panel.open()
            Keys.onEnterPressed: panel.open()
            Keys.onSpacePressed: panel.open()
            Accessible.onPressAction: panel.open()
            FocusRing { ringRadius: 4; outset: 0 }
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: panel.open()
            }
        }
    }
}
