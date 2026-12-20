import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Greetd
import "Settings.js" as Config
import "Theme.js" as Theme

ShellRoot {
    FloatingWindow {
        id: screen
        color: leaving ? Theme.colors.scrim : Theme.colors.shadow
        readonly property var sessions: Config.settings.sessions
        readonly property bool motion: Config.settings.motion
        property int selected: 0
        property string power: ""
        property bool leaving: false

        SystemClock { id: clock; precision: SystemClock.Minutes }
        Process {
            id: system
            command: [Config.settings.systemctl, screen.power]
            onExited: (code, status) => {
                screen.power = ""
                if (code !== 0) notice.showError("Power action unavailable", "Check the system power policy.", "POWER")
            }
        }
        Shortcut {
            sequence: "Escape"
            enabled: !screen.leaving
            onActivated: {
                if (screen.power) {
                    screen.power = ""
                    login.focusUsername()
                } else login.cancel()
            }
        }
        Shortcut {
            sequence: "F2"
            enabled: session.visible && session.enabled
            onActivated: session.cycle()
        }
        Item {
            id: page
            anchors.fill: parent
            enabled: !screen.leaving
            property real open: screen.motion ? 0 : 1
            Rectangle {
                anchors.fill: parent
                gradient: Gradient {
                    GradientStop { position: 0; color: Theme.colors.primaryDeep }
                    GradientStop { position: 1; color: Theme.colors.shadow }
                }
            }
            Image {
                anchors.fill: parent
                source: "mesh.png"
                fillMode: Image.Tile
                opacity: .47 * page.open
            }
            Item {
                id: panel
                anchors.centerIn: parent
                width: 640
                height: skyline.height + drawer.height
                scale: Math.min(1, (page.width - 32) / width,
                    (page.height - 32) / (skyline.height + drawer.implicitHeight))
                Image {
                    id: skyline
                    source: "deck.png"
                    anchors.top: parent.top
                }
                Item {
                    id: drawer
                    anchors.top: skyline.bottom
                    width: parent.width
                    implicitHeight: login.height + footer.height
                    height: implicitHeight * page.open
                    clip: true
                    Login {
                        id: login
                        time: Qt.formatTime(clock.date, "HH:mm")
                        width: parent.width
                        opacity: Math.min(1, page.open * 1.6)
                        onChoosingChanged: screen.power = ""
                        onFailed: (title, detail) => notice.showError(title, detail)
                        onClearNotice: notice.dismiss()
                        onAuthenticated: {
                            screen.leaving = true
                            depart.start()
                        }
                    }
                    Rectangle {
                        id: footer
                        anchors.top: login.bottom
                        width: parent.width
                        height: 60
                        color: Theme.colors.surfaceHigh
                        border.color: Theme.colors.border
                        Image {
                            anchors.fill: parent
                            anchors.margins: 1
                            source: "mesh.png"
                            fillMode: Image.Tile
                            opacity: .42
                        }
                        LoginButton {
                            id: session
                            x: 20
                            anchors.verticalCenter: parent.verticalCenter
                            text: screen.sessions[screen.selected].name + (screen.sessions.length > 1 ? "     F2" : "")
                            enabled: login.choosing && screen.sessions.length > 1
                            function cycle(): void {
                                screen.selected = (screen.selected + 1) % screen.sessions.length
                                login.focusUsername()
                            }
                            onClicked: cycle()
                        }
                        Row {
                            id: powerActions
                            anchors.right: parent.right
                            anchors.rightMargin: 20
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 8
                            enabled: login.choosing && !system.running
                            Repeater {
                                model: ["reboot", "poweroff"]
                                LoginButton {
                                    required property string modelData
                                    icon.source: "icons/" + modelData + ".svg"
                                    text: modelData === "reboot" ? "Restart" : "Power off"
                                    confirming: screen.power === modelData
                                    onClicked: {
                                        if (confirming) system.running = true
                                        else screen.power = modelData
                                        resetPower.restart()
                                    }
                                }
                            }
                        }
                        CenteredText {
                            anchors.right: powerActions.left
                            anchors.rightMargin: 12
                            visible: screen.power !== ""
                            text: screen.power === "reboot" ? "Restart?" : "Power off?"
                            color: Theme.colors.textSecondary
                            font { family: "DejaVu Sans"; pixelSize: 13; bold: true }
                        }
                        Timer { id: resetPower; interval: 3500; onTriggered: screen.power = "" }
                    }
                }
            }
        }
        LoginNotice {
            id: notice
            anchors.top: parent.top
            anchors.right: parent.right
            motion: screen.motion
        }
        NumberAnimation {
            id: enter
            target: page; property: "open"; to: 1
            duration: 440
            easing.type: Easing.InOutCubic
            running: screen.motion
        }
        SequentialAnimation {
            id: depart
            ScriptAction { script: enter.stop() }
            NumberAnimation {
                target: page; property: "opacity"; to: 0
                duration: screen.motion ? 190 : 0
                easing.type: Easing.InCubic
            }
            ScriptAction {
                script: Greetd.launch([screen.sessions[screen.selected].command],
                    ["XDG_SESSION_TYPE=wayland", "ATOWM_LOGIN_ANIMATION=" + (screen.motion ? "1" : "0")])
            }
        }
        Connections {
            target: Greetd
            function onError(reason) {
                screen.leaving = false
                page.opacity = 1; page.open = 1
            }
        }
    }
}
