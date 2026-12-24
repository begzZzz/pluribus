import QtQuick
import "."

Text {
    property string name: ""
    text: Theme.icon(name)
    color: Theme.violet
    font.family: Theme.iconFont
    font.pixelSize: 20
    horizontalAlignment: Text.AlignHCenter
    verticalAlignment: Text.AlignVCenter
}
