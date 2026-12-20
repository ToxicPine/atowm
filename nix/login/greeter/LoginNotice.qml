import QtQuick

// A single local preview. Nothing is sent to a user's notification service.
Item {
    id: notice
    required property bool motion
    property string title
    property string detail
    property string stamp
    property real progress: 1
    property real typed: 1

    function showError(subject: string, message: string): void {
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
    NumberAnimation { id: typing; target: notice; property: "typed"; from: 0; to: 1; duration: 220 }
    Canvas {
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d")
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
        anchors.rightMargin: 18 - (1 - notice.opacity) * 12
        y: notice.parent.height < 620 ? 8 : 34
        border.color: "#b53a4f"
        gradient: Gradient {
            GradientStop { position: 0; color: "#531323" }
            GradientStop { position: .45; color: "#240e16" }
            GradientStop { position: 1; color: "#190c12" }
        }
        Accessible.role: Accessible.AlertMessage
        Accessible.name: notice.title + ". " + notice.detail
        Rectangle { x: 1; y: 1; width: parent.width - 2; height: 1; color: "#dc5a6b" }
        Text {
            x: 13; y: 8
            text: "»"
            color: "#ffcb91"
            font { family: "JetBrains Mono"; pixelSize: 16; bold: true }
        }
        Text {
            x: 31; y: 11
            text: "SIGN IN"
            color: "#ffcb91"
            font { family: "JetBrains Mono"; pixelSize: 11; letterSpacing: .7; bold: true }
        }
        Text {
            anchors.right: parent.right
            anchors.rightMargin: 14
            y: 11
            text: notice.stamp
            color: "#ce9ca6"
            font { family: "JetBrains Mono"; pixelSize: 11 }
        }
        Text {
            x: 13; y: 31
            text: notice.typed < 1 ? notice.title.slice(0, Math.round(notice.typed * notice.title.length)) + "▏" : notice.title
            textFormat: Text.PlainText
            color: "#fff6f4"
            font { family: "DejaVu Sans"; pixelSize: 14; bold: true }
        }
        Text {
            x: 13; y: 53
            width: parent.width - 26
            elide: Text.ElideRight
            text: notice.detail
            textFormat: Text.PlainText
            opacity: Math.max(0, 2 * notice.typed - 1)
            color: "#e2c9ce"
            font { family: "DejaVu Sans"; pixelSize: 12 }
        }
        Rectangle {
            x: 1; y: parent.height - 4
            width: (parent.width - 2) * notice.progress
            height: 3
            visible: notice.motion
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "#ad4535" }
                GradientStop { position: 1; color: "#ffc585" }
            }
        }
        TapHandler { onTapped: notice.dismiss() }
    }
}
