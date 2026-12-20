import QtQuick
import QtQuick.Controls.Basic
import Quickshell.Services.Greetd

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

    color: "#1d0c13"
    border.color: "#843043"
    implicitHeight: fields.implicitHeight + 76
    Image {
        anchors.fill: parent
        anchors.margins: 1
        source: "mesh.png"
        fillMode: Image.Tile
        opacity: .52
    }
    Rectangle {
        x: 1; y: 1
        width: parent.width - 2
        height: 36
        gradient: Gradient {
            GradientStop { position: 0; color: "#ab3947" }
            GradientStop { position: .48; color: "#731529" }
            GradientStop { position: .5; color: "#5e0d1b" }
            GradientStop { position: 1; color: "#3b0712" }
        }
        Rectangle { width: parent.width; height: 1; color: "#e88993" }
        Text {
            x: 17; anchors.verticalCenter: parent.verticalCenter
            text: "»"
            color: "#94f7fc"
            font { family: "DejaVu Sans"; bold: true; pixelSize: 21 }
        }
        Text {
            x: 42; anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: -1
            text: "SIGN IN"
            color: "#fff8f3"
            font { family: "Orbitron"; bold: true; letterSpacing: 1; pixelSize: 15 }
        }
        Text {
            anchors.right: parent.right
            anchors.rightMargin: 18
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width / 2
            horizontalAlignment: Text.AlignRight
            elide: Text.ElideRight
            text: (form.choosing ? "" : user.text + "    ") + form.time
            textFormat: Text.PlainText
            color: "#fff4ef"
            font { family: "JetBrains Mono"; pixelSize: 14; bold: true }
        }
        Rectangle { y: parent.height; width: parent.width; height: 1; color: "#68a6ad" }
    }
    Column {
        id: fields
        x: 20; y: 55
        width: parent.width - 40
        spacing: 10
        Text {
            text: form.choosing ? "Username" : form.answering ? form.prompt : "Signing in…"
            textFormat: Text.PlainText
            color: form.choosing ? "#ffe3e6" : "#a4eeee"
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
            color: form.warning || !Greetd.available ? "#ffb18a" : "#a4eeee"
        }
        Item {
            width: parent.width
            height: 40
            component Field: TextField {
                width: commands.x - 12
                height: parent.height
                leftPadding: 12
                font { family: "DejaVu Sans"; pixelSize: 16 }
                color: "#fff4ef"
                selectionColor: "#8a1c32"
                selectedTextColor: "#fff4ef"
                background: Rectangle {
                    color: "#100b10"
                    border.color: parent.activeFocus ? "#94f7fc" : "#90505c"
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
                    height: 40
                    visible: !form.choosing
                    onClicked: form.cancel()
                }
                LoginButton {
                    text: "Continue"
                    height: 40
                    primary: true
                    enabled: form.canSubmit
                    onClicked: form.submit()
                }
            }
        }
    }
}
