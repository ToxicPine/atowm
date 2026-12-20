import QtQuick

// Local only. Authentication details never enter the desktop notification bus.
Item {
    id: notice
    required property bool motion
    property string source
    property string title
    property string detail
    property string stamp
    property real progress: 1
    property real typed: 1

    function showError(subject: string, message: string, origin = "SIGN IN"): void {
        source = origin
        title = subject
        detail = message
        stamp = Qt.formatTime(new Date(), "HH:mm")
        expiry.restart()
        if (motion) {
            countdown.restart()
            typing.restart()
        }
    }

    function dismiss(): void {
        expiry.stop()
        countdown.stop()
        typing.stop()
    }

    width: Math.min(parent.width, 496)
    height: 206
    opacity: expiry.running ? 1 : 0
    visible: opacity > 0
    Behavior on opacity {
        NumberAnimation { duration: notice.motion ? 165 : 0; easing.type: Easing.OutCubic }
    }
    Timer { id: expiry; interval: 6000 }
    NumberAnimation { id: countdown; target: notice; property: "progress"; from: 1; to: 0; duration: expiry.interval }
    NumberAnimation { id: typing; target: notice; property: "typed"; from: 0; to: 1; duration: 270 }
    Canvas {
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.save()
            ctx.scale(width, height)
            const shade = ctx.createRadialGradient(1, 0, 0, 1, 0, 1)
            shade.addColorStop(0, "#fa29040d")
            shade.addColorStop(.68, "#c70b0307")
            shade.addColorStop(1, "#00080205")
            ctx.fillStyle = shade
            ctx.fillRect(0, 0, 1, 1)
            ctx.restore()
        }
    }
    Rectangle {
        width: Math.min(366, parent.width - 36)
        height: 86
        anchors.right: parent.right
        anchors.rightMargin: 18 - Math.round((1 - notice.opacity) * 12)
        y: notice.parent.height < 620 ? 8 : 34
        border.color: hover.hovered ? "#ed7684" : "#b53a4f"
        gradient: Gradient {
            GradientStop { position: 0; color: "#4e1424" }
            GradientStop { position: .46; color: "#221016" }
            GradientStop { position: 1; color: "#190c12" }
        }
        Accessible.role: Accessible.AlertMessage
        Accessible.name: notice.title + ". " + notice.detail
        Rectangle {
            x: 1; y: 1; width: parent.width - 2; height: 1
            color: hover.hovered ? "#ff9aa3" : "#dc5a6b"
        }
        Column {
            x: 13; y: 7
            width: parent.width - 28
            Item {
                width: parent.width
                height: 22
                CenteredText {
                    id: prompt
                    text: "»"
                    color: "#ffcb91"
                    font { family: "JetBrains Mono"; pixelSize: 16; bold: true }
                }
                CenteredText {
                    anchors.left: prompt.right
                    anchors.leftMargin: 7
                    text: notice.source
                    color: "#ffcb91"
                    font { family: "JetBrains Mono"; pixelSize: 11; letterSpacing: .7; bold: true }
                }
                CenteredText {
                    anchors.right: parent.right
                    text: notice.stamp
                    sample: "00:00"
                    color: "#ce9ca6"
                    font { family: "JetBrains Mono"; pixelSize: 11; letterSpacing: .7 }
                }
            }
            Item {
                width: parent.width
                height: 22
                CenteredText {
                    readonly property int count: Math.round(notice.title.length *
                        Math.min(1, Math.max(0, (notice.typed - .1) / .68)))
                    width: parent.width
                    sample: notice.title
                    elide: Text.ElideRight
                    text: count < notice.title.length ? notice.title.slice(0, count) + "▏" : notice.title
                    color: "#fff6f4"
                    font { family: "DejaVu Sans"; pixelSize: 14; bold: true }
                }
            }
            Item {
                width: parent.width
                height: 21
                CenteredText {
                    width: parent.width
                    elide: Text.ElideRight
                    text: notice.detail
                    opacity: Math.max(0, (notice.typed - .54) / .46)
                    color: "#e2c9ce"
                    font { family: "DejaVu Sans"; pixelSize: 12 }
                }
            }
        }
        Rectangle {
            x: 1; y: parent.height - 4
            width: parent.width - 2
            height: 3
            color: "#53202b"
            visible: notice.motion
            Rectangle {
                width: Math.round(parent.width * notice.progress)
                height: parent.height
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: "#ad4535" }
                    GradientStop { position: 1; color: "#ffc585" }
                }
            }
        }
        HoverHandler { id: hover }
        TapHandler { onTapped: notice.dismiss() }
    }
}
