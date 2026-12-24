import QtQuick
import QtQuick.Controls.Basic
import "."

// The IAs talking: who said what to whom, and who is writing right now.
Item {
    id: chat
    property var messages: []           // {from, to, text, mine}
    property var live: []               // {from, to, status, text}
    property string emptyText: ""

    function colorOf(name) {
        if (name.indexOf("Claude") === 0) return "#f0a875"
        if (name.indexOf("ChatGPT") === 0) return "#7de6ba"
        if (name.indexOf("Gemini") === 0) return "#7db4ff"
        if (name.indexOf("Muse") === 0) return "#f59ad0"
        return Theme.link
    }

    component Bubble: Rectangle {
        id: bubble
        property string source: ""
        property string target: ""
        property string status: ""
        property string words: ""
        property string wordsName: "teamText"
        property bool mine: false
        property string picture: ""
        implicitHeight: head.implicitHeight + (words === "" ? 0 : body.implicitHeight + 4) + (picture === "" ? 0 : photo.height + 8) + 20
        radius: 12
        color: mine ? Qt.rgba(0.43, 0.16, 0.85, 0.40) : Qt.rgba(0.11, 0.08, 0.19, 0.92)
        border.color: status !== "" ? Theme.borderHi : Theme.border
        Rectangle { visible: !bubble.mine; width: 3; radius: 2; color: chat.colorOf(bubble.source); anchors { left: parent.left; top: parent.top; bottom: parent.bottom; margins: 8; leftMargin: 6 } }
        UiText {
            id: head
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9; leftMargin: 18; rightMargin: 12 }
            text: bubble.source + "  →  " + bubble.target + (bubble.status !== "" ? "   ·   " + bubble.status : "")
            color: chat.colorOf(bubble.source)
            font.pixelSize: 12
            font.bold: true
        }
        TextEdit {
            id: body
            objectName: bubble.wordsName
            visible: bubble.words !== ""
            anchors { left: parent.left; right: parent.right; top: head.bottom; topMargin: 4; leftMargin: 18; rightMargin: 12 }
            text: bubble.words
            textFormat: TextEdit.PlainText
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.Wrap
            color: Theme.text
            selectionColor: "#6d28d9"
            font.family: Theme.font
            font.pixelSize: 14
        }
        Image {
            id: photo
            objectName: "teamPicture"
            visible: bubble.picture !== ""
            anchors { left: parent.left; top: bubble.words !== "" ? body.bottom : head.bottom; topMargin: 8; leftMargin: 18 }
            source: bubble.picture
            asynchronous: false
            sourceSize.width: 720
            fillMode: Image.PreserveAspectFit
            width: Math.min(bubble.width - 36, 360)
            height: implicitWidth > 0 ? Math.min(width * implicitHeight / implicitWidth, 300) : 0
            horizontalAlignment: Image.AlignLeft
        }
    }

    UiText {
        anchors.centerIn: parent
        width: parent.width - 40
        visible: chat.messages.length === 0 && chat.live.length === 0
        text: chat.emptyText
        color: Theme.textMuted
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.Wrap
        elide: Text.ElideNone
    }

    ListView {
        id: list
        objectName: "teamMessages"
        anchors.fill: parent
        clip: true
        spacing: 8
        boundsBehavior: Flickable.StopAtBounds
        property bool follow: true      // goes down with the talk, until the user scrolls up to read
        onMovementEnded: follow = atYEnd
        onFlickEnded: follow = atYEnd
        model: chat.messages.length
        onCountChanged: toEnd.restart()
        onContentHeightChanged: toEnd.restart()
        onHeightChanged: toEnd.restart()
        Timer { id: toEnd; interval: 60; onTriggered: if (list.follow) list.positionViewAtEnd() }
        ScrollBar.vertical: ScrollBar { onPressedChanged: if (!pressed) list.follow = list.atYEnd }
        delegate: Bubble {
            required property int index
            readonly property var item: chat.messages[index] || ({})
            width: list.width - 12
            source: item.from || ""; target: item.to || ""; words: item.text || ""; mine: item.mine === true; picture: item.image || ""
        }
        footer: Column {
            width: list.width - 12
            topPadding: chat.live.length > 0 && list.count > 0 ? 8 : 0
            spacing: 8
            Repeater {
                model: chat.live.length
                Bubble {
                    required property int index
                    readonly property var item: chat.live[index] || ({})
                    width: parent ? parent.width : 0
                    wordsName: "liveText"
                    source: item.from || ""; target: item.to || ""; status: item.status || ""; words: item.text || ""
                }
            }
        }
    }
}
