import QtQuick
import QtQuick.Controls.Basic
import Quickshell.Services.Greetd
import "Theme.js" as Theme

Rectangle {
    id: form
    signal authenticated()
    signal failed(string title, string detail)
    signal clearNotice()
    required property string time
    readonly property bool choosing: Greetd.state === GreetdState.Inactive
    property bool answering: false
    property bool secret: true
    property string prompt: ""
    property string message: ""
    property bool warning: false
    readonly property bool canSubmit: Greetd.available && (choosing ? user.text.trim() !== "" : answering)

    function reset(): void {
        answer.text = ""
        answering = false
        message = ""
        warning = false
        Qt.callLater(() => { user.forceActiveFocus(); user.selectAll() })
    }

    function fail(launching: bool): void {
        reset()
        if (launching) failed("Session unavailable", "Choose another session or try again.")
        else failed("Sign-in failed", "Check your details and try again.")
    }

    function focusUsername(): void {
        user.forceActiveFocus()
    }

    function cancel(): void {
        if (choosing) user.clear()
        else Greetd.cancelSession()
        clearNotice()
        reset()
    }

    function submit(): void {
        if (!canSubmit) return
        clearNotice()
        message = ""
        warning = false
        if (choosing) {
            user.text = user.text.trim()
            Greetd.createSession(user.text)
        } else {
            answering = false
            Greetd.respond(answer.text)
            answer.text = ""
        }
    }

    Connections {
        target: Greetd
        function onAuthMessage(text, error, required, echo) {
            if (required) {
                // Reset undo history before changing between masked and visible prompts.
                answer.text = ""
                form.secret = !echo
                form.prompt = text.trim() || (echo ? "Response" : "Password")
                form.answering = true
                answer.forceActiveFocus()
            } else {
                form.message = text
                form.warning = error
            }
        }
        function onAuthFailure(reason) { form.fail(false) }
        function onError(reason) { form.fail(Greetd.state === GreetdState.Launching) }
        function onReadyToLaunch() {
            answer.text = ""
            form.authenticated()
        }
    }

    color: Theme.colors.surface
    border.color: Theme.colors.enamelEdge
    implicitHeight: fields.y + fields.implicitHeight + 21
    Image {
        anchors.fill: parent
        anchors.margins: 1
        source: "mesh.png"
        fillMode: Image.Tile
        opacity: .52
    }
    Rectangle {
        id: header
        x: 1; y: 1
        width: parent.width - 2
        height: 36
        gradient: Gradient {
            GradientStop { position: 0; color: Theme.colors.enamelDeep }
            GradientStop { position: .18; color: Theme.colors.enamel }
            GradientStop { position: .46; color: Theme.colors.enamelRaised }
            GradientStop { position: .79; color: Theme.colors.enamel }
            GradientStop { position: 1; color: Theme.colors.enamelDeep }
        }
        Rectangle { width: parent.width; height: 1; color: Theme.colors.enamelLight }
        CenteredText {
            x: 18
            text: "SIGN IN"
            color: Theme.colors.textStrong
            font { family: "Orbitron"; bold: true; letterSpacing: 1; pixelSize: 15 }
        }
        CenteredText {
            id: clock
            anchors.right: parent.right
            anchors.rightMargin: 18
            sample: "00:00"
            opticalOffset: 1
            text: form.time
            color: Theme.colors.steelText
            font { family: "JetBrains Mono"; pixelSize: 14; bold: true }
        }
        CenteredText {
            anchors.right: clock.left
            anchors.rightMargin: 20
            width: parent.width / 2
            horizontalAlignment: Text.AlignRight
            elide: Text.ElideRight
            text: form.choosing ? "" : user.text
            color: Theme.colors.textSecondary
            font { family: "JetBrains Mono"; pixelSize: 13 }
        }
        Rectangle { y: parent.height - 2; width: parent.width; height: 1; color: Theme.colors.shadow }
        Rectangle { y: parent.height - 1; width: parent.width; height: 2; color: Theme.colors.glassLight }
    }
    Column {
        id: fields
        x: 20
        y: header.y + header.height + 18
        width: parent.width - 2 * x
        spacing: 10
        Text {
            text: form.choosing ? "Username" : form.answering ? form.prompt : "Signing in…"
            textFormat: Text.PlainText
            color: form.choosing ? Theme.colors.text : Theme.colors.info
            width: parent.width
            wrapMode: Text.Wrap
            font { family: "DejaVu Sans"; bold: true; pixelSize: 14 }
        }
        Text {
            width: parent.width
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            visible: text !== ""
            font { family: "DejaVu Sans"; pixelSize: 14 }
            text: Greetd.available ? form.message : "Login service unavailable."
            color: form.warning || !Greetd.available ? Theme.colors.warning : Theme.colors.info
        }
        Item {
            width: parent.width
            height: commands.implicitHeight
            component Field: TextField {
                width: commands.x - 12
                height: parent.height
                leftPadding: 12
                font { family: "DejaVu Sans"; pixelSize: 16 }
                color: Theme.colors.text
                selectionColor: Theme.colors.selection
                selectedTextColor: Theme.colors.textOnFill
                background: Rectangle {
                    color: Theme.colors.surfaceInset
                    border.color: parent.activeFocus ? Theme.colors.glassLight : Theme.colors.border
                }
                onAccepted: form.submit()
            }
            Field {
                id: user
                visible: form.choosing
                focus: true
                Accessible.name: "Username"
            }
            Field {
                id: answer
                visible: !form.choosing
                enabled: form.answering
                Accessible.name: form.prompt
                echoMode: form.secret ? TextInput.Password : TextInput.Normal
                passwordMaskDelay: 0
                inputMethodHints: Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
            }
            Row {
                id: commands
                anchors.right: parent.right
                spacing: 8
                LoginButton {
                    text: "Cancel"
                    icon.source: "icons/cancel.svg"
                    visible: !form.choosing
                    onClicked: form.cancel()
                }
                LoginButton {
                    text: "Continue"
                    icon.source: "icons/continue.svg"
                    primary: true
                    enabled: form.canSubmit
                    onClicked: form.submit()
                }
            }
        }
    }
}
