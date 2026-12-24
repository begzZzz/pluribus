import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// How a post reads in a feed: a neutral card, not any network's look.
ScrollView {
    id: previewScroll
    property string text: ""
    property var images: []          // [{url, number}]
    property string caption: "Prévia · ainda não publicado"
    clip: true
    contentWidth: availableWidth

    Item {
        width: previewScroll.availableWidth
        implicitHeight: postCard.height + 8
        Rectangle {
            id: postCard
            anchors.horizontalCenter: parent.horizontalCenter
            width: Math.min(parent.width - 4, 560)
            height: postColumn.implicitHeight + 32
            radius: 12
            color: "#ffffff"
            ColumnLayout {
                id: postColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 16
                spacing: 12
                RowLayout {
                    spacing: 10
                    Rectangle {
                        width: 44; height: 44; radius: 22
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: "#6d28d9" }
                            GradientStop { position: 1.0; color: "#2563eb" }
                        }
                        Text {
                            anchors.centerIn: parent
                            text: "V"
                            color: "#ffffff"
                            font.family: Theme.font
                            font.pixelSize: 18
                            font.bold: true
                        }
                    }
                    ColumnLayout {
                        spacing: 0
                        Text {
                            text: "Você"
                            color: "#1d1d1f"
                            font.family: Theme.font
                            font.pixelSize: 15
                            font.bold: true
                        }
                        Text {
                            text: previewScroll.caption
                            color: "#5f5b66"
                            font.family: Theme.font
                            font.pixelSize: 12
                        }
                    }
                }
                Text {
                    objectName: "postText"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: previewScroll.text
                    color: "#1d1d1f"
                    font.family: Theme.font
                    font.pixelSize: 14
                    lineHeight: 1.15
                }
                Repeater {
                    model: previewScroll.images || []
                    delegate: Image {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.preferredHeight: implicitHeight > 0
                            ? width * implicitHeight / Math.max(implicitWidth, 1) : 0
                        fillMode: Image.PreserveAspectFit
                        sourceSize.width: 1080
                        source: modelData.url
                        cache: false
                        Accessible.role: Accessible.Graphic
                        Accessible.name: "Imagem do post: " + (modelData.label || "")
                    }
                }
            }
        }
    }
}
