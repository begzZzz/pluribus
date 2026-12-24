import QtQuick
import QtQuick.Layouts
import "."

// Home (1.0): the assistant in the centre; what is going on and the brain on the right.
Rectangle {
    id: root
    readonly property var m: home ? home.model : ({})  // home is null while the window is torn down
    readonly property bool compact: height < 820
    color: Theme.bg
    implicitWidth: 1440
    implicitHeight: 900

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: "#1a0f33" }
            GradientStop { position: 0.45; color: Theme.bg }
            GradientStop { position: 1.0; color: "#0b0a1c" }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        Sidebar {
            Layout.fillWidth: false
            Layout.preferredWidth: 236
            Layout.fillHeight: true
            items: root.m.nav || []
            current: "home"
            onActivated: (key) => home.navigate(key)
        }

        AssistantView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 24
            bot: home ? home.assistant : null
            animate: home ? home.active && !home.reduceMotion : false
            firstRun: root.m.first_run === true
            onChooseMemory: home.chooseMemory()
            onNewBrain: home.newBrain()
            foundBrain: home ? home.foundBrain : ""
            onUseFound: home.useFoundBrain()
        }

        ColumnLayout {
            Layout.fillWidth: false
            Layout.preferredWidth: 330
            Layout.maximumWidth: 330
            Layout.fillHeight: true
            Layout.topMargin: 24
            Layout.bottomMargin: 24
            Layout.rightMargin: 24
            spacing: 14

            NowPanel {
                Layout.fillWidth: true
                Layout.preferredHeight: root.compact ? 226 : 260
                Layout.minimumHeight: root.compact ? 226 : 260
                compact: root.compact
                demand: home ? home.demand : ({})
                onOpen: home.openDemand()
            }
            TeamPanel {
                Layout.fillWidth: true
                Layout.preferredHeight: 236
                Layout.minimumHeight: 236
                platforms: root.m.platforms || []
                ias: home && home.assistant ? home.assistant.ias : []
                roles: home && home.demand.roles ? home.demand.roles : ({})
                onRefresh: home.refresh()
            }
            InboxPanel {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 90
                inbox: root.m.inbox || ({})
                onOpen: home.navigate("memory")
                onOpenItem: (path) => home.openDocument(path)
                onDone: (path) => home.markReviewed(path)
            }
            RowLayout {     // the end of the day
                Layout.fillWidth: true
                spacing: 8
                PButton { objectName: "digestButton"; Layout.fillWidth: true; Layout.preferredWidth: 1; label: home && home.day ? home.day.state.digestLabel : "Resumo do dia"; onClicked: home.day.digest() }
                PButton { objectName: "teachButton"; Layout.fillWidth: true; Layout.preferredWidth: 1; primary: home && home.day ? home.day.state.waiting > 0 : false
                          label: home && home.day ? home.day.state.teachLabel : "Atualizar as IAs"; onClicked: home.day.teach() }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle { width: 9; height: 9; radius: 5; color: Theme.tone(root.m.memory ? root.m.memory.tone : "neutral") }
                UiText {
                    Layout.fillWidth: true
                    text: root.m.memory && root.m.memory.configured
                          ? "Cérebro: " + root.m.memory.location + " · " + root.m.memory.document_count + " arquivos · " + root.m.memory.status_label
                          : "Cérebro: nenhuma pasta escolhida"
                    color: Theme.textMuted
                    font.pixelSize: 12
                }
            }
        }
    }

    SetupPanel { anchors.fill: parent; steps: home ? home.steps : null }
    DayPanel { anchors.fill: parent; day: home ? home.day : null }
}
