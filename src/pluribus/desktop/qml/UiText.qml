import QtQuick
import "."

Text {
    color: Theme.text
    font.family: Theme.font
    font.pixelSize: 14
    elide: Text.ElideRight
    textFormat: Text.PlainText      // what an IA writes is shown as it is, never interpreted
}
