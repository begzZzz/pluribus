import QtQuick
import QtQuick.Layouts
import "."

// Each IA in one line: does it answer here (command line), is its app open, what is its role now.
Panel {
    id: panel
    property var platforms: []
    property var ias: []
    property var roles: ({})
    signal open()
    signal refresh()

    function info(id) {
        for (var i = 0; i < ias.length; i++) if (ias[i].id === id) return ias[i]
        return null
    }
    function dotOf(ia) {
        return !ia || ia.state === "missing" ? "neutral" : ia.state === "verified" ? "ok" : ia.state === "failed" ? "error" : "info"
    }
    function textOf(ia) {
        if (!ia) return "Só copiando e colando"
        return { missing: "Linha de comando não encontrada", installed: "Instalada", checking: "Perguntando…",
                 verified: "Respondendo", failed: "Falhou na última vez" }[ia.state] || ""
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 6
        RowLayout {
            Layout.fillWidth: true
            UiText { text: "Suas inteligências"; font.pixelSize: 16; font.bold: true; Layout.fillWidth: true }
            IconButton { objectName: "refreshButton"; icon: "refresh"; size: 28; label: "Verificar de novo"; onClicked: panel.refresh() }
        }
        Repeater {
            model: panel.platforms
            delegate: RowLayout {
                id: line
                required property var modelData
                readonly property var ia: panel.info(modelData.platform_id)
                Layout.fillWidth: true
                spacing: 9
                Rectangle { width: 9; height: 9; radius: 5; color: Theme.tone(panel.dotOf(line.ia)) }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    UiText {
                        Layout.fillWidth: true
                        text: line.modelData.name + (panel.roles[line.modelData.platform_id] ? " · " + panel.roles[line.modelData.platform_id] : "")
                        font.bold: true
                        font.pixelSize: 13
                    }
                    UiText {
                        Layout.fillWidth: true
                        text: panel.textOf(line.ia) + " · app: " + line.modelData.state_label.toLowerCase()
                        color: Theme.textMuted
                        font.pixelSize: 12
                    }
                }
            }
        }
        Item { Layout.fillHeight: true }
    }
}
