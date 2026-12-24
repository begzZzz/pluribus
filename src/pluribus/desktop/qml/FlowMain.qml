import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

// "Demandas" screen: the team at work. All data comes from `flow.state`.
// One thing to do at a time on the left; the team's progress and board on the right.
Rectangle {
    id: root
    readonly property var s: flow ? flow.state : ({})   // flow is null while the window is torn down
    readonly property var pkg: s.package || ({})
    property bool showCurrent: false   // preview of the version under discussion
    color: Theme.bg
    implicitWidth: 1170
    implicitHeight: 900

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: "#160d2b" }
            GradientStop { position: 0.6; color: Theme.bg }
            GradientStop { position: 1.0; color: "#0b0a1c" }
        }
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: 24
        spacing: 20

        // ---------------- left: what to do now ----------------
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 14
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    UiText { text: "Demandas"; font.pixelSize: 30; font.bold: true }
                    UiText {
                        objectName: "phaseLabel"
                        Layout.fillWidth: true
                        text: root.s.phase ? root.s.phase + " · CEO: " + root.s.ceo
                                           : "Diga o que precisa. O CEO planeja, o time executa e revisa, e a entrega volta pronta."
                        color: Theme.textMuted
                        font.pixelSize: 14
                    }
                }
                PButton {
                    objectName: "newDemandButton"
                    visible: root.s.stage !== "start"
                    label: "Nova demanda"
                    onClicked: flow.reset()
                }
            }

            Rectangle {  // error or notice
                Layout.fillWidth: true
                visible: (root.s.error || root.s.notice || "") !== ""
                implicitHeight: bannerText.implicitHeight + 20
                radius: 12
                color: root.s.error ? Qt.rgba(0.97, 0.44, 0.44, 0.12) : Qt.rgba(0.22, 0.74, 0.97, 0.10)
                border.color: root.s.error ? Theme.error : Theme.blueSoft
                UiText {
                    id: bannerText
                    objectName: "banner"
                    anchors.fill: parent
                    anchors.margins: 10
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: root.s.error || root.s.notice || ""
                    color: root.s.error ? "#fecaca" : "#dbeafe"
                }
            }

            Rectangle {  // during the discussion: the version on the table, and the user's final word
                id: currentBar
                objectName: "currentBar"
                property bool confirming: false
                readonly property var current: root.s.current || null
                visible: current !== null
                onCurrentChanged: if (current === null) { confirming = false; root.showCurrent = false }
                Layout.fillWidth: true
                implicitHeight: currentRow.implicitHeight + 20
                radius: 12
                color: Qt.rgba(0.49, 0.23, 0.93, 0.10)
                border.color: Theme.borderHi
                RowLayout {
                    id: currentRow
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 10
                    UiText {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        elide: Text.ElideNone
                        text: currentBar.confirming
                              ? "Encerrar a discussão com esta versão? As respostas que ainda faltarem não serão mais usadas."
                              : "Versão em discussão (rodada " + (currentBar.current ? currentBar.current.round : "")
                                + "). Se ela já está boa para você, pode aprovar e encerrar."
                    }
                    PMenuButton {
                        objectName: "currentImage"
                        visible: !currentBar.confirming
                        title: "Imagem"
                        items: [{key: "paste", label: "Colar a imagem que copiei"}, {key: "file", label: "Escolher um arquivo"}]
                        onPicked: (key) => key === "paste" ? flow.addCopiedImage() : flow.chooseImage()
                    }
                    PButton {
                        objectName: "currentPreviewButton"
                        visible: !currentBar.confirming
                        label: root.showCurrent ? "Voltar ao pedido" : "Ver a versão atual"
                        onClicked: root.showCurrent = !root.showCurrent
                    }
                    PButton {
                        objectName: "closeDiscussionButton"
                        visible: !currentBar.confirming
                        primary: true
                        label: "Aprovar esta versão"
                        onClicked: currentBar.confirming = true
                    }
                    PButton {
                        objectName: "confirmCloseButton"
                        visible: currentBar.confirming
                        primary: true
                        label: "Sim, encerrar"
                        onClicked: { currentBar.confirming = false; flow.closeDiscussion() }
                    }
                    PButton {
                        objectName: "cancelCloseButton"
                        visible: currentBar.confirming
                        label: "Continuar a discussão"
                        onClicked: currentBar.confirming = false
                    }
                }
            }

            Rectangle {  // the automatic work stopped: why, and the two ways to go on
                objectName: "pausedBar"
                Layout.fillWidth: true
                visible: (root.s.paused || "") !== "" && root.s.stage !== "final" && root.s.stage !== "note"
                implicitHeight: pausedRow.implicitHeight + 20
                radius: 12
                color: Qt.rgba(0.98, 0.75, 0.14, 0.10)
                border.color: Theme.warning
                RowLayout {
                    id: pausedRow
                    anchors { fill: parent; margins: 10 }
                    spacing: 10
                    UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; text: root.s.paused || "" }
                    PButton { objectName: "resumeAutomatic"; primary: true; label: "Continuar"; onClicked: flow.resumeAutomatic() }
                    PButton { objectName: "continueAssisted"; label: "Levar aos apps"; onClicked: flow.continueAssisted() }
                }
            }

            Loader {
                Layout.fillWidth: true
                Layout.fillHeight: true
                sourceComponent: {
                    if (root.showCurrent && root.s.current)
                        return currentStage
                    switch (root.s.stage) {
                    case "running": return runningStage
                    case "package": return packageStage
                    case "waiting": return waitingStage
                    case "plan": return planStage
                    case "final": return finalStage
                    case "note": return noteStage
                    case "blocked": return blockedStage
                    default: return startStage
                    }
                }
            }
        }

        // ---------------- right: the team ----------------
        Panel {   // start: past demands
            visible: root.s.stage === "start"
            Layout.preferredWidth: 360
            Layout.fillHeight: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText { text: "Histórico"; font.pixelSize: 18; font.bold: true }
                UiText {
                    visible: (root.s.history || []).length === 0
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone
                    text: "As suas demandas ficam guardadas aqui, neste PC, com o plano, as respostas e a entrega."
                    color: Theme.textMuted
                }
                ListView {
                    objectName: "demandHistory"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 8
                    model: root.s.history || []
                    ScrollBar.vertical: ScrollBar {}
                    delegate: Rectangle {
                        id: past
                        required property var modelData
                        objectName: "pastDemand"
                        width: ListView.view.width - 10
                        implicitHeight: pastColumn.implicitHeight + 20
                        radius: 10
                        color: pastMouse.containsMouse ? Qt.rgba(0.55, 0.36, 0.96, 0.16) : Qt.rgba(0.04, 0.03, 0.08, 0.55)
                        border.color: Theme.border
                        activeFocusOnTab: true
                        Accessible.role: Accessible.Button
                        Accessible.name: "Abrir a demanda " + modelData.title
                        function activate() { flow.openDemand(modelData.id) }
                        Keys.onReturnPressed: activate()
                        Keys.onSpacePressed: activate()
                        Accessible.onPressAction: activate()
                        FocusRing { ringRadius: 10; outset: 0 }
                        MouseArea { id: pastMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: past.activate() }
                        RowLayout {
                            id: pastColumn
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                UiText { Layout.fillWidth: true; text: past.modelData.title; font.bold: true; maximumLineCount: 2; wrapMode: Text.WordWrap }
                                UiText { Layout.fillWidth: true; text: past.modelData.status; font.pixelSize: 12; color: past.modelData.finished ? Theme.ok : Theme.warning }
                                UiText { Layout.fillWidth: true; text: past.modelData.date + (past.modelData.ias ? " · " + past.modelData.ias : ""); font.pixelSize: 12; color: Theme.textDim }
                            }
                            IconButton { icon: "remove"; size: 30; label: "Tirar do histórico"; onClicked: flow.removeDemand(past.modelData.id) }
                        }
                    }
                }
            }
        }

        Panel {
            visible: root.s.stage !== "start"
            Layout.preferredWidth: 360
            Layout.fillHeight: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText { text: "O TIME"; font.pixelSize: 13; font.letterSpacing: 4; color: Theme.textMuted }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: (root.s.team || []).join(" · ")
                    color: Theme.text
                }
                Repeater {  // plan progress
                    model: root.s.steps || []
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 8
                        Rectangle {
                            width: 10; height: 10; radius: 5
                            color: modelData.done ? Theme.ok : "transparent"
                            border.color: modelData.done ? Theme.ok : Theme.textDim
                        }
                        UiText {
                            Layout.fillWidth: true
                            text: "Etapa " + modelData.number + " · " + modelData.ia
                                  + (modelData.kind === "imagem" ? " · imagem" : "")
                            color: modelData.done ? Theme.text : Theme.textMuted
                        }
                    }
                }
                Repeater {  // current round votes
                    model: root.s.votes || []
                    delegate: UiText {
                        required property var modelData
                        Layout.fillWidth: true
                        text: modelData.ia + " " + modelData.verdict
                        color: modelData.verdict === "aprovou" ? Theme.ok
                             : modelData.verdict === "rejeitou" || modelData.verdict === "voto ilegível" ? Theme.warning
                             : Theme.link
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
                UiText { text: "QUADRO DA DEMANDA"; font.pixelSize: 13; font.letterSpacing: 4; color: Theme.textMuted }
                UiText {
                    visible: (root.s.board || []).length === 0
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: "As respostas de cada IA aparecem aqui."
                    color: Theme.textDim
                }
                ListView {
                    objectName: "boardList"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 10
                    model: root.s.board || []
                    delegate: Rectangle {
                        required property var modelData
                        width: ListView.view.width
                        implicitHeight: boardColumn.implicitHeight + 16
                        radius: 10
                        color: Qt.rgba(0.04, 0.03, 0.08, 0.55)
                        border.color: Theme.border
                        ColumnLayout {
                            id: boardColumn
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 4
                            UiText {
                                Layout.fillWidth: true
                                text: modelData.ia + " · " + modelData.label
                                      + (modelData.verdict ? " · " + modelData.verdict : "")
                                font.bold: true
                                font.pixelSize: 13
                            }
                            Image {
                                visible: modelData.image === true
                                Layout.preferredWidth: 120
                                Layout.preferredHeight: visible ? 120 : 0
                                fillMode: Image.PreserveAspectFit
                                horizontalAlignment: Image.AlignLeft
                                sourceSize.width: 160
                                source: modelData.imageUrl || ""
                                cache: false
                                asynchronous: true
                                Accessible.role: Accessible.Graphic
                                Accessible.name: "Imagem de " + modelData.ia
                            }
                            UiText {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                maximumLineCount: 4
                                text: modelData.excerpt
                                color: Theme.textMuted
                                font.pixelSize: 13
                            }
                            UiText {
                                visible: (modelData.notes || "") !== ""
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                maximumLineCount: 3
                                text: "Observações: " + (modelData.notes || "")
                                color: Theme.link
                                font.pixelSize: 12
                            }
                            UiText {
                                visible: (modelData.problem || "") !== ""
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                text: modelData.problem || ""
                                color: Theme.warning
                                font.pixelSize: 12
                            }
                        }
                    }
                }
            }
        }
    }

    // ================= stages =================
    Component {
        id: startStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 12
                UiText { text: "Qual é a demanda?"; font.pixelSize: 20; font.bold: true }
                TextBox {
                    id: demandBox
                    objectName: "demandInput"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 120
                    accessibleName: "Demanda"
                    placeholder: "Ex.: Criar um post de Blog sobre organização, com imagem, revisado pelo time."
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    PButton { objectName: "attachDemand"; implicitHeight: 34; label: "Anexar arquivos"; onClicked: flow.attachFiles() }
                    Repeater {
                        model: root.s.attachments || []
                        delegate: Chip { required property string modelData; label: modelData + "  ✕"; hint: "Tirar o anexo"; onClicked: flow.removeAttachment(modelData) }
                    }
                }
                UiText { text: "Quem será o CEO?"; font.pixelSize: 16; font.bold: true }
                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    Repeater {
                        model: root.s.ceoOptions || []
                        delegate: Rectangle {
                            required property var modelData
                            readonly property bool chosen: modelData.id === root.s.selectedCeo
                            objectName: "ceo-" + modelData.id
                            implicitWidth: ceoRow.implicitWidth + 28
                            implicitHeight: 40
                            radius: 20
                            color: chosen ? "#5b21b6" : Qt.rgba(0.55, 0.36, 0.96, 0.08)
                            border.color: chosen ? Theme.link : Theme.border
                            activeFocusOnTab: true
                            Accessible.role: Accessible.RadioButton
                            Accessible.name: modelData.name + (modelData.recommended ? " (sugerido)" : "")
                            Accessible.checked: chosen
                            function activate() { flow.chooseCeo(modelData.id) }
                            Keys.onReturnPressed: activate()
                            Keys.onEnterPressed: activate()
                            Keys.onSpacePressed: activate()
                            Accessible.onPressAction: activate()
                            FocusRing { ringRadius: 20 }
                            RowLayout {
                                id: ceoRow
                                anchors.centerIn: parent
                                spacing: 8
                                UiText { text: modelData.name; font.bold: chosen }
                                SoonPill { visible: modelData.recommended; label: "Sugerido" }
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: parent.activate()
                            }
                        }
                    }
                }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: root.s.ceoProblem ? Theme.warning : Theme.textMuted
                    text: {
                        if (root.s.ceoProblem) return root.s.ceoProblem
                        var options = root.s.ceoOptions || []
                        for (var i = 0; i < options.length; i++)
                            if (options[i].id === root.s.selectedCeo && options[i].reason)
                                return options[i].name + ": " + options[i].reason
                        return root.s.selectedCeo ? "" : "O Pluribus sugere, mas quem escolhe é você."
                    }
                }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textDim
                    text: !root.s.memoryConfigured
                          ? "Memória não escolhida: o CEO trabalha só com a demanda."
                          : root.s.shareableCount > 0
                            ? root.s.shareableCount + " arquivo(s) do cérebro podem ajudar. " + (root.s.brainOpen ? "A leitura está liberada." : "Os de áreas livres vão direto; os \"Com confirmação\" esperam você.")
                            : "Nenhuma área da memória está liberada: o CEO trabalha só com a demanda. Classifique as áreas em Configurações."
                }
                UiText {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textDim; font.pixelSize: 12
                    text: root.s.canAutomate === true
                          ? "Sozinhas: " + (root.s.automaticTeam || []).join(", ") + ". Usa o limite dos seus planos."
                          : "Para o time trabalhar sozinho, instale uma IA de linha de comando (veja em Inteligências)."
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: root.s.canAutomate === true && (root.s.byHandTeam || []).length > 0
                    UiText { height: 32; verticalAlignment: Text.AlignVCenter; text: "Pelo app, com você levando e trazendo:"; color: Theme.textDim; font.pixelSize: 12 }
                    Repeater {
                        model: root.s.byHandTeam || []
                        delegate: Chip {
                            required property var modelData
                            objectName: "byHand-" + modelData.id
                            label: modelData.name + (modelData.chosen ? "  ✓" : "")
                            chosen: modelData.chosen
                            hint: modelData.chosen ? "Está no time desta demanda" : "Fora desta demanda"
                            onClicked: flow.toggleByHand(modelData.id)
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    PButton {
                        objectName: "startAutomaticButton"
                        visible: root.s.canAutomate === true
                        primary: true
                        label: "Começar"
                        enabled: demandBox.text.trim().length > 0
                        onClicked: flow.startAutomatic(demandBox.text)
                    }
                    PButton {
                        objectName: "startButton"
                        primary: root.s.canAutomate !== true
                        label: root.s.canAutomate === true ? "Fazer pelos apps (copiar e colar)" : "Entregar ao CEO"
                        enabled: demandBox.text.trim().length > 0 && (root.s.selectedCeo || "") !== ""
                        onClicked: flow.startDemand(demandBox.text)
                    }
                }
            }
        }
    }

    Component {
        id: runningStage
        Panel {
            glow: true
            ColumnLayout {
                id: running
                readonly property var p: flow ? flow.progress : ({})
                property bool showRequest: false
                anchors.fill: parent
                spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    Avatar { Layout.preferredWidth: 84; Layout.preferredHeight: 84; phase: "thinking"; animate: flow ? !flow.reduceMotion && root.visible : false }
                    ColumnLayout {
                        Layout.fillWidth: true
                        UiText { objectName: "runningTitle"; Layout.fillWidth: true; text: (root.pkg.ia || "") + " está trabalhando"; font.pixelSize: 20; font.bold: true }
                        UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; maximumLineCount: 3; text: root.pkg.title || ""; color: Theme.textMuted }
                    }
                    PButton { objectName: "pauseAutomatic"; label: "Pausar"; onClicked: flow.pauseAutomatic() }
                }
                UiText { objectName: "runningStatus"; Layout.fillWidth: true; color: Theme.ok; font.bold: true; text: running.p.status || "" }
                UiText { objectName: "runningSlow"; visible: running.p.slow === true; Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.warning; font.pixelSize: 13
                         text: "Etapas longas podem levar vários minutos. Se preferir, pause: a demanda fica guardada e dá para continuar depois." }
                UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textDim; font.pixelSize: 13
                         text: "Pode sair desta tela ou usar o assistente: o trabalho continua. O que cada IA entrega aparece ao lado." }
                UiText { visible: (root.pkg.files || []).length > 0; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: Theme.textMuted; font.pixelSize: 13
                         text: "Recebeu do cérebro: " + (root.pkg.files || []).map(f => f.title).join(", ") }
                RowLayout {
                    Layout.fillWidth: true
                    UiText { Layout.fillWidth: true; text: running.showRequest ? "Pedido" : "Conversa do time"; font.bold: true }
                    PButton { objectName: "toggleRequest"; implicitHeight: 30; label: running.showRequest ? "Ver a conversa" : "Ver o pedido"; onClicked: running.showRequest = !running.showRequest }
                }
                TextBox { objectName: "runningText"; visible: running.showRequest; Layout.fillWidth: true; Layout.fillHeight: true; readOnly: true; accessibleName: "Pedido em andamento"; text: root.pkg.text || "" }
                TeamChat {
                    objectName: "runningChat"
                    visible: !running.showRequest
                    Layout.fillWidth: true; Layout.fillHeight: true
                    messages: flow ? flow.teamMessages : []
                    live: flow ? flow.teamLive : []
                }
            }
        }
    }

    Component {
        id: packageStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText {
                    Layout.fillWidth: true
                    text: "Pedido para " + (root.pkg.ia || "")
                    font.pixelSize: 20
                    font.bold: true
                }
                UiText { Layout.fillWidth: true; text: root.pkg.title || ""; color: Theme.textMuted }
                Rectangle {  // plan problems (correction request)
                    Layout.fillWidth: true
                    visible: (root.s.planErrors || []).length > 0
                    implicitHeight: planErrorsColumn.implicitHeight + 20
                    radius: 10
                    color: Qt.rgba(0.98, 0.75, 0.14, 0.10)
                    border.color: Theme.warning
                    ColumnLayout {
                        id: planErrorsColumn
                        anchors.fill: parent
                        anchors.margins: 10
                        UiText { text: "O plano anterior não pôde ser usado:"; color: Theme.warning; font.bold: true }
                        Repeater {
                            model: root.s.planErrors || []
                            delegate: UiText {
                                required property var modelData
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                text: "• " + modelData
                            }
                        }
                        PButton {
                            objectName: "freshPlanButton"
                            label: "Usar o pedido completo (conversa nova com o CEO)"
                            onClicked: flow.requestFreshPlan()
                        }
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: (root.pkg.files || []).length > 0
                    UiText { text: "Arquivos da memória:"; color: Theme.textMuted }
                    Repeater {
                        model: root.pkg.files || []
                        delegate: SoonPill {
                            required property var modelData
                            label: modelData.title + " · " + modelData.level
                        }
                    }
                }
                Rectangle {  // sensitive data
                    Layout.fillWidth: true
                    visible: (root.pkg.findings || []).length > 0
                    implicitHeight: findingsColumn.implicitHeight + 20
                    radius: 10
                    color: Qt.rgba(0.98, 0.75, 0.14, 0.10)
                    border.color: Theme.warning
                    ColumnLayout {
                        id: findingsColumn
                        anchors.fill: parent
                        anchors.margins: 10
                        UiText { text: "Isto é seu e vai junto para as IAs. Pode?"; color: Theme.warning; font.bold: true }
                        UiText { Layout.fillWidth: true; wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.textMuted
                                 text: "Veio do que você escreveu ou dos seus arquivos. Só pergunto uma vez por demanda. Se for público ou inventado, pode confirmar. Se for de outra pessoa ou particular, volte e tire do pedido." }
                        Repeater {
                            model: (root.pkg.findings || []).slice(0, 8)
                            delegate: UiText {
                                required property var modelData
                                textFormat: Text.PlainText
                                text: "• " + modelData.kind + ": " + modelData.value
                            }
                        }
                        UiText { visible: (root.pkg.findings || []).length > 8; color: Theme.textMuted; text: "e mais " + ((root.pkg.findings || []).length - 8) }
                        CheckBox {
                            id: ackBox
                            objectName: "ackSensitive"
                            text: "Pode enviar às IAs, nesta demanda"
                            Accessible.name: text
                            indicator: Rectangle {
                                x: ackBox.leftPadding
                                y: (ackBox.height - height) / 2
                                width: 22; height: 22; radius: 6
                                color: ackBox.checked ? "#6d28d9" : "transparent"
                                border.color: ackBox.activeFocus ? Theme.link : Theme.warning
                                border.width: 2
                                UiText {
                                    anchors.centerIn: parent
                                    visible: ackBox.checked
                                    text: "\u2713"
                                    font.bold: true
                                }
                            }
                            contentItem: UiText { text: ackBox.text; leftPadding: ackBox.indicator.width + 8 }
                        }
                    }
                }
                TextBox {
                    objectName: "packagePreview"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 120
                    readOnly: true
                    accessibleName: "Texto do pedido"
                    text: root.pkg.text || ""
                }
                UiText {
                    Layout.fillWidth: true
                    text: (root.pkg.chars || 0) + " caracteres · " + (root.pkg.words || 0) + " palavras · nada sai sem a sua aprovação"
                    color: Theme.textDim
                }
                Flow {   // wraps in a small window
                    Layout.fillWidth: true
                    spacing: 10
                    layoutDirection: Qt.RightToLeft
                    PButton {
                        objectName: "approveButton"
                        primary: true
                        label: root.s.sendsAlone ? "Aprovar e enviar para " + (root.pkg.ia || "") : root.s.useExtension ? "Aprovar e liberar para o " + (root.pkg.ia || "")
                                                   : "Aprovar, copiar e abrir " + (root.pkg.ia || "")
                        enabled: (root.pkg.findings || []).length === 0 || ackBox.checked
                        onClicked: flow.approveAndSend((root.pkg.findings || []).length > 0 && ackBox.checked)
                    }
                    PButton { objectName: "passOnButton"; visible: root.s.canPassOn === true; label: "Passar para outra IA"; onClicked: flow.passOn() }
                    PButton { objectName: "skipImageButton"; visible: root.s.canSkipImage === true; label: "Seguir sem imagem"; onClicked: flow.skipImage() }
                }
            }
        }
    }

    Component {
        id: waitingStage
        Panel {
            id: waitingView
            readonly property bool image: root.s.isImage === true && root.s.viaExtension !== true
            property bool asText: false
            glow: true
            DropArea {      // the downloaded image, dragged from the folder
                anchors.fill: parent
                enabled: root.pkg.isStep === true && root.s.viaExtension !== true
                onDropped: (drop) => { if (drop.hasUrls) { drop.accept(); flow.takeImageFile(drop.urls[0].toString()) } }
            }
            ColumnLayout {
                anchors.fill: parent
                spacing: 12
                RowLayout {
                    spacing: 12
                    Rectangle {
                        width: 14; height: 14; radius: 7
                        color: Theme.blue
                        SequentialAnimation on opacity {  // gentle pulse while waiting
                            running: true
                            loops: Animation.Infinite
                            NumberAnimation { to: 0.3; duration: 700 }
                            NumberAnimation { to: 1.0; duration: 700 }
                        }
                    }
                    UiText {
                        text: "Aguardando a resposta de " + (root.pkg.ia || "")
                        font.pixelSize: 20
                        font.bold: true
                    }
                }
                UiText {
                    objectName: "instruction"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: root.s.instruction || ""
                    font.pixelSize: 16
                }
                UiText {  // only what the bridge saw: the extension called and took the request
                    objectName: "extensionStatus"
                    visible: root.s.viaExtension === true
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: root.s.extensionTaken ? Theme.blue : Theme.textMuted
                    font.bold: root.s.extensionTaken === true
                    text: root.s.extensionTaken ? "O " + (root.pkg.ia || "") + " pegou o pedido. Falta a resposta."
                                                : "O " + (root.pkg.ia || "") + " ainda não pegou o pedido."
                }
                Flow {  // images that go with this request: the user pastes them in the same message
                    Layout.fillWidth: true
                    spacing: 12
                    visible: (root.pkg.images || []).length > 0 && root.s.viaExtension !== true
                    Repeater {
                        model: root.pkg.images || []
                        delegate: Rectangle {
                            required property var modelData
                            width: 260
                            height: attachColumn.implicitHeight + 16
                            radius: 12
                            color: Qt.rgba(0.04, 0.03, 0.08, 0.55)
                            border.color: Theme.borderHi
                            ColumnLayout {
                                id: attachColumn
                                anchors.fill: parent
                                anchors.margins: 8
                                spacing: 8
                                Image {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 140
                                    fillMode: Image.PreserveAspectFit
                                    sourceSize.width: 280
                                    source: modelData.url
                                    cache: false
                                    asynchronous: true
                                    Accessible.role: Accessible.Graphic
                                    Accessible.name: "Imagem: " + modelData.label
                                }
                                PButton {
                                    objectName: "copyImage-" + modelData.step
                                    Layout.fillWidth: true
                                    primary: true
                                    label: "Copiar a " + modelData.label
                                    onClicked: flow.copyAttachedImage(modelData.step)
                                }
                            }
                        }
                    }
                }
                UiText {
                    objectName: "downloadedNote"
                    visible: waitingView.image
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textMuted
                    text: (root.s.downloaded || "") !== "" ? "Chegou uma imagem nova em Downloads: " + root.s.downloaded + ". É esta?"
                          : "O jeito mais garantido é baixar a imagem: assim que ela chegar em Downloads, eu pego sozinho."
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    PButton { objectName: "useDownloadedButton"; visible: (root.s.downloaded || "") !== ""; primary: true; label: "Usar esta imagem"; onClicked: flow.useDownloaded() }
                    PButton { objectName: "passOnWaitingButton"; visible: root.s.canPassOn === true; primary: root.s.passOnAlone === true && (root.s.downloaded || "") === ""
                              label: root.s.passOnTo ? (root.s.passOnAlone === true ? "Pedir ao " : "Levar ao app do ") + root.s.passOnTo : "Seguir sem esta IA"; onClicked: flow.passOn() }
                    PButton {
                        objectName: "copyAgainButton"
                        visible: root.s.viaExtension !== true
                        label: "Copiar o pedido de novo"
                        onClicked: flow.copyAgain()
                    }
                    PButton {  // plan B when the extension does not work
                        objectName: "useAssistedButton"
                        visible: root.s.viaExtension === true
                        label: "Usar a entrega assistida"
                        onClicked: flow.useAssistedInstead()
                    }
                    PMenuButton {   // when the image did not arrive by itself
                        objectName: "imageOptions"
                        visible: root.pkg.isStep === true && root.s.viaExtension !== true
                        title: waitingView.image ? "Trazer de outro jeito" : "A resposta é uma imagem"
                        items: [{key: "paste", label: "Colar a imagem que copiei"}, {key: "file", label: "Escolher o arquivo"}]
                               .concat(waitingView.image ? [{key: "text", label: "A IA respondeu com texto"}] : [])
                        onPicked: (key) => { if (key === "paste") flow.useCopiedImage(); else if (key === "file") flow.chooseImage(); else waitingView.asText = true }
                    }
                    PButton { objectName: "skipImageWaitingButton"; visible: root.s.canSkipImage === true; label: "Seguir sem imagem"; onClicked: flow.skipImage() }
                }
                Rectangle { visible: manualBox.visible; Layout.fillWidth: true; height: 1; color: Theme.border }
                UiText {
                    visible: manualBox.visible
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textMuted
                    text: "Se a resposta não chegar sozinha, cole aqui:"
                }
                TextBox {
                    id: manualBox
                    objectName: "manualAnswer"
                    visible: !waitingView.image || waitingView.asText
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 100
                    accessibleName: "Resposta colada manualmente"
                    placeholder: "Cole a resposta da IA com Ctrl+V"
                }
                PButton {
                    objectName: "manualButton"
                    visible: manualBox.visible
                    label: "Usar esta resposta"
                    enabled: manualBox.text.trim().length > 0
                    onClicked: flow.submitManual(manualBox.text)
                }
                Item { visible: !manualBox.visible; Layout.fillHeight: true }
            }
        }
    }

    Component {
        id: planStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText { text: "Plano do CEO (" + ((root.s.plan || {}).ceo || "") + ")"; font.pixelSize: 20; font.bold: true }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: (root.s.plan || {}).summary || ""
                    color: Theme.textMuted
                }
                ScrollView {
                    id: planScroll
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    ColumnLayout {
                        width: planScroll.availableWidth
                        spacing: 10
                        Repeater {
                            model: (root.s.plan || {}).steps || []
                            delegate: Rectangle {
                                id: stepCard
                                required property var modelData
                                Layout.fillWidth: true
                                implicitHeight: stepColumn.implicitHeight + 20
                                radius: 12
                                color: Qt.rgba(0.04, 0.03, 0.08, 0.55)
                                border.color: modelData.isFinal ? Theme.borderHi : Theme.border
                                ColumnLayout {
                                    id: stepColumn
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 6
                                    UiText {
                                        Layout.fillWidth: true
                                        text: "Etapa " + stepCard.modelData.number + " · " + stepCard.modelData.kind
                                              + " · " + stepCard.modelData.ia
                                              + (stepCard.modelData.isFinal ? " · gera a entrega final" : "")
                                        font.bold: true
                                    }
                                    UiText {
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        elide: Text.ElideNone
                                        text: stepCard.modelData.task
                                    }
                                    UiText {
                                        visible: stepCard.modelData.uses.length > 0
                                        Layout.fillWidth: true
                                        text: "Recebe o resultado de: " + stepCard.modelData.uses.join(", ")
                                        color: Theme.textMuted
                                    }
                                    Repeater {
                                        model: stepCard.modelData.files
                                        delegate: RowLayout {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            spacing: 8
                                            UiText {
                                                Layout.fillWidth: true
                                                text: modelData.title + " · " + modelData.area + " · " + modelData.level
                                                      + (modelData.status === "aguardando" ? " · aguarda sua decisão" : "")
                                                color: modelData.status === "aguardando" ? Theme.warning : Theme.text
                                            }
                                            PButton {
                                                visible: modelData.status === "aguardando"
                                                objectName: "include-" + stepCard.modelData.id + "-" + modelData.path
                                                label: "Incluir"
                                                onClicked: flow.confirmFile(stepCard.modelData.id, modelData.path)
                                            }
                                            PButton {
                                                objectName: "remove-" + stepCard.modelData.id + "-" + modelData.path
                                                label: "Retirar"
                                                onClicked: flow.removeFile(stepCard.modelData.id, modelData.path)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Repeater {
                            model: (root.s.plan || {}).warnings || []
                            delegate: UiText {
                                required property var modelData
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                text: "Ficou de fora: " + modelData
                                color: Theme.warning
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    UiText {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        elide: Text.ElideNone
                        text: "Discussão final: " + (((root.s.plan || {}).reviewers) || []).join(", ")
                              + ((root.s.plan || {}).canStart ? "" : " · decida os arquivos que aguardam")
                        color: Theme.textMuted
                    }
                    PButton {
                        objectName: "startExecutionButton"
                        primary: true
                        label: "Aprovar o plano e começar"
                        enabled: (root.s.plan || {}).canStart === true
                        onClicked: flow.startExecution()
                    }
                }
            }
        }
    }

    Component {
        id: blockedStage
        Panel {
            ColumnLayout {
                anchors.fill: parent
                spacing: 12
                UiText { text: "Uma etapa não pôde ser preparada"; font.pixelSize: 20; font.bold: true }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    text: root.s.blockedFile ? "O arquivo " + root.s.blockedFile.path + " não pôde ser lido. "
                                               + "O pedido nunca é montado sem ele em silêncio." : ""
                }
                PButton {
                    objectName: "removeBlockedButton"
                    visible: root.s.blockedFile !== null && root.s.blockedFile !== undefined
                    label: "Retirar o arquivo e seguir"
                    onClicked: flow.removeBlockedFile()
                }
                Item { Layout.fillHeight: true }
            }
        }
    }

    Component {
        id: finalStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 12
                RowLayout {
                    spacing: 12
                    UiText { text: "Entrega final"; font.pixelSize: 20; font.bold: true }
                    Rectangle {
                        objectName: "consensusBadge"
                        implicitWidth: badgeText.implicitWidth + 20
                        implicitHeight: 26
                        radius: 13
                        readonly property bool good: (root.s.final || {}).consensus === true
                                                     || (root.s.final || {}).closedByUser === true
                        color: good ? Qt.rgba(0.20, 0.83, 0.60, 0.15) : Qt.rgba(0.98, 0.75, 0.14, 0.15)
                        border.color: good ? Theme.ok : Theme.warning
                        UiText {
                            id: badgeText
                            anchors.centerIn: parent
                            text: (root.s.final || {}).consensus
                                  ? "Consenso em " + (root.s.final || {}).rounds + " rodada(s)"
                                  : (root.s.final || {}).edited ? "Editada por você"
                                  : (root.s.final || {}).closedByUser ? "Aprovada por você"
                                  : "Sem consenso: a decisão é sua"
                            color: parent.good ? Theme.ok : Theme.warning
                        }
                    }
                }
                Rectangle {     // no consensus: what is still open, so the user can decide
                    objectName: "stillOpen"
                    visible: ((root.s.final || {}).open || []).length > 0 && finalView.mode === ""
                    Layout.fillWidth: true
                    implicitHeight: openColumn.implicitHeight + 20
                    radius: 12
                    color: Qt.rgba(0.98, 0.75, 0.14, 0.08)
                    border.color: Qt.rgba(0.98, 0.75, 0.14, 0.4)
                    ColumnLayout {
                        id: openColumn
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 4
                        UiText { text: "O que ficou em aberto"; font.bold: true; color: Theme.warning }
                        Repeater {
                            model: (root.s.final || {}).open || []
                            UiText { required property var modelData; Layout.fillWidth: true; wrapMode: Text.WordWrap; maximumLineCount: 3; textFormat: Text.PlainText
                                     text: modelData.ia + ": " + modelData.text; font.pixelSize: 14 }
                        }
                    }
                }
                RowLayout {  // two views of the same delivery
                    visible: finalView.mode === ""
                    spacing: 8
                    PButton { objectName: "runPageButton"; visible: finalView.isPage; primary: true; label: "▶  Ver rodando"; onClicked: flow.runPage() }
                    PButton { objectName: "savePageButton"; visible: finalView.isPage; label: (root.s.final || {}).siteFiles > 1 ? "Salvar site" : "Salvar página (.html)"; onClicked: flow.savePage() }
                    PButton {
                        objectName: "previewTab"
                        visible: !finalView.isPage
                        primary: finalView.preview && !finalView.spending
                        label: "Prévia do post"
                        onClicked: { finalView.preview = true; finalView.spending = false }
                    }
                    PButton {
                        objectName: "textTab"
                        visible: !finalView.isPage
                        primary: !finalView.preview && !finalView.spending
                        label: "Só o texto"
                        onClicked: { finalView.preview = false; finalView.spending = false }
                    }
                    PButton {
                        objectName: "spendingTab"
                        visible: finalView.usage !== null
                        primary: finalView.spending
                        label: finalView.spending && finalView.isPage ? "Voltar à entrega" : "Gasto de tokens"
                        onClicked: finalView.spending = !finalView.isPage || !finalView.spending
                    }
                    Item { Layout.fillWidth: true }
                    UiText {
                        text: ((root.s.final || {}).artifact || "").length + " caracteres"
                        color: Theme.textDim
                    }
                }
                Item {
                    id: finalView
                    readonly property bool isPage: (root.s.final || {}).page === true
                    readonly property var usage: (root.s.final || {}).usage || null
                    property bool preview: !isPage
                    property bool spending: false
                    property string mode: ""        // "edit" or "discuss": one thing at a time
                    Layout.fillWidth: true
                    Layout.fillHeight: true

                    ColumnLayout {      // the user's own hand on the delivery
                        anchors.fill: parent
                        visible: finalView.mode === "edit"
                        spacing: 10
                        UiText { text: finalView.isPage ? "Este é o código da página. Mude o que quiser." : "Mude o que quiser. A sua versão passa a ser a final."; color: Theme.textMuted }
                        TextBox { id: editBox; objectName: "editBox"; Layout.fillWidth: true; Layout.fillHeight: true; accessibleName: "Editar a entrega" }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 10
                            PButton { objectName: "saveEditButton"; primary: true; enabled: editBox.text.trim().length > 0; label: "Salvar a minha versão"
                                      onClicked: { finalView.mode = ""; flow.editFinal(editBox.text) } }
                            PButton { objectName: "cancelEditButton"; label: "Cancelar"; onClicked: finalView.mode = "" }
                        }
                    }
                    ColumnLayout {      // back to the team
                        anchors.fill: parent
                        visible: finalView.mode === "discuss"
                        spacing: 10
                        UiText { text: "O que precisa mudar?"; font.pixelSize: 17; font.bold: true }
                        UiText {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            elide: Text.ElideNone
                            color: Theme.textMuted
                            text: (root.s.final || {}).edited ? "Se deixar vazio, o time avalia a versão que você editou."
                                  : ((root.s.final || {}).open || []).length > 0 ? "Se deixar vazio, o autor ajusta o que ficou em aberto e o time avalia de novo."
                                  : "O autor ajusta e o time avalia de novo. A sua palavra vale mais que a deles."
                        }
                        TextBox { id: wishBox; objectName: "wishBox"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.maximumHeight: 260; accessibleName: "O que precisa mudar"
                                  placeholder: "Ex.: deixe o título mais curto e troque o azul por verde." }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 10
                            PButton { objectName: "reopenButton"; primary: true; label: "Voltar para a discussão"
                                      enabled: wishBox.text.trim().length > 0 || (root.s.final || {}).edited === true || ((root.s.final || {}).open || []).length > 0
                                      onClicked: { finalView.mode = ""; flow.reopenDiscussion(wishBox.text) } }
                            Repeater {
                                model: (root.s.final || {}).drawers || []
                                PButton { required property var modelData; objectName: "redraw-" + modelData.id
                                          enabled: (root.s.final || {}).drawing !== true
                                          label: ((root.s.final || {}).images > 0 ? "Só refazer a imagem, com o " : "Só gerar uma imagem, com o ") + modelData.name
                                          onClicked: { finalView.mode = ""; flow.redrawImage(modelData.id, wishBox.text) } }
                            }
                            PButton { objectName: "cancelDiscussButton"; label: "Cancelar"; onClicked: finalView.mode = "" }
                        }
                        Item { Layout.fillHeight: true }
                    }

                    ScrollView {       // where the tokens went, and how to spend less
                        id: spendingView
                        objectName: "spendingView"
                        anchors.fill: parent
                        visible: finalView.spending && finalView.mode === ""
                        clip: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: spendingView.availableWidth - 12
                            spacing: 10
                            readonly property var u: finalView.usage || ({})
                            id: spendingColumn
                            Rectangle {
                                visible: spendingColumn.u.advising === true || (spendingColumn.u.advice || "") !== "" || (spendingColumn.u.problem || "") !== ""
                                Layout.fillWidth: true
                                implicitHeight: adviceColumn.implicitHeight + 28
                                radius: 12
                                color: Qt.rgba(0.43, 0.16, 0.85, 0.16)
                                border.color: Theme.borderHi
                                ColumnLayout {
                                    id: adviceColumn
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                    spacing: 8
                                    UiText { text: "Como gastar menos, segundo o CEO"; font.bold: true }
                                    UiText {
                                        objectName: "adviceText"
                                        Layout.fillWidth: true
                                        wrapMode: Text.Wrap
                                        elide: Text.ElideNone
                                        textFormat: Text.PlainText
                                        text: spendingColumn.u.advising ? "Analisando o gasto…" : spendingColumn.u.problem || spendingColumn.u.advice || ""
                                    }
                                    UiText {
                                        visible: (spendingColumn.u.lean || "") !== "" && !spendingColumn.u.advising
                                        Layout.fillWidth: true
                                        wrapMode: Text.Wrap
                                        elide: Text.ElideNone
                                        textFormat: Text.PlainText
                                        color: Theme.textMuted
                                        text: "Pedido mais econômico: " + (spendingColumn.u.lean || "")
                                    }
                                    RowLayout {
                                        spacing: 10
                                        PButton { objectName: "useLeanButton"; visible: (spendingColumn.u.lean || "") !== "" && !spendingColumn.u.advising; label: "Copiar este pedido"; onClicked: flow.useLeanRequest() }
                                        UiText { visible: (spendingColumn.u.adviceCost || "") !== ""; color: Theme.textDim; font.pixelSize: 12; text: "A análise gastou " + spendingColumn.u.adviceCost + " tokens." }
                                    }
                                }
                            }
                            Repeater {
                                model: spendingColumn.u.steps || []
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 12
                                    UiText { Layout.preferredWidth: 170; text: modelData.label; font.pixelSize: 14 }
                                    UiText { Layout.preferredWidth: 90; text: modelData.ia; color: Theme.textMuted; font.pixelSize: 14 }
                                    Rectangle {
                                        Layout.fillWidth: true
                                        implicitHeight: 8
                                        radius: 4
                                        color: Qt.rgba(1, 1, 1, 0.06)
                                        Rectangle { height: parent.height; radius: 4; width: parent.width * modelData.share; color: modelData.failed ? Theme.warning : Theme.violet }
                                    }
                                    UiText { Layout.preferredWidth: 150; horizontalAlignment: Text.AlignRight; font.pixelSize: 14
                                             text: modelData.tokens + (modelData.failed ? " (perdida)" : "") }
                                }
                            }
                        }
                    }

                    TextBox {
                        objectName: "finalText"
                        anchors.fill: parent
                        visible: !finalView.preview && !finalView.spending && finalView.mode === ""
                        readOnly: true
                        accessibleName: "Entrega final"
                        text: (root.s.final || {}).artifact || ""
                    }

                    PostPreview {
                        objectName: "postPreview"
                        anchors.fill: parent
                        visible: finalView.preview && !finalView.spending && finalView.mode === ""
                        text: (root.s.final || {}).artifact || ""
                        images: (root.s.final || {}).imageList || []
                    }
                }
                RowLayout {
                    visible: finalView.usage !== null && finalView.mode === ""
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        UiText {
                            objectName: "usageTotal"
                            Layout.fillWidth: true
                            font.bold: true
                            text: finalView.usage === null ? "" : "Gasto: " + finalView.usage.total + " tokens · "
                                  + finalView.usage.byIa.map(function (one) { return one.name + " " + one.tokens }).join(" · ")
                        }
                        UiText {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            elide: Text.ElideNone
                            color: Theme.textDim
                            font.pixelSize: 12
                            text: finalView.usage === null ? "" : finalView.usage.notes
                        }
                    }
                    PButton {
                        objectName: "optimizeButton"
                        visible: finalView.usage !== null && finalView.usage.advice === ""
                        enabled: finalView.usage !== null && finalView.usage.canAdvise
                        label: finalView.usage !== null && finalView.usage.advising ? "Analisando…" : "Gostaria de saber como otimizar?"
                        onClicked: { finalView.spending = true; flow.optimize() }
                    }
                }
                UiText {
                    visible: finalView.preview && !finalView.spending && finalView.mode === ""
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textDim
                    font.pixelSize: 13
                    text: "Prévia aproximada: cada rede mostra só as primeiras linhas antes do \"ver mais\" e pode cortar a imagem do seu jeito."
                }
                Flow {  // wraps to a second line when the panel is narrow (never widens it)
                    visible: finalView.mode === ""
                    Layout.fillWidth: true
                    spacing: 10
                    PButton { objectName: "keepFinalButton"; visible: root.s.canKeep === true; primary: true; label: "Salvar no cérebro"; onClicked: flow.keepFinal() }
                    PButton {
                        objectName: "copyFinalButton"
                        primary: root.s.canKeep !== true
                        label: finalView.isPage ? "Copiar" : "Copiar o texto"
                        onClicked: flow.copyFinal()
                    }
                    PButton { objectName: "editFinalButton"; label: "Editar"; onClicked: { editBox.text = flow.finalText(); finalView.mode = "edit" } }
                    PButton { objectName: "discussButton"; label: "Voltar para a discussão"; onClicked: { wishBox.text = ""; finalView.mode = "discuss" } }
                    Repeater {
                        model: (root.s.final || {}).images || 0
                        delegate: PMenuButton {
                            required property int index
                            objectName: "image" + (index + 1)
                            title: (root.s.final || {}).images > 1 ? "Imagem " + (index + 1) : "Imagem"
                            items: [{key: "copy", label: "Copiar a imagem"}, {key: "paste", label: "Trocar pela que copiei"}, {key: "file", label: "Trocar por um arquivo"},
                                    {key: "more", label: "Juntar outra, de um arquivo"}, {key: "drop", label: "Tirar a imagem"}]
                            onPicked: (key) => {
                                if (key === "copy") flow.copyImage(index)
                                else if (key === "paste") flow.swapForCopied(index)
                                else if (key === "file") flow.swapForFile(index)
                                else if (key === "more") flow.chooseImage()
                                else flow.dropImage(index)
                            }
                        }
                    }
                    PMenuButton {
                        objectName: "addImage"
                        visible: ((root.s.final || {}).images || 0) === 0
                        title: "Pôr uma imagem"
                        items: [{key: "paste", label: "Colar a que copiei"}, {key: "file", label: "Escolher um arquivo"}]
                               .concat(((root.s.final || {}).drawers || []).map(function (one) { return {key: one.id, label: "Gerar com o " + one.name} }))
                        onPicked: (key) => { if (key === "paste") flow.addCopiedImage(); else if (key === "file") flow.chooseImage(); else flow.redrawImage(key, "") }
                    }
                    PMenuButton {
                        objectName: "moreFinal"
                        visible: items.length > 0
                        title: "Mais"
                        items: ((root.s.final || {}).canContinue === true ? [{key: "terminal", label: "Continuar no terminal"}] : [])
                               .concat((root.s.final || {}).savedNote === "" && (root.s.final || {}).canSaveNote === true ? [{key: "note", label: "Guardar o registro completo"}] : [])
                        onPicked: (key) => key === "terminal" ? flow.continueInTerminal() : flow.prepareNote()
                    }
                    UiText {
                        visible: (root.s.final || {}).savedNote !== ""
                        height: 40
                        verticalAlignment: Text.AlignVCenter
                        text: "Guardada na Inbox"
                        color: Theme.ok
                    }
                    UiText {
                        height: 40
                        verticalAlignment: Text.AlignVCenter
                        text: "Publicar continua sendo com você."
                        color: Theme.textDim
                    }
                }
            }
        }
    }

    Component {
        id: currentStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 12
                UiText {
                    text: "Versão atual · rodada " + ((root.s.current || {}).round || "")
                    font.pixelSize: 20
                    font.bold: true
                }
                PButton { objectName: "runCurrentPageButton"; visible: (root.s.current || {}).page === true; primary: true; label: "▶  Ver rodando"; onClicked: flow.runPage() }
                PostPreview {
                    objectName: "currentPreview"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    caption: "Prévia · em discussão"
                    text: (root.s.current || {}).artifact || ""
                    images: (root.s.current || {}).imageList || []
                }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textDim
                    font.pixelSize: 13
                    text: "É a versão que o time está avaliando agora. O pedido em andamento continua esperando."
                }
            }
        }
    }

    Component {
        id: noteStage
        Panel {
            glow: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                UiText { text: "Nota para o cérebro"; font.pixelSize: 20; font.bold: true }
                UiText {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.textMuted
                    text: "Edite à vontade. Ao guardar, o Pluribus cria um arquivo novo em " + ((root.s.note || ({})).path || "")
                          + ((root.s.final || {}).images > 0
                             ? ", e as imagens que continuarem na nota viram arquivos novos ao lado dela" : "")
                          + ". Nenhum arquivo existente é alterado, e nada sai do seu PC."
                }
                Rectangle {  // sensitive data found in the note
                    Layout.fillWidth: true
                    visible: ((root.s.note || ({})).findings || []).length > 0
                    implicitHeight: noteSensitive.implicitHeight + 20
                    radius: 12
                    color: Qt.rgba(0.98, 0.75, 0.14, 0.10)
                    border.color: Theme.warning
                    ColumnLayout {
                        id: noteSensitive
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 6
                        UiText {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            elide: Text.ElideNone
                            color: Theme.warning
                            text: "A nota tem dados que parecem sensíveis: "
                                  + ((root.s.note || ({})).findings || []).map(f => f.kind + " " + f.masked).join(", ")
                                  + ". As regras do seu cérebro pedem que dados de terceiros e valores privados fiquem de fora."
                        }
                        CheckBox {
                            id: noteAck
                            objectName: "noteAck"
                            text: "Revisei e quero guardar assim mesmo"
                            Accessible.name: text
                            indicator: Rectangle {
                                x: noteAck.leftPadding
                                y: (noteAck.height - height) / 2
                                width: 22; height: 22; radius: 6
                                color: noteAck.checked ? "#6d28d9" : "transparent"
                                border.color: noteAck.activeFocus ? Theme.link : Theme.warning
                                border.width: 2
                                UiText { anchors.centerIn: parent; visible: noteAck.checked; text: "\u2713"; font.bold: true }
                            }
                            contentItem: UiText { text: noteAck.text; leftPadding: noteAck.indicator.width + 8 }
                        }
                    }
                }
                TextBox {
                    id: noteBox
                    objectName: "noteText"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    accessibleName: "Texto da nota"
                    text: (root.s.note || ({})).text || ""
                }
                RowLayout {
                    spacing: 10
                    PButton {
                        objectName: "confirmSaveNote"
                        primary: true
                        label: "Guardar na Inbox"
                        enabled: noteBox.text.trim().length > 0
                        onClicked: flow.saveNote(noteBox.text, noteAck.checked)
                    }
                    PButton {
                        objectName: "cancelNote"
                        label: "Voltar sem guardar"
                        onClicked: flow.cancelNote()
                    }
                }
            }
        }
    }
}
