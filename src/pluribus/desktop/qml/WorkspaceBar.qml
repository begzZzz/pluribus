import QtQuick
import "."

// The user's workspaces: click to switch, double-click (or "Renomear") to rename.
// Terminals keep running in the workspaces that are not on screen.
Flow {
    id: bar
    objectName: "workspaceBar"
    spacing: 8
    property string editing: ""         // id of the workspace being renamed
    property bool confirmDelete: false
    readonly property var list: canvas ? canvas.workspaces : []
    readonly property var current: {
        for (var i = 0; i < list.length; i++) if (list[i].active) return list[i]
        return { id: "", name: "", running: 0 }
    }
    onCurrentChanged: confirmDelete = false

    Repeater {
        model: bar.list
        delegate: Rectangle {
            id: tab
            required property var modelData
            readonly property bool editing: bar.editing === modelData.id
            objectName: "workspace_" + modelData.id
            height: 34
            width: editing ? 220 : tabText.implicitWidth + 28
            radius: 10
            color: modelData.active ? Qt.rgba(0.55, 0.36, 0.96, 0.30) : Theme.surface
            border.color: modelData.active ? Theme.borderHi : Theme.border
            activeFocusOnTab: true
            Accessible.role: Accessible.PageTab
            Accessible.name: "Workspace " + modelData.name + (modelData.active ? ", aberto" : "")
            Accessible.onPressAction: canvas.switchWorkspace(modelData.id)
            Keys.onReturnPressed: canvas.switchWorkspace(modelData.id)
            Keys.onSpacePressed: canvas.switchWorkspace(modelData.id)
            FocusRing { ringRadius: 10 }
            UiText {
                id: tabText
                anchors.centerIn: parent
                visible: !tab.editing
                text: tab.modelData.name + (tab.modelData.running > 0 ? "  · " + tab.modelData.running
                      + (tab.modelData.running === 1 ? " terminal" : " terminais") : "")
                font.bold: tab.modelData.active
                font.pixelSize: 13
            }
            MouseArea {
                anchors.fill: parent
                enabled: !tab.editing
                cursorShape: Qt.PointingHandCursor
                onClicked: canvas.switchWorkspace(tab.modelData.id)
                onDoubleClicked: bar.editing = tab.modelData.id
            }
            TextInput {
                objectName: "workspaceName"
                anchors { fill: parent; leftMargin: 12; rightMargin: 12 }
                verticalAlignment: TextInput.AlignVCenter
                visible: tab.editing
                color: Theme.text
                font.family: Theme.font
                font.pixelSize: 13
                maximumLength: 40
                clip: true
                selectByMouse: true
                Accessible.name: "Nome do workspace"
                function begin() { if (visible) { text = tab.modelData.name; forceActiveFocus(); selectAll() } }
                onVisibleChanged: begin()
                Component.onCompleted: begin()
                function finish() {
                    if (bar.editing !== tab.modelData.id) return
                    var id = tab.modelData.id, name = text
                    bar.editing = ""
                    if (name.trim().length > 0 && name !== tab.modelData.name) canvas.renameWorkspace(id, name)
                }
                onAccepted: finish()
                onActiveFocusChanged: if (!activeFocus) finish()
                Keys.onEscapePressed: bar.editing = ""
            }
        }
    }
    PButton {
        objectName: "newWorkspaceButton"
        implicitHeight: 34
        label: "+ Novo workspace"
        onClicked: bar.editing = canvas.newWorkspace()
    }
    PButton {
        objectName: "renameWorkspaceButton"
        visible: !bar.confirmDelete
        implicitHeight: 34
        label: "Renomear"
        onClicked: bar.editing = bar.current.id
    }
    PButton {
        objectName: "deleteWorkspaceButton"
        visible: !bar.confirmDelete && bar.list.length > 1
        implicitHeight: 34
        label: "Excluir"
        onClicked: bar.confirmDelete = true
    }
    UiText {
        visible: bar.confirmDelete
        height: 34
        verticalAlignment: Text.AlignVCenter
        text: "Excluir \"" + bar.current.name + "\" e tudo que está nele?"
              + (bar.current.running > 0 ? " Os terminais abertos nele serão encerrados." : "")
        color: Theme.warning
    }
    PButton {
        objectName: "confirmDeleteWorkspaceButton"
        visible: bar.confirmDelete
        implicitHeight: 34
        label: "Excluir de vez"
        onClicked: { bar.confirmDelete = false; canvas.deleteWorkspace(bar.current.id) }
    }
    PButton {
        visible: bar.confirmDelete
        implicitHeight: 34
        label: "Cancelar"
        onClicked: bar.confirmDelete = false
    }
}
